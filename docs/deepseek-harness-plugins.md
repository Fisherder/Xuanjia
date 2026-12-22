# DeepSeek Harness 插件宿主与驱动接入指南

玄甲（AISecEdu）通过独立的 `deepseek-harness` 容器运行官方 DeepSeek Harness（基于 `@deepseek-ai/cordis` 插件系统），为备课、素材阅读、课件生成、互动工坊等教师与教学智能体提供统一执行引擎与后续插件扩展能力。

## 1. 架构与核心文件

| 模块路径 | 职责 |
| --- | --- |
| `services/deepseek-harness/plugin-host.mjs` | Cordis 插件白名单校验、动态加载、可插拔 LLM 驱动构造、5 个内置运行时 Profile 声明 |
| `services/deepseek-harness/engine.mjs` | 创建 `@deepseek-ai/cordis` `Context`，装配核心插件（`dsh-agent`、`dsh-agent-loop`、`dsh-llm`、`dsh-session`、`dsh-tools` 等）、LLM 驱动与外部扩展插件 |
| `services/deepseek-harness/server.mjs` | HTTP 服务入口，强制时序安全（`timingSafeEqual`）Bearer Token 鉴权，提供 `/health`、`/v1/plugins` 及各教学回合接口 |
| `dojo_plugin/agent_runtime/dsh_client.py` | Python 侧统一 HTTP 客户端、`official-dsh` / `compat-direct` 双驱动检测与插件列表探测 |
| `dojo_plugin/api/v1/teaching_routes/runtime_host.py` | 教师侧插件查询接口 `GET /pwncollege_api/v1/teaching/dsh/plugins` |

## 2. 可插拔 LLM 驱动（`DSH_LLM_DRIVER`）

`createLlmDriverPlugin()`（位于 `services/deepseek-harness/plugin-host.mjs`）根据环境变量 `DSH_LLM_DRIVER` 选择底层模型驱动：

| `DSH_LLM_DRIVER` 取值 | 加载的 Cordis 插件 | 说明 |
| --- | --- | --- |
| `deepseek-api-key`（默认） | `@deepseek-ai/dsh-llm-deepseek-api-key` | 官方 DeepSeek API Key 驱动 |
| `deepseek-retry` | `@deepseek-ai/dsh-llm-deepseek-api-key` + `@deepseek-ai/dsh-llm-retry` | 在官方驱动基础上叠加重试中间件 |
| 单元测试 / 代码注入 `llmPlugin` | 调用方传入的 `customPlugin` | 供离线测试或内部自定义模型适配器注入 |

在 Python 侧，`dojo_plugin/agent_runtime/dsh_client.py` 的 `active_driver()` 会根据 `HARNESS_INTERNAL_URL` 与 `HARNESS_SERVICE_SECRET` 自动识别当前运行模式：
- 当两者均已配置（如 `teaching-worker` 容器）：`driver = "official-dsh"`，请求走 `deepseek-harness`。
- 当未配置密钥（如 Web `app` 容器默认不持有 `HARNESS_SERVICE_SECRET`）：`driver = "compat-direct"`，避免 Web 进程直接接触上游密钥，具体推理任务统一委托 `teaching-worker` 执行。

## 3. 外部 Cordis 插件白名单（`DSH_EXTRA_PLUGINS`）

为了在安全边界内接入后续 DeepSeek Harness 插件，`services/deepseek-harness/plugin-host.mjs` 通过 `DSH_EXTRA_PLUGINS` 环境变量（支持逗号分隔字符串或 JSON 数组）加载扩展插件，并执行严格白名单校验：

- **允许的格式**：
  1. 官方作用域包：`^@deepseek-ai/dsh-[a-z0-9-]+$`（例如 `@deepseek-ai/dsh-web-search`）
  2. 本地只读插件文件：`^\./plugins/[a-z0-9][a-z0-9_-]*\.mjs$`（例如 `./plugins/custom-grader.mjs`）
- **明确拦截**：包含 `..`、`\`、绝对路径、URL 或非白名单包名的任何配置都会在启动或请求初始化阶段抛出异常（fail-closed）。

### 接入新插件的步骤

1. **安装或放置插件**：
   - 若为官方包：加入 `services/deepseek-harness/package.json` 并重新构建 `deepseek-harness` 镜像。
   - 若为自定义本地插件：在 `services/deepseek-harness/plugins/` 下新增 `.mjs` 文件，导出标准 Cordis 插件函数或 `{ name, apply(ctx, config) }` 对象，并在容器挂载列表中以只读方式（`:ro`）挂载。
2. **启用配置**：在 `dsh-harness.env` 中配置 `DSH_EXTRA_PLUGINS`，例如：
   ```env
   DSH_EXTRA_PLUGINS=@deepseek-ai/dsh-tool-example,./plugins/custom-tool.mjs
   ```
3. **验证加载**：重启 `deepseek-harness` 后，通过 `GET /v1/plugins`（携带 `Authorization: Bearer <HARNESS_SERVICE_SECRET>`）或在 `teaching-worker` 内调用 `dsh_client.list_dsh_plugins()` 确认插件出现在 `hostPlugins` 列表中。

## 4. 五个内置运行时 Profile

`createBuiltinProfiles()` 声明了当前受控开放的 5 类执行场景：

| Profile ID | 能力标签 | 用途 |
| --- | --- | --- |
| `default-text` | `["text"]` | 受限纯文本教学对话回合 |
| `teaching-image` | `["text", "image"]` | 临时隔离目录的图文阅读回合（最多 2 张校验后图片） |
| `teaching-material` | `["text", "native-tools:material"]` | 绑定课程素材范围的原生阅读工具回合 |
| `courseware` | `["text", "native-tools:courseware"]` | 原生课件幻灯片编排与编译回合（`maxTokens: 7800`） |
| `teaching-workshop` | `["text", "native-tools:workshop"]` | 互动教学工坊生成回合（`maxTokens: 7800`） |

## 5. 插件发现与健康检查端点

| 端点 | 访问路径 | 鉴权与行为 |
| --- | --- | --- |
| `GET /health` | 容器内 `deepseek-harness:3081/health`；公网映射为 `/_aisecedu/dsh/health` | 无鉴权，仅返回 `{"status":"ok"}`；Nginx 代理层剥离所有请求头与请求体 |
| `GET /v1/plugins` | 仅容器内 `deepseek-harness:3081/v1/plugins`（Nginx 不对外暴露） | 必须携带 `Authorization: Bearer <HARNESS_SERVICE_SECRET>`，否则返回 `401`；返回 `driver`、`model`、`hostPlugins`、`profiles` |
| `GET /pwncollege_api/v1/teaching/dsh/plugins` | 经 `edge` -> `app` | 仅教师/管理员可访问：未登录重定向 `302`，学生返回 `403 FORBIDDEN`，教师返回当前驱动与可用插件摘要且不泄露任何密钥 |

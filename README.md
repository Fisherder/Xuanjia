<div align="center">

# 玄甲 · Xuanjia (AISecEdu)

**一体化 AI 智能体、3D 原理可视化与隔离实训教学平台**

[![Live Demo](https://img.shields.io/badge/Live%20Demo-xuanjia.fisherder.top-38bdf8?style=for-the-badge&logo=vercel&logoColor=white)](https://xuanjia.fisherder.top)
[![License](https://img.shields.io/badge/License-BSD--2--Clause-34d399?style=for-the-badge)](./LICENSE)
[![Python](https://img.shields.io/badge/Backend-Python%20%7C%20Flask%20%7C%20PostgreSQL-3776AB?style=for-the-badge)](./dojo_plugin)
[![TypeScript](https://img.shields.io/badge/Runtime%20%26%20UI-TypeScript%20%7C%20React%20%7C%20Three.js-3178C6?style=for-the-badge)](./services)
[![Sandbox](https://img.shields.io/badge/Sandbox-Docker%20%7C%20Kata%20%7C%20Nix-2496ED?style=for-the-badge)](./workspace)

[在线互动体验](https://xuanjia.fisherder.top) · [3D 与安全实验室 (10 套)](https://xuanjia.fisherder.top/demo/labs) · [架构文档](./docs/architecture.md) · [全局智能体设计](./docs/global-agent-architecture.md) · [本地 30 秒体验](#-30-秒本地启动交互演示版)

</div>

---

## 项目简介

**玄甲（Xuanjia / AISecEdu）** 是面向网络安全与计算机系统课程的一体化智能教学与实训平台。平台基于 `pwn.college DOJO` 进行深度架构演进，统一承载**学生学习中心、教师全局智能体共创工作台、隔离容器实训工作区（浏览器 Terminal / VSCode / Desktop / SSH）、Three.js 3D 交互课件引擎、防泄露 AI Tutor**，以及**基于 SHA-256 哈希链的 60/40 可信过程评测体系**。

> **在线 Demo 说明**：为了支持免登录秒开体验并隔离公网风险，在线演示站（[xuanjia.fisherder.top](https://xuanjia.fisherder.top)）运行在轻量只读沙箱模式（[demo/demo_server.py](./demo/demo_server.py)），完整开放真实前端 UI、10 套浏览器原生 WebGL/HTML5 交互实验室、模拟终端与防泄露 Tutor、ECharts 学情大屏及浏览器 Web Crypto SHA-256 证据链校验；完整 KVM/Kata 隔离容器与大模型实时生成能力可通过本仓源码自托管部署。

---

## 核心界面一览

<table>
  <tr>
    <td width="50%">
      <img src="./docs/showcase/01-ai-cocreation-3d.webp" alt="AI 共创工作台与 3D 实时预览" />
      <p align="center"><b>教师 AI 共创工作台 &amp; 右侧 3D 实时预览</b></p>
    </td>
    <td width="50%">
      <img src="./docs/showcase/02-stack-overflow-3d.webp" alt="3D 栈帧解剖与缓冲区溢出实验室" />
      <p align="center"><b>Three.js 3D 栈帧解剖与缓冲区溢出攻防实验室</b></p>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="./docs/showcase/03-stuxnet-3d.webp" alt="3D 震网事件工控安全演示" />
      <p align="center"><b>震网（Stuxnet）PLC 逻辑改写 3D 机制推演</b></p>
    </td>
    <td width="50%">
      <img src="./docs/showcase/04-vscode-ai-tutor.webp" alt="浏览器 VSCode 与防泄露 AI Tutor 并行辅导" />
      <p align="center"><b>浏览器隔离 VSCode 工作区 + 防泄露 AI Tutor</b></p>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="./docs/showcase/05-byte-level-verification.webp" alt="逐行源码与真实字节写入同步核验" />
      <p align="center"><b>逐行源码执行与真实字节级内存写入同步核验</b></p>
    </td>
    <td width="50%">
      <img src="./docs/showcase/06-six-dim-profile.webp" alt="学生六维安全能力画像" />
      <p align="center"><b>学生六维能力画像与 S1–S4 过程证据汇总</b></p>
    </td>
  </tr>
</table>

---

## 系统全景架构

```mermaid
flowchart TB
    subgraph Client["统一双端产品界面 (dojo_theme / platform-shell / cocreation-workbench)"]
        S["学生端：今天 / 课程 / VSCode·Terminal·Desktop / 防泄露 Tutor"]
        T["教师端：全局 AI 共创工作台 / 课程发布 / 学情大屏 / 成绩复核"]
        L["3D 与协议交互实验室 (Three.js WebGL / ECharts)"]
    end

    subgraph Control["业务控制面与可信网关 (dojo_plugin · Flask/CTFd)"]
        API["统一 REST & SSE API (/pwncollege_api/v1/*)"]
        AUTH["角色权限隔离 & 课程/作业状态机"]
        GATE["受控工具网关 & 防泄露策略校验"]
        EVID["可信评测引擎：S1-S4 分级 + SHA-256 哈希链 + 60/40 评分"]
    end

    subgraph Agent["全局智能体与编排运行时 (services/)"]
        HARNESS["DeepSeek Harness · 规划与有界工具循环"]
        RUNTIME["Agent Runtime · 3D 场景编译 / 课件生成 / 质量门禁"]
        SKILLS["agent_skills/ 技能目录 (L1 复用 / L2 改编 / L3 新建)"]
    end

    subgraph Sandbox["隔离实训运行时 (workspace/ + Docker/Kata + Nix)"]
        KATA["隔离题目容器 (RO /challenge + 持久化 Home)"]
        ORACLE["私有声明式 Oracle & 动态 Flag Gate"]
    end

    subgraph Data["数据与可观测层"]
        PG[("PostgreSQL + PgBouncer")]
        RD[("Redis 缓存与任务队列")]
        OBS["Prometheus + Grafana + Watchdog"]
    end

    S & T & L --> API
    API --> AUTH & GATE & EVID
    GATE --> HARNESS --> RUNTIME
    HARNESS --> SKILLS
    RUNTIME --> ORACLE
    API --> KATA --> ORACLE
    AUTH & EVID --> PG & RD
    KATA -.-> OBS
```

---

## 核心工程亮点

1. **角色化全局智能体与严格权限边界**
   - 教师侧保留原始自然语言意图，由全局智能体自主规划并按需加载 `agent_skills/`，通过有界的“模型 → 工具 → 服务端观察”循环产出分析、文档、3D 互动课件或完整实训题目；
   - 学生侧复用同一工作台与流式体验，但工具与数据域严格收口在个人学习范围内，**防泄露 AI Tutor** 绑定当前题目基线与实时工作区文件，在提供启发式引导的同时拦截直接泄题或输出标准 Exploit。
2. **自动化出题与发布前质量门禁流水线**
   - 支持 **L1 复用 / L2 改编 / L3 新建** 分层出题，内置“Schema 校验 → 受限运行合约 → 红队验证 → 自动修复 → 复验”闭环；
   - 所有题目绑定真实服务/文件/进程状态的**私有声明式 Oracle 与动态 Flag Gate**，任何中高风险 finding 或确定性门禁失败均阻止发布。
3. **S1–S4 可信过程取证与 60/40 可解释评测**
   - 自动采集容器命令轨迹、源码补丁、Tutor 对话与判定快照，执行敏感信息脱敏与 **S1–S4 可信度分级**；
   - 逐事件串联 **SHA-256 哈希链** 防篡改，最终按 **客观结果 60% + 可信过程 40%** 生成可解释评分与六维能力画像，支持申诉与人工复评。
4. **3D 交互式原理可视化与多运行时隔离沙箱**
   - 集成基于 Three.js 的多场景 3D 交互引擎（覆盖栈帧溢出、震网工控、DDoS 粒子、TLS 1.3、Log4Shell、SQLi、ZKP、CAN 总线等）；
   - 实训层通过 Docker / Kata Containers + Nix 确定性工具链提供浏览器 Terminal、VSCode、Linux/Windows Desktop 与 SSH 统一工作区。

---

## 核心代码导读（快速定位关键实现）

| 模块 | 目录 / 关键文件 | 核心职责 |
| --- | --- | --- |
| **全局智能体与工具网关** | [`dojo_plugin/api/v1/teaching.py`](./dojo_plugin/api/v1/teaching.py) · [`dojo_plugin/agent_runtime/`](./dojo_plugin/agent_runtime) | 教师/学生统一智能体入口、流式编排、工具调用权限校验 |
| **智能学习与可信评测** | [`dojo_plugin/learning/`](./dojo_plugin/learning) · [`dojo_plugin/grading/`](./dojo_plugin/grading) | 60/40 评分、S1–S4 证据链、Tutor 上下文绑定、出题质量门禁 |
| **3D 课件与私有生成运行时** | [`services/agent-runtime/`](./services/agent-runtime) · [`services/deepseek-harness/`](./services/deepseek-harness) | Three.js 场景 IR 编译、10 套安全交互实验室模板、模型 Harness |
| **现代双端前端架构** | [`services/platform-shell/`](./services/platform-shell) · [`services/cocreation-workbench/`](./services/cocreation-workbench) | React + TypeScript 统一平台壳层、AI 共创工作台与学习播放器 |
| **隔离工作区与运行时** | [`workspace/`](./workspace) · [`dojofs/`](./dojofs) · [`homefs/`](./homefs) · [`sshd/`](./sshd) | Nix 环境定义、持久化 Home、只读题目文件系统、隔离 SSH 接入 |
| **轻量在线交互演示服务** | [`demo/demo_server.py`](./demo/demo_server.py) · [`Dockerfile.demo`](./Dockerfile.demo) | 零外部依赖的只读公网演示后端与单容器部署配置 |

---

## 30 秒本地启动交互演示版

无需 Linux KVM、Docker-in-Docker 或大模型 API Key，任意 macOS / Linux 机器均可直接启动演示版体验真实前端 UI、10 套 3D/安全交互实验室、模拟终端与 SHA-256 证据链校验：

### 方式一：Python 直接运行
```bash
git clone https://github.com/Fisherder/Xuanjia.git
cd Xuanjia
pip install -r demo/requirements.txt
python3 demo/demo_server.py --port 8088
# 浏览器打开 http://127.0.0.1:8088
```

### 方式二：Docker Compose 单容器启动（推荐 VPS 部署）
```bash
docker compose -f docker-compose.demo.yml up --build
# 服务监听 http://127.0.0.1:8088 ，支持 Caddy / Nginx / Cloudflare Tunnel 反代
```

> 一键部署到 Linux VPS（如 GCP）可直接使用 [`demo/deploy-gcp.sh`](./demo/deploy-gcp.sh)。

---

## 完整生产环境部署

完整自托管版本（含真实隔离容器、Kata/Nix 工作区、PostgreSQL、Redis 与 DeepSeek 实时智能体）需要具备虚拟化能力的 Linux 主机：

```bash
cp ops/deployment.env.example ops/deployment.env
# 填写数据库与模型 API 配置
make doctor
make deploy
make verify
```

详见 [架构设计](./docs/architecture.md)、[部署手册](./docs/deployment.md)、[全局智能体架构](./docs/global-agent-architecture.md) 与 [智能学习与评测设计](./docs/learning.md)。

---

## 开源许可与致谢

- 本项目采用 **BSD 2-Clause** 许可证，详见 [LICENSE](./LICENSE)。
- 平台底层容器工作区与部分兼容协议（如 `/pwncollege_api`）演进自 [pwn.college DOJO](https://github.com/pwncollege/dojo)，所有引用的第三方开源组件与版权声明均集中记录于 [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md)。
- 公开仓已通过 [`ops/sanitize-audit.sh`](./ops/sanitize-audit.sh) 自动化脱敏审计，不包含任何生产密钥、内网资产、真实账号或课程隐私数据。

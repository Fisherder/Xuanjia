"""Xuanjia (AISecEdu) Authentic `develop` Showcase Demo Server.

Serves 100% authentic `dojo_theme/templates/*.html`, compiled `platform-shell` /
`learning-player` / `workbench-v3` (v4 ChatGPT-parity) frontends, and the 10
built-in interactive 3D/cybersecurity HTML5 labs as native artifacts — with zero
custom wrapper HTML and zero external DB, KVM, or LLM API dependencies.
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import html
import json
import os
import pathlib
import re
import uuid
from types import SimpleNamespace as NS

from flask import (
    Flask,
    Response,
    abort,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
)
from markupsafe import Markup

ROOT = pathlib.Path(__file__).resolve().parents[1]
THEME_TEMPLATES = ROOT / "dojo_theme" / "templates"
THEME_STATIC = ROOT / "dojo_theme" / "static"
LAB_TEMPLATES_DIR = ROOT / "services" / "agent-runtime" / "lib" / "security" / "templates"
DIST_MANIFEST_PATH = THEME_STATIC / "dist" / "manifest.json"
INSIGHTS_FIXTURE_PATH = ROOT / "test" / "fixtures" / "insights-report.json"

GITHUB_REPO_URL = os.environ.get("GITHUB_REPO_URL", "https://github.com/Fisherder/Xuanjia")
DEMO_PUBLIC_URL = os.environ.get("DEMO_PUBLIC_URL", "https://xuanjia.fisherder.top")

app = Flask(__name__, template_folder=str(THEME_TEMPLATES), static_folder=None)
app.secret_key = os.environ.get("DEMO_SECRET_KEY", "xuanjia-public-demo-ephemeral-session-key")
app.config["TEMPLATES_AUTO_RELOAD"] = False

try:
    DIST_MANIFEST = json.loads(DIST_MANIFEST_PATH.read_text(encoding="utf-8"))
except Exception:
    DIST_MANIFEST = {}


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def simple_markdown(text: str) -> Markup:
    if not text:
        return Markup("")
    escaped = html.escape(str(text))
    lines = escaped.splitlines()
    out = []
    in_list = False
    for line in lines:
        s = line.strip()
        if not s:
            if in_list:
                out.append("</ul>")
                in_list = False
            continue
        s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
        s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
        if s.startswith("### "):
            out.append(f"<h3>{s[4:]}</h3>")
        elif s.startswith("## "):
            out.append(f"<h2>{s[3:]}</h2>")
        elif s.startswith("- "):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{s[2:]}</li>")
        else:
            if in_list:
                out.append("</ul>")
                in_list = False
            out.append(f"<p>{s}</p>")
    if in_list:
        out.append("</ul>")
    return Markup("\n".join(out))


# ---------------------------------------------------------------------------
# Authentic 3D & Security Interactive Lab Artifacts (built into the repository)
# ---------------------------------------------------------------------------
RAW_ARTIFACTS = [
    ("artifact_stuxnet_3d", "stuxnet-centrifuge-3d-lab.html", "震网事件 3D 离心机与 PLC 逻辑劫持演示", "simulation", 103, 0, True),
    ("artifact_ddos_3d", "ddos-3d-particles-lab.html", "DDoS 分布式流量洪泛 3D 粒子攻防实验室", "simulation", 103, 1, True),
    ("artifact_log4shell", "cve-log4shell-v2-lab.html", "Log4Shell (CVE-2021-44228) JNDI 利用链互动演示", "simulation", 102, 1, True),
    ("artifact_tls13", "protocol-tls-lab.html", "TLS 1.3 握手协议与中间人拦截交互实验", "simulation", 102, 0, True),
    ("artifact_sqli", "sqli-lab.html", "SQL 注入与参数化查询 AST 对比实验室", "simulation", 102, 1, True),
    ("artifact_zkp_cave", "zkp-cave-lab.html", "零知识证明（阿里巴巴洞穴）概率推演", "simulation", 102, 0, False),
    ("artifact_canbus", "canbus-injection-lab.html", "车载 CAN 总线帧注入与仲裁仿真实验室", "simulation", 103, 0, False),
    ("artifact_adsb", "adsb-ghost-flights-lab.html", "航空 ADS-B 广播欺骗与幽灵航班雷达检测", "simulation", 103, 1, False),
    ("artifact_ransomware", "ransomware-simulation-lab.html", "勒索软件加密链路与终端隔离应急推演", "simulation", 101, 2, False),
    ("artifact_phishing", "phishing-lab.html", "钓鱼邮件溯源与 SPF/DKIM/DMARC 研判实训", "simulation", 101, 2, False),
]

ARTIFACTS = [
    {
        "id": aid,
        "title": title,
        "type": atype,
        "artifactType": atype,
        "status": "PUBLISHED",
        "currentRevision": 1,
        "revisionNumber": 1,
        "previewUrl": f"/teacher/artifacts/{aid}/preview",
        "downloadUrl": f"/teacher/artifacts/{aid}/preview",
        "dojoId": dojo_id,
        "moduleIndex": mod_idx,
        "starred": starred,
        "pinned": starred,
        "is3D": "3D" in title,
        "tags": ["3D", "交互演示"] if "3D" in title else ["交互仿真"],
        "updated": now_iso(),
        "createdAt": now_iso(),
        "file": filename,
        "revision": {
            "id": f"{aid}_r1",
            "revisionNumber": 1,
            "previewUrl": f"/teacher/artifacts/{aid}/preview",
            "status": "READY",
        },
        "revisions": [
            {
                "id": f"{aid}_r1",
                "revisionNumber": 1,
                "previewUrl": f"/teacher/artifacts/{aid}/preview",
                "status": "READY",
                "createdAt": now_iso(),
            }
        ],
        "autoValidation": {"status": "PASSED", "passed": True, "score": 98},
        "capabilities": {"canPreview": True, "canRevise": True, "canPublish": True},
    }
    for aid, filename, title, atype, dojo_id, mod_idx, starred in RAW_ARTIFACTS
]
ARTIFACT_BY_ID = {a["id"]: a for a in ARTIFACTS}

COURSES = [
    {
        "id": 101,
        "referenceId": "secure-coding",
        "name": "软件安全与漏洞攻防实战",
        "description": "从栈帧布局、格式化字符串、内存破坏到边界安全修复，结合隔离容器工作区与防泄露 AI 助教完成全流程实战。",
        "modules": [
            {
                "id": "memory-basics",
                "moduleIndex": 0,
                "name": "单元 1 · 内存安全与栈溢出边界修复",
                "description": "理解函数调用栈帧、返回地址保护，掌握 snprintf 截断语义与安全拷贝边界核验。",
                "resources": [
                    {
                        "id": "res-stack-guide",
                        "resource_index": 0,
                        "type": "markdown",
                        "expandable": False,
                        "name": "实验导引：栈帧内存布局与安全拷贝边界",
                        "content": (
                            "## 实验目标\n\n"
                            "本单元围绕 C 语言栈缓冲区溢出展开，带你完成从漏洞成因分析、边界用例验证到安全编码修复的完整闭环。\n\n"
                            "### 核心知识点\n"
                            "- **栈帧结构**：局部变量 `char out[64]`、保存帧指针 `Saved RBP` 与返回地址 `Return RIP` 在低地址向高地址连续排布；\n"
                            "- **无界写入风险**：`sprintf(out, \"user=%s\", input)` 未校验写入上限，超长输入将直接覆盖栈帧关键控制数据；\n"
                            "- **防御规范**：使用 `snprintf(out, sizeof(out), ...)` 并显式校验返回值 `n < 0 || (size_t)n >= sizeof(out)`。\n\n"
                            "可点击右上角 **AI 助教侧边栏** 图标，体验与当前题目上下文绑定的防泄露启发式辅导。"
                        ),
                    }
                ],
                "challenges": [
                    {
                        "id": "hw01-safe-strcpy",
                        "challenge_id": 1011,
                        "name": "实验 01 · 安全字符串拷贝边界实现",
                        "description": "实现带容量上界与结尾 `\\0` 保证的 `strcpy_s`，并通过全部 21 组边界与哨兵检测。",
                        "exercise_mode": "CONTAINER",
                        "runtime_environment": "linux",
                        "solved": True,
                        "solves": 118,
                    },
                    {
                        "id": "hw03-safe-sprintf",
                        "challenge_id": 1012,
                        "name": "实验 03 · 栈帧边界与 snprintf 安全修复",
                        "description": (
                            "定位 `/challenge/vuln.c` 中的无界 `sprintf` 写入缺陷，替换为带截断检测的 `snprintf` 安全实现。\n\n"
                            "- 客观判定（60 分）：通过 12 组边界用例与 AddressSanitizer 零越界核验；\n"
                            "- 可信过程（40 分）：基于 S1–S4 证据链与 SHA-256 轨迹评估分析、调试与修复完整度。"
                        ),
                        "exercise_mode": "CONTAINER",
                        "runtime_environment": "linux",
                        "solved": False,
                        "solves": 86,
                    },
                ],
            },
            {
                "id": "format-string",
                "moduleIndex": 1,
                "name": "单元 2 · 格式化字符串与任意内存读写",
                "description": "通过 GDB 与源码逐行字节核验定位格式化字符串风险。",
                "resources": [
                    {
                        "id": "res-fmt-guide",
                        "resource_index": 0,
                        "type": "markdown",
                        "expandable": False,
                        "name": "讲义：格式化字符串漏洞原理与加固",
                        "content": "## 格式化字符串风险\n\n切勿将外部可控字符串直接作为 `printf(user_input)` 的格式串参数，应始终写成 `printf(\"%s\", user_input)`。",
                    }
                ],
                "challenges": [
                    {
                        "id": "lab02-fmt-leak",
                        "challenge_id": 1013,
                        "name": "实验 02 · 格式化字符串信息泄露定位",
                        "description": "分析格式化字符串参数偏移并完成安全输出加固。",
                        "exercise_mode": "CONTAINER",
                        "runtime_environment": "linux",
                        "solved": False,
                        "solves": 72,
                    }
                ],
            },
            {
                "id": "defensive-coding",
                "moduleIndex": 2,
                "name": "单元 3 · 终端应急与社会工程防护",
                "description": "结合主机行为仿真与邮件头取证完成纵深防御训练。",
                "resources": [
                    {
                        "id": "res-ir-guide",
                        "resource_index": 0,
                        "type": "markdown",
                        "expandable": False,
                        "name": "讲义：勒索应急隔离与钓鱼溯源",
                        "content": "## 终端与运营防御\n\n通过 SPF/DKIM/DMARC 校验伪造邮件头，并在勒索行为触发早期执行微隔离与备份核验。",
                    }
                ],
                "challenges": [
                    {
                        "id": "lab03-ir-triage",
                        "challenge_id": 1014,
                        "name": "实战 · 勒索软件应急隔离演练",
                        "description": "定位异常加密进程并阻断横向扩散路径。",
                        "exercise_mode": "SIMULATION",
                        "runtime_environment": "linux",
                        "solved": False,
                        "solves": 64,
                    }
                ],
            },
        ],
        "studentCount": 126,
        "moduleCount": 3,
        "access": "public",
        "counts": {
            "questions": {"total": 14, "published": 12, "draft": 2, "needsAttention": 1},
            "courseware": {"total": 8, "published": 7, "draft": 1},
            "demos": {"total": 4, "published": 4, "draft": 0},
        },
    },
    {
        "id": 102,
        "referenceId": "web-and-protocol-sec",
        "name": "Web 应用安全与协议分析",
        "description": "围绕 HTTP、TLS 1.3、SQL 注入与供应链漏洞（Log4Shell）展开交互式原理演示与真实靶场攻防。",
        "modules": [
            {
                "id": "tls-and-trust",
                "moduleIndex": 0,
                "name": "单元 1 · TLS 1.3 握手与密码学信任边界",
                "description": "交互式验证握手状态机、证书链校验与零知识证明。",
                "resources": [
                    {
                        "id": "res-tls-guide",
                        "resource_index": 0,
                        "type": "markdown",
                        "expandable": False,
                        "name": "讲义：TLS 1.3 1-RTT 握手与前向保密",
                        "content": "## TLS 1.3 关键改进\n\n移除静态 RSA 密钥交换，强制基于 ECDHE 的前向保密，并在首个往返完成密钥协商。",
                    }
                ],
                "challenges": [
                    {
                        "id": "lab-tls-mitm",
                        "challenge_id": 1021,
                        "name": "实验 · TLS 证书链校验与中间人拦截",
                        "description": "识别自签名伪造证书并修复客户端主机名校验逻辑。",
                        "exercise_mode": "SIMULATION",
                        "runtime_environment": "linux",
                        "solved": True,
                        "solves": 89,
                    }
                ],
            },
            {
                "id": "injection-defense",
                "moduleIndex": 1,
                "name": "单元 2 · SQL 注入与 Log4Shell 漏洞分析",
                "description": "掌握 AST 参数化防护与 JNDI 注入缓解措施。",
                "resources": [
                    {
                        "id": "res-sqli-guide",
                        "resource_index": 0,
                        "type": "markdown",
                        "expandable": False,
                        "name": "讲义：SQL 注入与供应链 JNDI 注入防护",
                        "content": "## 注入类漏洞本质\n\n核心原因均在于代码平面与数据平面边界混淆；使用参数化查询与禁用不安全 JNDI Lookup 可从根源消除风险。",
                    }
                ],
                "challenges": [
                    {
                        "id": "lab-sqli-fix",
                        "challenge_id": 1022,
                        "name": "实验 · 参数化查询与 Log4Shell 加固",
                        "description": "修复登录接口 SQL 拼接并验证恶意 JNDI Lookup 被拦截。",
                        "exercise_mode": "CONTAINER",
                        "runtime_environment": "linux",
                        "solved": False,
                        "solves": 77,
                    }
                ],
            },
        ],
        "studentCount": 94,
        "moduleCount": 2,
        "access": "public",
        "counts": {
            "questions": {"total": 10, "published": 10, "draft": 0, "needsAttention": 0},
            "courseware": {"total": 6, "published": 6, "draft": 0},
            "demos": {"total": 3, "published": 3, "draft": 0},
        },
    },
    {
        "id": 103,
        "referenceId": "ics-and-network-defense",
        "name": "网络攻防推演与工控安全",
        "description": "以 3D 可视化推演震网工控攻击、DDoS 流量清洗、CAN 总线注入与空域 ADS-B 欺骗检测。",
        "modules": [
            {
                "id": "ics-stuxnet",
                "moduleIndex": 0,
                "name": "单元 1 · 震网事件 3D 机理与工控安全",
                "description": "观察 PLC 频率篡改与监控画面重放欺骗的双链路攻击机制。",
                "resources": [
                    {
                        "id": "res-stuxnet-guide",
                        "resource_index": 0,
                        "type": "markdown",
                        "expandable": False,
                        "name": "讲义：震网（Stuxnet）PLC 控制逻辑改写链",
                        "content": "## 震网事件复盘\n\n攻击载荷在物理隔离网络中借助移动介质传播，精准匹配目标变频器型号后周期性改写转速，同时向监控终端重放正常传感器读数。",
                    }
                ],
                "challenges": [
                    {
                        "id": "lab-stuxnet-3d",
                        "challenge_id": 1031,
                        "name": "推演 · 识别 PLC 欺骗重放异常信号",
                        "description": "结合 3D 工控推演定位被篡改的变频器控制块并给出加固策略。",
                        "exercise_mode": "SIMULATION",
                        "runtime_environment": "linux",
                        "solved": False,
                        "solves": 53,
                    }
                ],
            },
            {
                "id": "ddos-and-ir",
                "moduleIndex": 1,
                "name": "单元 2 · DDoS 流量清洗与无线电异常检测",
                "description": "结合 3D 粒子流量洪泛与 ADS-B 雷达视图演练异常识别。",
                "resources": [
                    {
                        "id": "res-ddos-guide",
                        "resource_index": 0,
                        "type": "markdown",
                        "expandable": False,
                        "name": "讲义：SYN Flood 与边界清洗防护",
                        "content": "## 流量清洗原理\n\n通过 SYN Cookie、速率阈值与源 IP 信誉分层过滤，在保障正常业务连接的同时丢弃半开洪泛流量。",
                    }
                ],
                "challenges": [
                    {
                        "id": "lab-ddos-mitigate",
                        "challenge_id": 1032,
                        "name": "推演 · SYN Flood 边界清洗策略配置",
                        "description": "调整清洗阈值使正常业务通过率恢复至 98% 以上。",
                        "exercise_mode": "SIMULATION",
                        "runtime_environment": "linux",
                        "solved": False,
                        "solves": 48,
                    }
                ],
            },
        ],
        "studentCount": 68,
        "moduleCount": 2,
        "access": "public",
        "counts": {
            "questions": {"total": 8, "published": 6, "draft": 2, "needsAttention": 0},
            "courseware": {"total": 5, "published": 4, "draft": 1},
            "demos": {"total": 3, "published": 3, "draft": 0},
        },
    },
]
for _c in COURSES:
    _c.update(lastActivityAt=now_iso(), recentActivity=[], challenges=[])


class DemoResource(NS):
    pass


class DemoChallenge(NS):
    pass


class DemoModule(NS):
    def visible(self):
        return True

    def visible_challenges(self, **kwargs):
        return self.challenge_objs

    def solves(self, **kwargs):
        return NS(count=lambda: sum(1 for ch in self.challenge_objs if ch.solved))


class DemoCourse(NS):
    def is_admin(self, user=None):
        return False


def wrap_dojo(course: dict) -> DemoCourse:
    mod_objs = []
    for m in course["modules"]:
        res_objs = [
            DemoResource(
                item_type="resource",
                id=r["id"],
                resource_index=r["resource_index"],
                type=r["type"],
                expandable=r.get("expandable", False),
                name=r["name"],
                content=r["content"],
            )
            for r in m.get("resources", [])
        ]
        ch_objs = [
            DemoChallenge(
                item_type="challenge",
                id=ch["id"],
                challenge_id=ch["challenge_id"],
                name=ch["name"],
                description=ch["description"],
                exercise_mode=ch.get("exercise_mode", "CONTAINER"),
                runtime_environment=ch.get("runtime_environment", "linux"),
                progression_locked=False,
                allow_privileged=True,
                data={},
                solved=ch.get("solved", False),
                solves=ch.get("solves", 42),
            )
            for ch in m.get("challenges", [])
        ]
        unified = list(res_objs) + list(ch_objs)
        mod_objs.append(
            DemoModule(
                id=m["id"],
                module_index=m["moduleIndex"],
                moduleIndex=m["moduleIndex"],
                name=m["name"],
                description=m["description"],
                show_challenges=True,
                resources=res_objs,
                challenges=ch_objs,
                challenge_objs=ch_objs,
                unified_items=unified,
            )
        )
    total_required = sum(len(m.challenge_objs) for m in mod_objs)
    return DemoCourse(
        **{
            **course,
            "dojo_id": course["id"],
            "reference_id": course["referenceId"],
            "modules": mod_objs,
            "modules_count": len(mod_objs),
            "required_challenges_count": total_required,
            "challenges_count": course["counts"]["questions"]["total"],
            "password": None,
            "course": None,
        }
    )


class DemoField:
    def __init__(self, name: str, field_type: str = "text", value: str = ""):
        self.name = name
        self.id = name
        self.field_type = field_type
        self.data = value

    def __call__(self, **attrs):
        attr_str = " ".join(
            f'{k.rstrip("_").replace("_", "-")}="{html.escape(str(v))}"' for k, v in attrs.items()
        )
        return Markup(
            f'<input type="{self.field_type}" name="{self.name}" id="{self.id}" value="{html.escape(self.data)}" {attr_str}>'
        )


class LoginForm:
    def __init__(self):
        self.name = DemoField("name", "text", "demo-student")
        self.password = DemoField("password", "password", "demo")
        self.nonce = DemoField("nonce", "hidden", "xuanjia-demo")


def xj_asset(logical_name: str) -> str:
    rel = DIST_MANIFEST.get(logical_name, f"dist/{logical_name}")
    return f"/themes/core/{rel}"


def demo_url_for(endpoint: str, **values) -> str:
    if endpoint in ("views.themes", "views.themes_beta"):
        return f"/themes/core/{values.get('path', '')}"
    mapping = {
        "auth.login": "/login",
        "auth.register": "/register",
        "auth.logout": "/student",
        "auth.reset_password": "/login",
        "views.settings": "/hacker/",
        "pwncollege_users.view_self": "/hacker/",
        "pwncollege_workspace.view_workspace": "/secure-coding/memory-basics/hw03-safe-sprintf",
        "pwncollege_dojo.join_dojo": "/student",
        "pwncollege_dojo.view_dojo": f"/{values.get('dojo', 'secure-coding')}",
    }
    if endpoint == "pwncollege_dojo.view_dojo_path":
        return f"/{values.get('dojo', 'secure-coding')}/{values.get('path', '')}"
    return mapping.get(endpoint, "/dojos")


app.jinja_env.globals.update(
    url_for=demo_url_for,
    xj_asset=xj_asset,
    authed=lambda: request.path not in ("/login", "/register"),
    registration_visible=lambda: False,
)
app.jinja_env.filters["markdown"] = simple_markdown


def authentic_global_nav(spine_mode: str, clean_path: str) -> list[dict]:
    """Exact navigation structure from dojo_plugin/product/ui_rollout.py."""
    definitions = {
        "global-learn": (
            ("student", "今天", "/student", "calendar"),
            ("dojos", "课程目录", "/dojos", "book-open"),
            ("guide", "AI 助教", "/guide", "sparkles"),
            ("workspace", "实训台", "/secure-coding/memory-basics/hw03-safe-sprintf", "terminal"),
            ("hacker", "成长档案", "/hacker/", "award"),
        ),
        "global-teach": (
            ("courses", "课程中心", "/teacher/courses", "layers"),
            ("cocreate", "AI 共创", "/teacher", "sparkles"),
            ("grades", "成绩管理", "/teacher/grades", "table-2"),
            ("library", "教学素材库", "/teacher/library", "library"),
        ),
        "global-portal": (
            ("home", "首页", "/", "home"),
            ("discover", "发现课程", "/dojos", "book-open"),
        ),
    }
    rows = definitions.get(spine_mode, ())
    def score_href(href: str) -> int:
        target = href.split("?", 1)[0].rstrip("/") or "/"
        if target == "/":
            return 1 if clean_path == "/" else 0
        if clean_path == target:
            return len(target) * 10 + 5
        if clean_path.startswith(target + "/"):
            return len(target) * 10
        return 0

    scores = [score_href(href) for _, _, href, _ in rows]
    best = max(scores, default=0)
    return [
        {
            "key": key,
            "label": label,
            "href": href,
            "icon": icon,
            "current": best > 0 and score == best,
        }
        for (key, label, href, icon), score in zip(rows, scores)
    ]


@app.context_processor
def inject_context():
    clean_path = request.path.rstrip("/") or "/"
    is_teacher = clean_path == "/teacher" or clean_path.startswith("/teacher/")
    is_cocreate = clean_path == "/teacher"
    is_auth_page = clean_path in ("/login", "/register")

    space = "portal" if is_auth_page else ("teach" if is_teacher else "learn")
    scene = "cocreate_workbench" if is_cocreate else ("teacher_studio" if is_teacher else "student_hub")
    shell_layout = "spa" if is_cocreate else "standard"
    spine_mode = f"global-{space}"

    nav_items = authentic_global_nav(spine_mode, clean_path)
    available_spaces = [
        {"id": "learn", "label": "学习", "href": "/student", "shortcut": "⌘⇧1"},
        {"id": "teach", "label": "教学共创", "href": "/teacher", "shortcut": "⌘⇧2"},
    ]
    user_obj = NS(
        id=1,
        name="林晨" if is_teacher else "陈默",
        type="admin" if is_teacher else "user",
        email="demo@example.edu",
        website="",
        affiliation="玄甲公开演示环境",
        country="",
    )
    account_prefs = {"appearance": "light", "palette": "academy", "reducedMotion": False}
    product_data = {
        "mode": "teaching" if is_teacher else ("public" if is_auth_page else "learning"),
        "availableModes": [
            {"id": "learning", "label": "学习", "href": "/student"},
            {"id": "teaching", "label": "教学共创", "href": "/teacher"},
        ],
        "navigation": nav_items,
        "hasTeachRole": True,
        "showGlobalSearch": not is_auth_page,
        "preferences": account_prefs,
        "running": None,
    }
    shell_ctx = {
        "uiVersion": "v4",
        "space": space,
        "spineMode": spine_mode,
        "shellLayout": shell_layout,
        "scene": scene,
        "backAnchor": None,
        "availableSpaces": available_spaces,
        "navigation": nav_items,
        "courseSpine": None,
        "activeNavKey": next((i["key"] for i in nav_items if i["current"]), None),
        "preview": {"active": False, "scopeMismatch": False, "exitEndpoint": "/pwncollege_api/v1/session/preview"},
        "liveSummary": None,
        "theme": "light",
    }

    return {
        "Configs": NS(
            ctf_name="玄甲",
            ctf_description="玄甲全局智能体与网络安全实训教学平台",
            user_mode="users",
            start=None,
            end=None,
            theme_settings={},
            theme_header="",
            theme_footer="",
            version="develop",
            infos=[],
            errors=[],
        ),
        "Session": NS(id=1, name=user_obj.name, type=user_obj.type, nonce="xuanjia-demo-nonce"),
        "User": user_obj,
        "user": user_obj,
        "Plugins": NS(styles="", scripts=""),
        "account_preferences": account_prefs,
        "resolved_theme": "light",
        "is_course_teacher": True,
        "xj_actual_is_teacher": True,
        "xj_actual_is_admin": False,
        "xj_can_manage_course": is_teacher,
        "xj_ui_version": "v4",
        "platform_ui_version": "v4",
        "workbench_ui_version": "v4",
        "agent_role": "teacher",
        "agent_owner_id": 1,
        "scoped_teaching_agent": False,
        "xj_space": space,
        "shell_space": space,
        "xj_spine_mode": spine_mode,
        "xj_shell_layout": shell_layout,
        "xj_scene": scene,
        "xj_shell_context": shell_ctx,
        "xj_available_spaces": available_spaces,
        "xj_s1_navigation": nav_items,
        "xj_live_summary": None,
        "product_context": product_data,
        "product_bootstrap": {"success": True, "data": product_data},
        "dojo_id": "",
        "module_id": "",
        "form": LoginForm(),
        "infos": [],
        "errors": [],
    }


@app.after_request
def set_security_headers(resp: Response) -> Response:
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return resp


CTFD_CORE_FALLBACK_CSS = """
*, *::before, *::after { box-sizing: border-box; }
body { margin: 0; font-family: 'Space Grotesk', -apple-system, BlinkMacSystemFont, 'PingFang SC', 'Microsoft YaHei', sans-serif; color: #0f172a; background: #ffffff; }
"""


@app.get("/themes/core/<path:asset_path>")
@app.get("/themes/beta/<path:asset_path>")
def serve_theme_asset(asset_path: str):
    full = THEME_STATIC / asset_path
    if full.is_file():
        return send_from_directory(THEME_STATIC, asset_path)
    if asset_path in ("css/main.css", "css/core.css", "css/fonts.css"):
        return Response(CTFD_CORE_FALLBACK_CSS if asset_path == "css/main.css" else "", mimetype="text/css")
    abort(404)


@app.get("/healthz")
def healthz():
    return jsonify(status="ok", service="xuanjia-demo", mode="authentic-develop", artifacts=len(ARTIFACTS), ts=now_iso())


# ---------------------------------------------------------------------------
# Authentic `develop` Page Routes (100% original dojo_theme/templates/*.html)
# ---------------------------------------------------------------------------
@app.get("/")
def root_entry():
    return redirect("/student")


@app.get("/student")
@app.get("/learning")
def student_home():
    return render_template(
        "learning.html",
        page_metadata={"title": "今天", "description": "学生学习中心", "canonicalPath": "/student"},
    )


@app.get("/guide")
def student_guide():
    return render_template(
        "student_guide.html",
        page_metadata={"title": "AI 助教", "description": "学生个性化 AI 学习助手", "canonicalPath": "/guide"},
    )


@app.get("/hacker/")
@app.get("/hacker/<username>")
def hacker_profile(username: str | None = None):
    now_dt = dt.datetime.now(dt.timezone.utc)
    profile_overview = {
        "role": "学习者",
        "last_activity": "今天 14:16",
        "solved_count": 14,
        "completion_rate": 68,
        "teaching_course_count": 0,
        "course_count": 3,
        "completed_course_count": 1,
        "active_days": 24,
        "current_streak": 6,
        "best_streak": 11,
        "profile_completion": 100,
        "completion_items": [],
        "learning_focus": [
            {"module": "单元 1 · 内存安全与栈溢出边界修复", "course": COURSES[0]["name"], "url": "/secure-coding/memory-basics", "solved": 2, "total": 2},
            {"module": "单元 1 · TLS 1.3 握手与密码学信任边界", "course": COURSES[1]["name"], "url": "/web-and-protocol-sec/tls-and-trust", "solved": 1, "total": 2},
            {"module": "单元 1 · 震网事件 3D 机理与工控安全", "course": COURSES[2]["name"], "url": "/ics-and-network-defense/ics-stuxnet", "solved": 1, "total": 2},
        ],
        "recent_activity": [
            {"challenge": "实验 01 · 安全字符串拷贝边界实现", "course": COURSES[0]["name"], "module": "内存安全与栈溢出边界修复", "url": "/secure-coding/memory-basics/hw01-safe-strcpy", "date": now_dt, "date_label": "今天"},
            {"challenge": "实验 · TLS 证书链校验与中间人拦截", "course": COURSES[1]["name"], "module": "TLS 1.3 握手与密码学信任边界", "url": "/web-and-protocol-sec/tls-and-trust/lab-tls-mitm", "date": now_dt - dt.timedelta(days=1), "date_label": "昨天"},
        ],
        "courses": [
            {
                "name": c["name"],
                "url": "/" + c["referenceId"],
                "continue_url": "/" + c["referenceId"],
                "completed": i == 0,
                "solved": [6, 5, 3][i],
                "module_count": c["moduleCount"],
                "challenge_count": c["counts"]["questions"]["total"],
                "last_activity_label": ["今天", "昨天", "3 天前"][i],
                "progress": [100, 62, 38][i],
            }
            for i, c in enumerate(COURSES)
        ],
    }
    return render_template(
        "hacker.html",
        badges={1: []},
        profile_overview=profile_overview,
        page_metadata={"title": "成长档案", "description": "学习成长与实践档案", "canonicalPath": "/hacker/"},
    )


@app.get("/teacher")
def teacher_workbench():
    return render_template(
        "teacher_workbench.html",
        page_metadata={"title": "AI 共创", "description": "玄甲教师全局智能体共创工作台", "canonicalPath": "/teacher"},
    )


@app.get("/teacher/courses")
def teacher_courses():
    return render_template(
        "teacher_courses.html",
        page_metadata={"title": "课程中心", "description": "玄甲教师课程中心", "canonicalPath": "/teacher/courses"},
    )


@app.get("/teacher/library")
def teacher_library():
    return render_template(
        "teacher_library.html",
        page_metadata={"title": "教学素材库", "description": "玄甲教学素材与 3D 课件库", "canonicalPath": "/teacher/library"},
    )


@app.get("/teacher/grades")
def teacher_grades():
    return render_template(
        "teacher_grades.html",
        page_metadata={"title": "成绩管理", "description": "玄甲教师成绩簿与过程评测管理", "canonicalPath": "/teacher/grades"},
    )


@app.get("/teacher/artifacts/<artifact_id>/preview")
@app.get("/learning/artifacts/<artifact_id>")
def serve_artifact_preview(artifact_id: str):
    art = ARTIFACT_BY_ID.get(artifact_id)
    if not art:
        abort(404)
    lab_path = LAB_TEMPLATES_DIR / art["file"]
    if not lab_path.is_file():
        abort(404)
    content = lab_path.read_text(encoding="utf-8")
    content = re.sub(
        r"https://cdn\.jsdelivr\.net/npm/three@[^\"']+/build/three\.min\.js",
        "/themes/core/js/vendor/three-r150.min.js",
        content,
    )
    return Response(content, mimetype="text/html; charset=utf-8")


@app.route("/login", methods=["GET", "POST"])
@app.get("/register")
def demo_login():
    if request.method == "POST":
        return redirect("/student")
    return render_template("login.html")


@app.get("/dojos")
def catalog():
    args = request.args
    tab = args.get("tab", "discover")
    topics = ["软件安全", "Web 与协议安全", "工控与网络攻防"]
    rows = [
        {
            "dojo": wrap_dojo(c),
            "solves": [1, 1, 0][i],
            "joined": True if i < 2 else (tab == "mine"),
            "contentType": "CTF",
            "publisher": "玄甲课程",
            "difficulty": "入门" if i == 1 else "进阶",
            "durationMinutes": (i + 1) * 120,
            "topic": topics[i],
        }
        for i, c in enumerate(COURSES)
    ]
    q = args.get("q", "").strip().lower()
    if q:
        rows = [r for r in rows if q in r["dojo"].name.lower() or q in r["dojo"].description.lower()]
    if args.get("topic"):
        rows = [r for r in rows if r["topic"] == args.get("topic")]
    if args.get("difficulty"):
        rows = [r for r in rows if r["difficulty"] == args.get("difficulty")]
    return render_template(
        "dojos.html",
        page_metadata={"title": "课程目录", "description": "探索玄甲网络安全与系统实训课程", "canonicalPath": "/dojos"},
        catalog={
            "tab": tab,
            "query": args.get("q", ""),
            "topic": args.get("topic", ""),
            "difficulty": args.get("difficulty", ""),
            "contentType": args.get("type", ""),
            "duration": args.get("duration", ""),
            "provider": args.get("provider", ""),
            "topics": topics,
            "difficulties": ["入门", "进阶"],
            "rows": rows,
            "total": len(rows),
            "mineCount": 2,
            "discoverCount": len(COURSES),
            "page": 1,
            "totalPages": 1,
            "previousUrl": None,
            "nextUrl": None,
        },
    )


@app.get("/dojo/<course_id>/learning")
def course_learning_dashboard(course_id: str):
    course = next((c for c in COURSES if c["referenceId"] == course_id), COURSES[0])
    value = wrap_dojo(course)
    return render_template(
        "learning_dashboard.html",
        dojo=value,
        page_metadata={"title": f"{value.name} · 成绩掌握度", "description": "课程进度、六维能力画像与成绩记录", "canonicalPath": f"/dojo/{course_id}/learning"},
    )


@app.get("/<course_id>")
def course_detail(course_id: str):
    course = next((c for c in COURSES if c["referenceId"] == course_id), None)
    if not course:
        return redirect("/student")
    value = wrap_dojo(course)
    return render_template(
        "dojo.html",
        dojo=value,
        dojo_user=True,
        page_metadata={"title": value.name, "description": value.description, "canonicalPath": f"/{course_id}"},
        student_course_context={
            "required": value.required_challenges_count,
            "solved": sum(m.solves().count() for m in value.modules),
            "next": {"module": value.modules[0], "nextChallenge": value.modules[0].challenge_objs[0] if value.modules[0].challenge_objs else None},
            "byModuleId": {m.id: {"solved": m.solves().count(), "required": len(m.challenge_objs)} for m in value.modules},
        },
        stats={"users": course["studentCount"]},
    )


@app.get("/<course_id>/<module_id>")
@app.get("/<course_id>/<module_id>/<challenge_id>")
def module_player(course_id: str, module_id: str, challenge_id: str | None = None):
    if course_id in ("themes", "pwncollege_api", "api", "teacher", "dojo", "hacker"):
        abort(404)
    course = next((c for c in COURSES if c["referenceId"] == course_id), COURSES[0])
    value = wrap_dojo(course)
    mod = next((m for m in value.modules if m.id == module_id), value.modules[0])
    idx = value.modules.index(mod)
    prev_mod = value.modules[idx - 1] if idx > 0 else None
    next_mod = value.modules[idx + 1] if idx + 1 < len(value.modules) else None
    user_solves = {ch.challenge_id for ch in mod.challenge_objs if ch.solved}
    total_solves = {ch.challenge_id: ch.solves for ch in mod.challenge_objs}
    return render_template(
        "module.html",
        dojo=value,
        module=mod,
        visible_challenges=mod.challenge_objs,
        user_solves=user_solves,
        total_solves=total_solves,
        current_challenge_id=None,
        active_item_id=challenge_id or (mod.unified_items[0].id if mod.unified_items else None),
        scroll_to_challenge=challenge_id or "",
        resource_progress={"res-stack-guide": "COMPLETED"},
        course_outline=NS(position=idx + 1, total=len(value.modules), previous=prev_mod, next=next_mod),
        assessments=[],
        debate_activities=[],
        page_metadata={"title": f"{value.name} / {mod.name}", "description": mod.description, "canonicalPath": request.path},
    )


# ---------------------------------------------------------------------------
# Authentic Platform REST API (`/pwncollege_api/v1/*`)
# ---------------------------------------------------------------------------
THREADS = {
    "demo-thread-stuxnet": {
        "id": "demo-thread-stuxnet",
        "title": "软件安全 3D 教学演示：震网事件与栈溢出实验室",
        "status": "ACTIVE",
        "pinned": True,
        "dojoId": 103,
        "moduleIndex": 0,
        "updated": now_iso(),
        "messages": [
            {
                "id": "msg-1",
                "role": "user",
                "content": "为《网络攻防推演与工控安全》生成一个可交互 3D 震网（Stuxnet）离心机与 PLC 逻辑劫持演示，并在右侧打开实时预览。",
                "created": now_iso(),
                "metadata": {},
            },
            {
                "id": "msg-2",
                "role": "assistant",
                "content": (
                    "已完成 **震网事件 3D 离心机与 PLC 逻辑劫持演示** 的场景编译与视觉核验，产物已挂载至资源总览与右侧实时预览画布。\n\n"
                    "- **场景机制**：还原 PLC 控制逻辑替换、变频器转速异常波动与监控画面正常读数重放欺骗；\n"
                    "- **交互能力**：支持自由拖拽旋转视角、缩放观测细节、一键切换正常/攻击/重放欺骗状态；\n"
                    "- **资源总览**：左侧「资源总览」已预置 10 套浏览器原生 3D/安全交互实验室，点击任意卡片即可在右侧实时预览。"
                ),
                "created": now_iso(),
                "metadata": {
                    "artifactId": "artifact_stuxnet_3d",
                    "artifacts": [
                        {
                            "artifactId": "artifact_stuxnet_3d",
                            "revisionNumber": 1,
                            "title": "震网事件 3D 离心机与 PLC 逻辑劫持演示",
                            "artifactType": "simulation",
                            "status": "PUBLISHED",
                            "previewUrl": "/teacher/artifacts/artifact_stuxnet_3d/preview",
                            "autoOpenCanvas": True,
                        }
                    ],
                },
            },
        ],
        "context": {},
        "pendingTurns": [],
        "harnessJobs": [],
        "lastEventSequence": 1,
    },
    "demo-thread-ddos": {
        "id": "demo-thread-ddos",
        "title": "DDoS 分布式流量洪泛 3D 粒子攻防实验室",
        "status": "ACTIVE",
        "pinned": False,
        "dojoId": 103,
        "moduleIndex": 1,
        "updated": now_iso(),
        "messages": [
            {
                "id": "msg-d1",
                "role": "user",
                "content": "制作一个 DDoS 分布式流量洪泛 3D 粒子可视化演示，对比无防护与开启边界清洗时的服务可用性。",
                "created": now_iso(),
                "metadata": {},
            },
            {
                "id": "msg-d2",
                "role": "assistant",
                "content": "已生成 **DDoS 分布式流量洪泛 3D 粒子攻防实验室**，可在右侧画布实时切换 SYN Flood 强度与边界清洗开关。",
                "created": now_iso(),
                "metadata": {
                    "artifactId": "artifact_ddos_3d",
                    "artifacts": [
                        {
                            "artifactId": "artifact_ddos_3d",
                            "revisionNumber": 1,
                            "title": "DDoS 分布式流量洪泛 3D 粒子攻防实验室",
                            "artifactType": "simulation",
                            "status": "PUBLISHED",
                            "previewUrl": "/teacher/artifacts/artifact_ddos_3d/preview",
                            "autoOpenCanvas": True,
                        }
                    ],
                },
            },
        ],
        "context": {},
        "pendingTurns": [],
        "harnessJobs": [],
        "lastEventSequence": 1,
    },
}

STUDENT_THREADS = {
    "guide-thread-1": {
        "id": "guide-thread-1",
        "title": "实验 03 · snprintf 边界截断与栈帧分析",
        "status": "ACTIVE",
        "updated": now_iso(),
        "messages": [
            {
                "id": "sm-1",
                "role": "user",
                "content": "目标缓冲区容量为 64 字节，为什么用 snprintf 时还要检查返回值是否大于等于 sizeof(out)？",
                "created": now_iso(),
                "metadata": {},
            },
            {
                "id": "sm-2",
                "role": "assistant",
                "content": (
                    "很好的问题！`snprintf` 最多只会向缓冲区写入 `size - 1` 个字符外加结尾 `\\0`，但它**返回的是“如果不发生截断，本应写入的字符数”**。\n\n"
                    "- 当返回值 `n >= sizeof(out)` 时，说明输入已被静默截断；\n"
                    "- 在安全敏感场景中，静默截断可能导致路径、SQL 或权限字段语义畸变，因此需要显式返回错误码拒绝该输入。"
                ),
                "created": now_iso(),
                "metadata": {},
            },
        ],
    }
}


def build_agent_reply(prompt: str) -> tuple[str, dict]:
    p = prompt.lower()
    if any(k in p for k in ("ddos", "粒子", "流量")):
        return (
            "已为你打开 **DDoS 分布式流量洪泛 3D 粒子攻防实验室** 实时预览。",
            {
                "artifactId": "artifact_ddos_3d",
                "artifacts": [
                    {
                        "artifactId": "artifact_ddos_3d",
                        "revisionNumber": 1,
                        "title": "DDoS 分布式流量洪泛 3D 粒子攻防实验室",
                        "artifactType": "simulation",
                        "status": "PUBLISHED",
                        "previewUrl": "/teacher/artifacts/artifact_ddos_3d/preview",
                        "autoOpenCanvas": True,
                    }
                ],
            },
        )
    if any(k in p for k in ("tls", "握手", "证书")):
        return (
            "已加载 **TLS 1.3 握手协议与中间人拦截交互实验** 到右侧画布。",
            {
                "artifactId": "artifact_tls13",
                "artifacts": [
                    {
                        "artifactId": "artifact_tls13",
                        "revisionNumber": 1,
                        "title": "TLS 1.3 握手协议与中间人拦截交互实验",
                        "artifactType": "simulation",
                        "status": "PUBLISHED",
                        "previewUrl": "/teacher/artifacts/artifact_tls13/preview",
                        "autoOpenCanvas": True,
                    }
                ],
            },
        )
    return (
        f"已收到教学共创请求：「{prompt[:90]}」。\n\n"
        "当前运行在公开脱敏演示模式（不调用外部付费模型 API）。你可以在左侧 **资源总览** 中浏览全部 10 套已构建好的 3D 与安全交互产物，点击任意卡片即可在右侧画布实时交互预览。",
        {},
    )


def ok(data):
    return jsonify(success=True, data=data)


@app.route("/pwncollege_api/v1/<path:path>", methods=["GET", "POST", "PATCH", "DELETE"])
def demo_platform_api(path: str):
    if path.endswith("telemetry"):
        return ok({})
    if path == "auth/login":
        return ok({"redirect": "/student", "next": "/student"})

    courses = copy.deepcopy(COURSES)

    if path == "learning/overview":
        return ok(
            {
                "state": "READY",
                "experience": {"variant": "v2"},
                "nextAction": {
                    "type": "CONTINUE_ATTEMPT",
                    "label": "继续实验",
                    "title": "实验 03 · 栈帧边界与 snprintf 安全修复",
                    "reason": "接着上次保存的进度，完成边界用例核验并查看防泄露 AI 助教引导。",
                    "href": "/secure-coding/memory-basics/hw03-safe-sprintf",
                    "estimatedMinutes": 15,
                    "saved": True,
                    "savedState": "上次工作区代码已保存",
                    "context": {"courseName": COURSES[0]["name"], "courseId": "secure-coding"},
                },
                "assignments": [
                    {
                        "id": 1,
                        "title": "实验 03 · 栈帧边界与 snprintf 安全修复",
                        "courseName": COURSES[0]["name"],
                        "status": "PUBLISHED",
                        "activityState": "IN_PROGRESS",
                        "kind": "LAB",
                        "dueAt": (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=2)).isoformat(),
                        "href": "/secure-coding/memory-basics/hw03-safe-sprintf",
                    },
                    {
                        "id": 2,
                        "title": "推演 · 震网事件 3D 离心机与 PLC 逻辑劫持",
                        "courseName": COURSES[2]["name"],
                        "status": "PUBLISHED",
                        "activityState": "NOT_STARTED",
                        "kind": "LAB",
                        "dueAt": (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=4)).isoformat(),
                        "href": "/ics-and-network-defense/ics-stuxnet",
                    },
                    {
                        "id": 3,
                        "title": "实验 · 参数化查询与 Log4Shell 加固",
                        "courseName": COURSES[1]["name"],
                        "status": "PUBLISHED",
                        "activityState": "NOT_STARTED",
                        "kind": "HOMEWORK",
                        "dueAt": (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=6)).isoformat(),
                        "href": "/web-and-protocol-sec/injection-defense",
                    },
                ],
                "enrolledCourses": [
                    {
                        "name": c["name"],
                        "learningUrl": "/" + c["referenceId"],
                        "moduleCount": c["moduleCount"],
                        "nextItem": {"name": c["modules"][0]["name"]},
                        "progress": {"percent": [68, 50, 25][i], "label": "学习进行中", "state": "IN_PROGRESS"},
                    }
                    for i, c in enumerate(courses)
                ],
                "masterySummary": {
                    "state": "AVAILABLE",
                    "label": "已沉淀 18 条 S3/S4 高可信实践证据，综合能力评估 88.5 分。",
                },
                "profile": {
                    "weakestSkills": [
                        {
                            "label": "格式化字符串边界校验",
                            "course": COURSES[0]["name"],
                            "courseId": "secure-coding",
                            "evidenceCount": 4,
                            "masteryState": {"state": "DEVELOPING", "label": "建议巩固"},
                        },
                        {
                            "label": "工控协议异常溯源",
                            "course": COURSES[2]["name"],
                            "courseId": "ics-and-network-defense",
                            "evidenceCount": 2,
                            "masteryState": {"state": "DEVELOPING", "label": "待强化"},
                        },
                    ]
                },
                "workspace": {"count": 0},
            }
        )

    if path.startswith("learning/dojos/") and path.endswith("/dashboard"):
        now_t = now_iso()
        return jsonify(
            success=True,
            progress={"percent": 68, "completed": 4, "total": 6, "label": "已完成 4 / 6 项必修内容"},
            skills=[
                {"dimension": "reconnaissance_environment", "label": "环境侦察", "mastery": 86, "evidenceCount": 5, "masteryState": {"state": "PROFICIENT", "value": 86, "label": "熟练掌握"}},
                {"dimension": "technical_reasoning", "label": "技术推理", "mastery": 91, "evidenceCount": 6, "masteryState": {"state": "MASTERED", "value": 91, "label": "掌握扎实"}},
                {"dimension": "tool_orchestration", "label": "工具编排", "mastery": 84, "evidenceCount": 5, "masteryState": {"state": "PROFICIENT", "value": 84, "label": "熟练掌握"}},
                {"dimension": "debugging_adaptation", "label": "调试与调整", "mastery": 79, "evidenceCount": 4, "masteryState": {"state": "DEVELOPING", "value": 79, "label": "持续提升"}},
                {"dimension": "solution_validation", "label": "方案验证", "mastery": 94, "evidenceCount": 6, "masteryState": {"state": "MASTERED", "value": 94, "label": "验证严谨"}},
                {"dimension": "safety_independence", "label": "安全与独立性", "mastery": 96, "evidenceCount": 6, "masteryState": {"state": "MASTERED", "value": 96, "label": "独立规范"}},
            ],
            attempts=[
                {
                    "id": "att-101",
                    "epoch": 2,
                    "challengeName": "实验 01 · 安全字符串拷贝边界实现",
                    "moduleName": "单元 1 · 内存安全与栈溢出边界修复",
                    "activityState": "COMPLETED",
                    "assessmentState": "READY",
                    "evidenceState": "COMPLETE",
                    "started": now_t,
                    "submitted": now_t,
                    "assessment": {
                        "id": "asm-101",
                        "totalScore": 96,
                        "objectiveScore": 60,
                        "processScore": 36,
                        "created": now_t,
                        "scorePolicy": {"maxScore": 100},
                        "abilities": {
                            "reconnaissance_environment": {"score": 88, "rationale": "完整核对头文件宏定义与边界约束。"},
                            "technical_reasoning": {"score": 94, "rationale": "准确识别末尾 NUL 字节占位。"},
                            "tool_orchestration": {"score": 86, "rationale": "规范使用 gcc -fsanitize=address 与边界测试集。"},
                            "debugging_adaptation": {"score": 85, "rationale": "针对 ERANGE 返回路径迭代修复一次即通过。"},
                            "solution_validation": {"score": 96, "rationale": "全部 21 组边界用例与哨兵字节核验通过。"},
                            "safety_independence": {"score": 98, "rationale": "独立完成修复，仅通过防泄露 Tutor 核对思路。"},
                        },
                    },
                },
                {
                    "id": "att-102",
                    "epoch": 1,
                    "challengeName": "实验 03 · 栈帧边界与 snprintf 安全修复",
                    "moduleName": "单元 1 · 内存安全与栈溢出边界修复",
                    "activityState": "COMPLETED",
                    "assessmentState": "READY",
                    "evidenceState": "COMPLETE",
                    "started": now_t,
                    "submitted": now_t,
                    "assessment": {
                        "id": "asm-102",
                        "totalScore": 88,
                        "objectiveScore": 54,
                        "processScore": 34,
                        "created": now_t,
                        "scorePolicy": {"maxScore": 100},
                        "abilities": {
                            "technical_reasoning": {"score": 89, "rationale": "准确区分 sizeof(out) 与 strlen(out)。"},
                            "solution_validation": {"score": 91, "rationale": "12/12 边界测试与 ASan 零告警通过。"},
                        },
                    },
                },
            ],
            recommendations=[
                {
                    "rank": 1,
                    "challengeName": "实验 02 · 格式化字符串信息泄露定位",
                    "category": "PWN",
                    "difficulty": 3,
                    "reason": "当前调试与调整维度（79%）仍有提升空间，建议结合 GDB 实践格式化字符串参数偏移定位。",
                    "workspaceUrl": "/secure-coding/format-string/lab02-fmt-leak",
                },
                {
                    "rank": 2,
                    "challengeName": "推演 · 识别 PLC 欺骗重放异常信号",
                    "category": "FORENSICS",
                    "difficulty": 4,
                    "reason": "结合 3D 震网工控推演拓展系统级纵深防御视角。",
                    "workspaceUrl": "/ics-and-network-defense/ics-stuxnet/lab-stuxnet-3d",
                },
            ],
        )

    if path.startswith("learning/dojos/") and path.endswith("/catalog"):
        return jsonify(success=True, items=[])

    if path.startswith("grading/courses/") and path.endswith("/my-grades"):
        return ok(
            {
                "columns": [
                    {"id": "hw01", "title": "实验 01 · 安全字符串拷贝", "maxScore": 100},
                    {"id": "hw02", "title": "实验 02 · 差一错误复现与 PoC", "maxScore": 100},
                    {"id": "hw03", "title": "实验 03 · snprintf 安全修复", "maxScore": 100},
                ],
                "entries": {
                    "hw01": {"score": 96, "status": "GRADED", "comment": "客观 60/60，边界核验与过程证据完整 (36/40)"},
                    "hw02": {"score": 91, "status": "GRADED", "comment": "GDB 轨迹清晰，补丁通过 ASan 全量测试"},
                    "hw03": {"score": 88, "status": "GRADED", "comment": "已通过 12/12 边界用例，建议补充返回值截断日志"},
                },
            }
        )

    if path == "learning/tutor/turns/stream" and request.method == "POST":
        body = request.get_json(silent=True) or {}
        q = (body.get("message") or body.get("content") or "").lower()
        if any(k in q for k in ("flag", "答案", "直接给", "exploit")):
            reply = "防泄露护栏已生效：我可以读取当前题目基线与实时工作区，但禁止直接输出完整答案或动态 Flag。请先检查 `vuln.c` 中 `sprintf` 写入 64 字节栈缓冲区的边界条件。"
        else:
            reply = "结合当前题目基线，建议重点核对 `snprintf(out, sizeof(out), ...)` 的长度参数以及返回值 `n >= sizeof(out)` 的截断处理。"
        sse = (
            f"event: delta\ndata: {json.dumps({'text': reply}, ensure_ascii=False)}\n\n"
            f"event: done\ndata: {json.dumps({'text': reply}, ensure_ascii=False)}\n\n"
        )
        return Response(sse, mimetype="text/event-stream")

    if path.startswith("learning/guide/threads"):
        parts = path.split("/")
        if len(parts) == 3:
            if request.method == "POST":
                tid = f"guide-{uuid.uuid4().hex[:8]}"
                STUDENT_THREADS[tid] = {"id": tid, "title": "新的学习对话", "status": "ACTIVE", "updated": now_iso(), "messages": []}
                return ok({"thread": STUDENT_THREADS[tid]})
            return ok({"threads": list(STUDENT_THREADS.values())})
        tid = parts[3]
        th = STUDENT_THREADS.get(tid) or next(iter(STUDENT_THREADS.values()))
        if path.endswith("/turns/stream"):
            body = request.get_json(silent=True) or {}
            msg = (body.get("content") or body.get("message") or "").strip()
            reply = f"已收到你的问题：「{msg[:80]}」。在公开演示模式下，AI 助教会基于你的课程进度与防泄露规则提供启发式思路引导。"
            th["messages"].append({"id": uuid.uuid4().hex[:8], "role": "user", "content": msg, "created": now_iso()})
            th["messages"].append({"id": uuid.uuid4().hex[:8], "role": "assistant", "content": reply, "created": now_iso()})
            sse = f"event: delta\ndata: {json.dumps({'text': reply}, ensure_ascii=False)}\n\nevent: done\ndata: {json.dumps({'text': reply}, ensure_ascii=False)}\n\n"
            return Response(sse, mimetype="text/event-stream")
        return ok({"thread": th})

    if path == "teaching/context":
        return ok(
            {
                "teacherDojos": courses,
                "asOf": now_iso(),
                "capabilities": {"authoring": True, "cinematic3d": True, "grading": True},
                "skills": [
                    {"id": "ctf-authoring", "name": "动态 Flag CTF 自动化出题与红队修复"},
                    {"id": "cinematic-3d", "name": "Three.js 3D 交互式原理课件生成"},
                    {"id": "trust-grading", "name": "60/40 可信过程评测与学情诊断"},
                ],
                "materials": [],
            }
        )

    if path == "teaching/artifacts":
        return ok({"artifacts": ARTIFACTS, "items": ARTIFACTS, "total": len(ARTIFACTS)})

    if path.startswith("teaching/artifacts/"):
        aid = path.split("/")[2]
        art = ARTIFACT_BY_ID.get(aid) or ARTIFACTS[0]
        return ok({"artifact": art})

    if path == "teaching/courses":
        q = request.args.get("q", "").lower()
        items = [c for c in courses if q in c["name"].lower()]
        return ok(
            {
                "items": items,
                "pagination": {"page": 1, "pageSize": 24, "total": len(items), "hasNext": False},
                "counts": {"all": len(courses), "active": len(courses), "empty": 0},
                "asOf": now_iso(),
            }
        )

    if path.startswith("teaching/courses/"):
        parts = path.split("/")
        course = next((c for c in courses if str(c["id"]) == parts[2] or c["referenceId"] == parts[2]), courses[0])
        if parts[-1] == "workspace":
            totals = {k: sum(cnt.get(k, 0) for cnt in course["counts"].values()) for k in ("published", "draft", "needsAttention")}
            course_arts = [a for a in ARTIFACTS if a["dojoId"] == course["id"]]
            return ok(
                {
                    "course": course,
                    "counts": course["counts"],
                    "modules": course["modules"],
                    "materials": [],
                    "artifacts": course_arts,
                    "attention": [],
                    "recentActivity": [],
                    "publishReadiness": {
                        "state": "review" if totals["draft"] else "ready",
                        "title": "有草稿待发布审阅" if totals["draft"] else "全部内容已通过门禁并发布",
                        "description": "所有已发布题目均通过 Schema、Oracle 与安全红队门禁。",
                        "counts": totals,
                        "href": f"/teacher/courses?dojo={course['referenceId']}&tab=questions",
                    },
                    "evidence": {"asOf": now_iso(), "evidenceCount": 42},
                    "learning": None,
                }
            )
        if parts[-1] == "code":
            return ok({"code": "XJDEMO26", "courseCode": "XJDEMO26"})
        return ok({"items": [], "assignments": [], "counts": course["counts"], "pagination": {"page": 1, "pageSize": 30, "total": 0, "totalPages": 1}})

    if path == "teaching/threads":
        if request.method == "POST":
            tid = f"demo-{uuid.uuid4().hex[:8]}"
            thread = {
                "id": tid,
                "title": (request.json or {}).get("title", "新的 AI 教学共创"),
                "status": "ACTIVE",
                "pinned": False,
                "updated": now_iso(),
                "messages": [],
                "context": {},
                "pendingTurns": [],
                "harnessJobs": [],
                "lastEventSequence": 0,
            }
            THREADS[tid] = thread
            return ok({"thread": thread})
        q = request.args.get("q", "").lower()
        archived = request.args.get("view") == "archived"
        matched = [t for t in THREADS.values() if q in t["title"].lower() and (t["status"] == "ARCHIVED") == archived]
        return ok({"threads": matched})

    if path.startswith("teaching/threads/"):
        parts = path.split("/")
        thread = THREADS.get(parts[2])
        if not thread:
            return jsonify(success=False, error="示例会话不存在。"), 404
        if len(parts) > 3 and parts[3] == "events":
            return ok({"events": [], "nextCursor": thread["lastEventSequence"]})
        if len(parts) > 3 and parts[3] == "fork":
            clone = copy.deepcopy(thread)
            clone.update(id=f"demo-{uuid.uuid4().hex[:8]}", title=thread["title"] + " · 分支", pinned=False, updated=now_iso())
            THREADS[clone["id"]] = clone
            return ok({"thread": clone})
        if len(parts) > 3 and parts[3] == "messages":
            content = ((request.json or {}).get("content") or "").strip()
            if content:
                reply_text, meta = build_agent_reply(content)
                thread["messages"].append({"id": uuid.uuid4().hex[:10], "role": "user", "content": content, "created": now_iso(), "metadata": {}})
                thread["messages"].append({"id": uuid.uuid4().hex[:10], "role": "assistant", "content": reply_text, "created": now_iso(), "metadata": meta})
                thread["lastEventSequence"] += 1
                thread["updated"] = now_iso()
        elif request.method == "PATCH":
            thread.update({k: v for k, v in (request.json or {}).items() if k in ("title", "status", "pinned", "dojoId", "moduleIndex")})
        elif request.method == "DELETE" and parts[2] not in ("demo-thread-stuxnet", "demo-thread-ddos"):
            del THREADS[parts[2]]
        return ok({"thread": thread})

    if path in ("teaching/jobs", "teaching/materials", "teaching/skills"):
        key = path.split("/")[-1]
        return ok({key: [], "items": []})

    if path.startswith("teaching/insights/") or path.startswith("learning/courses/"):
        if INSIGHTS_FIXTURE_PATH.is_file():
            report = json.loads(INSIGHTS_FIXTURE_PATH.read_text(encoding="utf-8"))
            report["course"] = courses[0]
            return ok(report)
        return ok({"course": courses[0], "summary": {}})

    if path.startswith("teaching/gradebook"):
        return ok(
            {
                "courses": [{"id": c["id"], "referenceId": c["referenceId"], "name": c["name"]} for c in courses],
                "columns": [
                    {"id": "hw01", "title": "实验 01 · 安全字符串拷贝", "maxScore": 100},
                    {"id": "hw02", "title": "实验 02 · 格式化字符串定位", "maxScore": 100},
                    {"id": "hw03", "title": "实验 03 · snprintf 安全修复", "maxScore": 100},
                ],
                "students": [
                    {"id": 1, "name": "陈默", "studentId": "20260001", "scores": {"hw01": 96, "hw02": 91, "hw03": 88}},
                    {"id": 2, "name": "林夕", "studentId": "20260002", "scores": {"hw01": 92, "hw02": 95, "hw03": 94}},
                    {"id": 3, "name": "周明", "studentId": "20260003", "scores": {"hw01": 85, "hw02": 82, "hw03": 90}},
                ],
            }
        )

    if path.startswith("search") or path.startswith("omnibox/search"):
        q = request.args.get("q", "").lower()
        return jsonify(
            success=True,
            results={
                "courses": [
                    {"name": c["name"], "link": "/" + c["referenceId"], "kind": "课程", "description": c["description"]}
                    for c in courses
                    if q in c["name"].lower() or q in c["description"].lower()
                ]
            },
        )

    if path == "docker" and request.method == "GET":
        return jsonify(success=True, running=False)

    return ok({"demoMode": True})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run Xuanjia authentic develop showcase server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8088)
    args = parser.parse_args()
    app.run(host=args.host, port=args.port, threaded=True, debug=False)

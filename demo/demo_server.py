"""Xuanjia (AISecEdu) Lightweight Interactive Demo Server.

Serves the real `develop` UI templates, compiled React workbench/shell assets,
10 standalone interactive 3D/cybersecurity WebGL & HTML5 labs, simulated
anti-leak AI Tutor workspace, and ECharts analytics + SHA-256 evidence chain
verifier — with zero PostgreSQL, Docker-in-Docker, KVM, or external LLM API
dependencies.
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import hashlib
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
    session,
)
from jinja2 import ChoiceLoader, FileSystemLoader
from markupsafe import Markup

ROOT = pathlib.Path(__file__).resolve().parents[1]
DEMO_DIR = pathlib.Path(__file__).resolve().parent
THEME_TEMPLATES = ROOT / "dojo_theme" / "templates"
THEME_STATIC = ROOT / "dojo_theme" / "static"
LAB_TEMPLATES_DIR = ROOT / "services" / "agent-runtime" / "lib" / "security" / "templates"
DIST_MANIFEST_PATH = THEME_STATIC / "dist" / "manifest.json"

GITHUB_REPO_URL = os.environ.get("GITHUB_REPO_URL", "https://github.com/Fisherder/Xuanjia")
DEMO_PUBLIC_URL = os.environ.get("DEMO_PUBLIC_URL", "https://xuanjia.fisherder.top")

app = Flask(__name__, template_folder=str(THEME_TEMPLATES), static_folder=None)
app.jinja_loader = ChoiceLoader(
    [
        FileSystemLoader(str(DEMO_DIR / "templates")),
        FileSystemLoader(str(THEME_TEMPLATES)),
    ]
)
app.secret_key = os.environ.get("DEMO_SECRET_KEY", "xuanjia-public-demo-ephemeral-session-key")
app.config["TEMPLATES_AUTO_RELOAD"] = False

try:
    DIST_MANIFEST = json.loads(DIST_MANIFEST_PATH.read_text(encoding="utf-8"))
except Exception:
    DIST_MANIFEST = {}


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def simple_markdown(text: str) -> Markup:
    """Zero-dependency safe Markdown subset renderer for demo templates."""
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
        if s.startswith("- "):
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


INTERACTIVE_LABS = [
    {
        "slug": "stuxnet-centrifuge-3d",
        "file": "stuxnet-centrifuge-3d-lab.html",
        "title": "震网（Stuxnet）离心机 3D 攻防推演",
        "category": "3D 工控安全",
        "engine": "Three.js WebGL",
        "difficulty": "进阶",
        "summary": "3D 交互式还原 PLC 变频劫持与监控画面重放欺骗机制，支持视角旋转、转速失控观测与攻防阶段切换。",
        "badge": "3D 精选",
    },
    {
        "slug": "ddos-3d-particles",
        "file": "ddos-3d-particles-lab.html",
        "title": "DDoS 分布式流量洪泛 3D 粒子实验室",
        "category": "3D 网络攻防",
        "engine": "Three.js WebGL",
        "difficulty": "进阶",
        "summary": "数千级 WebGL 粒子实时模拟正常业务流量、SYN Flood 攻击流量与边界清洗防护策略。",
        "badge": "3D 精选",
    },
    {
        "slug": "cve-log4shell",
        "file": "cve-log4shell-v2-lab.html",
        "title": "Log4Shell (CVE-2021-44228) 漏洞利用链",
        "category": "Web 与供应链安全",
        "engine": "交互式协议沙箱",
        "difficulty": "进阶",
        "summary": "可视化拆解 JNDI 注入、LDAP 跳转与恶意类加载全过程，对比修复前后输入过滤差异。",
        "badge": "高危 CVE",
    },
    {
        "slug": "protocol-tls",
        "file": "protocol-tls-lab.html",
        "title": "TLS 1.3 握手与密钥协商交互实验室",
        "category": "密码学与协议",
        "engine": "状态机交互动画",
        "difficulty": "入门",
        "summary": "逐步单步执行 ClientHello、证书链校验、ECDHE 密钥派生与中间人攻击拦截。",
        "badge": "协议原理",
    },
    {
        "slug": "sqli-lab",
        "file": "sqli-lab.html",
        "title": "SQL 注入与参数化查询对照实验室",
        "category": "Web 安全",
        "engine": "实时语法树解析",
        "difficulty": "入门",
        "summary": "实时输入 Payload 观察 SQL AST 拼接变化与绕过逻辑，并一键切换 PreparedStatement 防御效果。",
        "badge": "经典实战",
    },
    {
        "slug": "zkp-cave",
        "file": "zkp-cave-lab.html",
        "title": "零知识证明（阿里巴巴洞穴）交互推演",
        "category": "现代密码学",
        "engine": "概率验证可视化",
        "difficulty": "入门",
        "summary": "扮演证明者与验证者进行多轮挑战-响应，直观理解完备性、可靠性与零知识性。",
        "badge": "交互推演",
    },
    {
        "slug": "canbus-injection",
        "file": "canbus-injection-lab.html",
        "title": "车载 CAN 总线帧注入与仲裁机制",
        "category": "车联网安全",
        "engine": "总线波形仿真",
        "difficulty": "进阶",
        "summary": "模拟 ECU 广播总线、ID 优先级仲裁与恶意仪表盘/制动控制帧注入检测。",
        "badge": "IoT/车联网",
    },
    {
        "slug": "adsb-ghost-flights",
        "file": "adsb-ghost-flights-lab.html",
        "title": "航空 ADS-B 广播欺骗与幽灵航班检测",
        "category": "无线电安全",
        "engine": "空域雷达仿真",
        "difficulty": "进阶",
        "summary": "在空域雷达视图中构造虚假 ADS-B 报文并演练多源交叉轨迹异常识别。",
        "badge": "雷达仿真",
    },
    {
        "slug": "ransomware-simulation",
        "file": "ransomware-simulation-lab.html",
        "title": "勒索软件加密链路与应急隔离推演",
        "category": "终端应急响应",
        "engine": "主机行为沙箱",
        "difficulty": "中级",
        "summary": "观测混合加密密钥交换、卷影副本清理行为与微隔离/备份恢复响应流程。",
        "badge": "应急响应",
    },
    {
        "slug": "phishing-defense",
        "file": "phishing-lab.html",
        "title": "钓鱼邮件溯源与 SPF/DKIM/DMARC 研判",
        "category": "社会工程与运营",
        "engine": "邮件头取证",
        "difficulty": "入门",
        "summary": "分析伪造邮件头、同形异义域名与认证记录，完成高危钓鱼样本研判训练。",
        "badge": "蓝队研判",
    },
]

LAB_BY_SLUG = {lab["slug"]: lab for lab in INTERACTIVE_LABS}

COURSES = [
    {
        "id": 101,
        "referenceId": "secure-coding",
        "name": "软件安全与漏洞攻防实战",
        "description": "从栈帧布局、格式化字符串、内存破坏到边界安全修复，结合隔离容器工作区与 AI Tutor 伴随辅导完成全流程实战。",
        "modules": [
            {
                "id": "memory-basics",
                "moduleIndex": 0,
                "name": "单元 1 · 内存布局与栈溢出原理",
                "description": "理解函数调用栈帧、返回地址保护与安全拷贝边界。",
            },
            {
                "id": "format-string",
                "moduleIndex": 1,
                "name": "单元 2 · 格式化字符串与任意读写",
                "description": "通过 GDB 与源码逐行字节核验定位格式化字符串风险。",
            },
            {
                "id": "defensive-coding",
                "moduleIndex": 2,
                "name": "单元 3 · 安全编码与静态/动态防御",
                "description": "落地 Canary、ASLR、NX 与最小权限代码修复。",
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
                "name": "单元 1 · TLS 1.3 与信任边界",
                "description": "交互式验证握手状态机、证书链与中间人拦截。",
            },
            {
                "id": "injection-defense",
                "moduleIndex": 1,
                "name": "单元 2 · 注入攻击与纵深防御",
                "description": "覆盖 SQLi、JNDI/Log4Shell 与安全输入校验边界。",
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
        "description": "以 3D 可视化推演震网工控攻击、DDoS 流量清洗、CAN 总线注入与应急溯源全过程。",
        "modules": [
            {
                "id": "ics-stuxnet",
                "moduleIndex": 0,
                "name": "单元 1 · 工控系统与震网事件 3D 剖析",
                "description": "观察 PLC 频率篡改与欺骗重放的双链路攻击机制。",
            },
            {
                "id": "ddos-and-ir",
                "moduleIndex": 1,
                "name": "单元 2 · DDoS 流量清洗与勒索应急响应",
                "description": "结合 3D 粒子态势与主机取证日志完成闭环处置。",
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
    for _m in _c["modules"]:
        _m["challenges"] = []


class DemoModule(NS):
    def visible(self):
        return True

    def visible_challenges(self, **kwargs):
        return [1, 2, 3, 4]

    def solves(self, **kwargs):
        return NS(count=lambda: self.solved)


class DemoCourse(NS):
    def is_admin(self, user):
        return False


def wrap_dojo(course: dict) -> DemoCourse:
    return DemoCourse(
        **{
            **course,
            "reference_id": course["referenceId"],
            "modules": [
                DemoModule(**m, solved=3 if i == 0 else (1 if i == 1 else 0))
                for i, m in enumerate(course["modules"])
            ],
            "modules_count": course["moduleCount"],
            "required_challenges_count": course["moduleCount"] * 4,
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
        return Markup(f'<input type="{self.field_type}" name="{self.name}" id="{self.id}" value="{html.escape(self.data)}" {attr_str}>')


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
        path = values.get("path", "")
        return f"/themes/core/{path}"
    mapping = {
        "auth.login": "/login",
        "auth.register": "/register",
        "auth.logout": "/",
        "auth.reset_password": "/login",
        "views.settings": "/student",
        "pwncollege_users.view_self": "/student",
        "pwncollege_workspace.view_workspace": "/demo/workspace",
        "pwncollege_dojo.join_dojo": "/student",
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


@app.context_processor
def inject_context():
    path = request.path
    is_teacher = path.startswith("/teacher")
    is_auth_page = path in ("/login", "/register")
    nav_items = (
        [
            {"label": "AI 共创", "href": "/teacher?view=conversation", "current": path == "/teacher"},
            {"label": "课程中心", "href": "/teacher/courses", "current": path.startswith("/teacher/courses")},
            {"label": "3D 实验室", "href": "/demo/labs", "current": path.startswith("/demo/labs")},
            {"label": "学情大屏", "href": "/demo/analytics", "current": path.startswith("/demo/analytics")},
        ]
        if is_teacher
        else [
            {"label": "今天", "href": "/student", "current": path in ("/student", "/learning")},
            {"label": "课程目录", "href": "/dojos", "current": path.startswith("/dojos")},
            {"label": "实训与 Tutor", "href": "/demo/workspace", "current": path.startswith("/demo/workspace")},
            {"label": "3D 实验室", "href": "/demo/labs", "current": path.startswith("/demo/labs")},
            {"label": "学情画像", "href": "/demo/analytics", "current": path.startswith("/demo/analytics")},
        ]
    )
    user_obj = NS(
        id=1,
        name="林晨（教师演示账号）" if is_teacher else "陈默（学生演示账号）",
        type="admin" if is_teacher else "user",
        email="demo@example.edu",
    )
    return {
        "Configs": NS(
            ctf_name="玄甲 · AI 智能体实训平台",
            ctf_description="一体化网络安全课程、隔离实训与全局 AI 智能体教学平台（公开演示版）",
            user_mode="users",
            start=None,
            end=None,
            theme_settings={},
            theme_header="",
            theme_footer="",
            version="develop-showcase",
            infos=[],
            errors=[],
        ),
        "Session": NS(
            id=1,
            name=user_obj.name,
            type=user_obj.type,
            nonce="xuanjia-demo-nonce",
        ),
        "User": user_obj,
        "user": user_obj,
        "Plugins": NS(styles="", scripts=""),
        "actual_is_teacher": is_teacher,
        "actual_is_admin": is_teacher,
        "preview_active": False,
        "preview_mismatch": False,
        "xj_ui_version": "v4",
        "workbench_ui_version": "v4",
        "product_context": {
            "mode": "portal" if is_auth_page else ("teach" if is_teacher else "learn"),
            "availableModes": ["learn", "teach"],
            "navigation": nav_items,
            "hasTeachRole": True,
            "showGlobalSearch": not is_auth_page,
            "isPreviewStudent": False,
            "previewScopeMismatch": False,
        },
        "product_bootstrap": {
            "mode": "portal" if is_auth_page else ("teach" if is_teacher else "learn"),
            "availableModes": ["learn", "teach"],
            "hasTeachRole": True,
            "authed": not is_auth_page,
            "userName": user_obj.name,
            "demoMode": True,
        },
        "dojo_id": "",
        "module_id": "",
        "form": LoginForm(),
        "infos": [],
        "errors": [],
        "github_repo_url": GITHUB_REPO_URL,
        "demo_public_url": DEMO_PUBLIC_URL,
        "labs_count": len(INTERACTIVE_LABS),
    }


SHOWCASE_BAR_HTML = f"""
<div id="xj-showcase-ribbon" style="position:fixed;bottom:14px;right:14px;z-index:2147483000;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC',sans-serif;font-size:12px;">
  <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;background:rgba(15,23,42,0.92);color:#e2e8f0;padding:7px 11px;border-radius:999px;border:1px solid rgba(148,163,184,0.28);box-shadow:0 10px 30px rgba(2,6,23,0.42);backdrop-filter:blur(10px);">
    <span style="display:inline-flex;align-items:center;gap:5px;font-weight:700;color:#38bdf8;padding-right:4px;">
      <span style="width:7px;height:7px;border-radius:50%;background:#22c55e;display:inline-block;"></span>
      玄甲 Demo
    </span>
    <a href="/" style="color:#f8fafc;text-decoration:none;padding:3px 8px;border-radius:999px;background:rgba(255,255,255,0.08);">总览</a>
    <a href="/student" style="color:#e2e8f0;text-decoration:none;padding:3px 8px;border-radius:999px;">学生端</a>
    <a href="/teacher" style="color:#e2e8f0;text-decoration:none;padding:3px 8px;border-radius:999px;">AI共创</a>
    <a href="/teacher/courses" style="color:#e2e8f0;text-decoration:none;padding:3px 8px;border-radius:999px;">课程中心</a>
    <a href="/demo/labs" style="color:#7dd3fc;text-decoration:none;padding:3px 8px;border-radius:999px;background:rgba(56,189,248,0.14);font-weight:600;">3D实验室(10)</a>
    <a href="/demo/workspace" style="color:#e2e8f0;text-decoration:none;padding:3px 8px;border-radius:999px;">实训&amp;Tutor</a>
    <a href="/demo/analytics" style="color:#e2e8f0;text-decoration:none;padding:3px 8px;border-radius:999px;">学情&amp;证据链</a>
    <a href="{GITHUB_REPO_URL}" target="_blank" rel="noopener" style="color:#a5f3fc;text-decoration:none;padding:3px 8px;border-radius:999px;border:1px solid rgba(56,189,248,0.35);">GitHub ↗</a>
    <button type="button" onclick="this.closest('#xj-showcase-ribbon').remove()" aria-label="关闭切换条" style="background:none;border:none;color:#94a3b8;cursor:pointer;font-size:14px;line-height:1;padding:0 2px;">×</button>
  </div>
</div>
"""


@app.after_request
def attach_showcase_ribbon(resp: Response) -> Response:
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if (
        resp.status_code == 200
        and resp.mimetype == "text/html"
        and request.path not in ("/", "/healthz")
        and not request.path.startswith("/demo/labs/")
    ):
        body = resp.get_data(as_text=True)
        if "</body>" in body and "xj-showcase-ribbon" not in body:
            resp.set_data(body.replace("</body>", SHOWCASE_BAR_HTML + "</body>"))
    return resp


# ---------------------------------------------------------------------------
# Static assets & graceful shim for upstream CTFd core CSS
# ---------------------------------------------------------------------------
CTFD_CORE_FALLBACK_CSS = """
*, *::before, *::after { box-sizing: border-box; }
body { margin: 0; font-family: 'Space Grotesk', -apple-system, BlinkMacSystemFont, 'PingFang SC', 'Microsoft YaHei', sans-serif; color: #0f172a; background: #f8fafc; }
.container { max-width: 1200px; margin: 0 auto; padding: 0 20px; }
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
    return jsonify(status="ok", service="xuanjia-demo", labs=len(INTERACTIVE_LABS), ts=now_iso())


# ---------------------------------------------------------------------------
# Public Showcase Pages
# ---------------------------------------------------------------------------
@app.get("/")
def showcase_home():
    return render_template("showcase_home.html", labs=INTERACTIVE_LABS, courses=COURSES)


@app.get("/demo/labs")
def labs_gallery():
    return render_template("labs_gallery.html", labs=INTERACTIVE_LABS)


@app.get("/demo/labs/<slug>")
def render_interactive_lab(slug: str):
    lab = LAB_BY_SLUG.get(slug)
    if not lab:
        abort(404)
    lab_path = LAB_TEMPLATES_DIR / lab["file"]
    if not lab_path.is_file():
        abort(404)
    content = lab_path.read_text(encoding="utf-8")
    # Self-host Three.js from local vendor bundle so 3D labs load instantly without CDN dependency
    content = re.sub(
        r"https://cdn\.jsdelivr\.net/npm/three@[^\"']+/build/three\.min\.js",
        "/themes/core/js/vendor/three-r150.min.js",
        content,
    )
    back_pill = (
        '<div style="position:fixed;top:12px;left:12px;z-index:2147483000;display:flex;gap:8px;font-family:-apple-system,BlinkMacSystemFont,sans-serif;">'
        '<a href="/demo/labs" style="background:rgba(15,23,42,0.88);color:#f8fafc;text-decoration:none;padding:6px 12px;border-radius:999px;font-size:12px;font-weight:600;border:1px solid rgba(148,163,184,0.35);backdrop-filter:blur(8px);">← 返回实验室列表</a>'
        '<a href="/" style="background:rgba(15,23,42,0.88);color:#38bdf8;text-decoration:none;padding:6px 12px;border-radius:999px;font-size:12px;font-weight:600;border:1px solid rgba(56,189,248,0.35);backdrop-filter:blur(8px);">玄甲总览</a>'
        "</div>"
    )
    if "<body>" in content:
        content = content.replace("<body>", "<body>" + back_pill, 1)
    elif "</body>" in content:
        content = content.replace("</body>", back_pill + "</body>", 1)
    return Response(content, mimetype="text/html; charset=utf-8")


@app.get("/demo/workspace")
def demo_workspace():
    return render_template("workspace_demo.html")


@app.get("/demo/analytics")
def demo_analytics():
    # Build deterministic SHA-256 hash chain for real cryptographic verification in browser
    raw_events = [
        {
            "seq": 1,
            "time": "14:02:11",
            "trust": "S4",
            "source": "Container-Runtime",
            "action": "启动隔离沙箱 hw03-safe-sprintf (Kata/Nix)",
            "detail": "workspace=isolated-ro-challenge; uid=1000; digest_ok=true",
        },
        {
            "seq": 2,
            "time": "14:04:38",
            "trust": "S3",
            "source": "Command-Audit",
            "action": "执行 checksec & gdb 静态/动态分析",
            "detail": "cmd='checksec --file=/challenge/vuln && gdb -q /challenge/vuln'",
        },
        {
            "seq": 3,
            "time": "14:08:52",
            "trust": "S2",
            "source": "AI-Tutor-Guard",
            "action": "学生提问“为什么 buf 溢出后返回地址被改写”",
            "detail": "policy=anti-leak-socratic; direct_exploit_blocked=true",
        },
        {
            "seq": 4,
            "time": "14:15:19",
            "trust": "S4",
            "source": "Source-Patch-Verifier",
            "action": "修复 sprintf -> snprintf 并通过边界字节核验",
            "detail": "diff_lines=+3/-1; boundary_tests=12/12 passed; asan=clean",
        },
        {
            "seq": 5,
            "time": "14:16:04",
            "trust": "S4",
            "source": "Flag-Oracle",
            "action": "私有声明式 Oracle 校验通过并签发动态 Flag",
            "detail": "objective_score=60/60; process_score=36/40; total=96/100",
        },
    ]
    prev_hash = "0" * 64
    evidence_chain = []
    for ev in raw_events:
        payload = f"{prev_hash}|{ev['seq']}|{ev['time']}|{ev['trust']}|{ev['source']}|{ev['action']}|{ev['detail']}"
        curr_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        evidence_chain.append({**ev, "prevHash": prev_hash, "hash": curr_hash, "payload": payload})
        prev_hash = curr_hash
    return render_template("analytics_demo.html", evidence_chain=evidence_chain)


# ---------------------------------------------------------------------------
# Real `develop` UI Routes (Zero-login, backed by in-memory showcase state)
# ---------------------------------------------------------------------------
@app.get("/student")
@app.get("/learning")
def student_home():
    return render_template(
        "learning.html",
        page_metadata={"title": "今天的学习 · 玄甲 Demo", "description": "学生学习中心在线演示", "canonicalPath": request.path},
    )


@app.get("/teacher")
def teacher_workbench():
    return render_template(
        "teacher_workbench.html",
        page_metadata={"title": "教师 AI 共创工作台 · 玄甲 Demo", "description": "全局智能体教学工作台在线演示", "canonicalPath": request.path},
    )


@app.get("/teacher/courses")
def teacher_courses():
    return render_template(
        "teacher_courses.html",
        page_metadata={"title": "教师课程中心 · 玄甲 Demo", "description": "课程与发布管理在线演示", "canonicalPath": request.path},
    )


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
            "solves": 4 if i == 0 else (2 if i == 1 else 0),
            "joined": True if i < 2 else (tab == "mine"),
            "contentType": "CTF",
            "publisher": "玄甲公开演示课程",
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


@app.get("/<course_id>")
@app.get("/dojo/<course_id>/learning")
def course_detail(course_id: str):
    course = next((c for c in COURSES if c["referenceId"] == course_id), None)
    if not course:
        return redirect("/demo/workspace")
    value = wrap_dojo(course)
    return render_template(
        "dojo.html",
        dojo=value,
        dojo_user=True,
        student_course_context={
            "required": value.required_challenges_count,
            "solved": 4,
            "next": {"module": value.modules[0], "nextChallenge": None},
            "byModuleId": {m.id: {"solved": m.solved, "required": 4} for m in value.modules},
        },
        stats={"users": course["studentCount"]},
    )


@app.get("/<course_id>/<path:subpath>")
def course_unit_fallback(course_id: str, subpath: str):
    if course_id in ("themes", "demo", "pwncollege_api", "api"):
        abort(404)
    return redirect("/demo/workspace")


# ---------------------------------------------------------------------------
# Simulated Workbench & Platform API (`/pwncollege_api/v1/*`)
# ---------------------------------------------------------------------------
THREADS = {
    "demo-thread-stuxnet": {
        "id": "demo-thread-stuxnet",
        "title": "设计「软件安全」栈溢出 + 震网 3D 交互实验课",
        "status": "ACTIVE",
        "pinned": True,
        "dojoId": 101,
        "moduleIndex": 0,
        "updated": now_iso(),
        "messages": [
            {
                "id": "msg-1",
                "role": "user",
                "content": "请为《软件安全与漏洞攻防实战》规划一节 45 分钟实验课：包含栈帧溢出安全修复题、私有声明式评测门禁，并配套一个可交互 3D 原理演示。",
                "created": now_iso(),
                "metadata": {},
            },
            {
                "id": "msg-2",
                "role": "assistant",
                "content": (
                    "已完成本节实验课的**全局智能体规划与多工具协同编排**（Demo 沙箱模式展示真实产出的结构与流程）：\n\n"
                    "### 1. 教学节奏与任务拆解\n"
                    "- **阶段一 · 概念可视化（10 min）**：加载 WebGL 交互实验室，直观展示攻击链路与边界失效过程；\n"
                    "- **阶段二 · 隔离容器实训（25 min）**：学生在浏览器 VSCode + Linux 工作区定位 `sprintf` 越界风险并改为 `snprintf`；\n"
                    "- **阶段三 · 可信评测与复盘（10 min）**：自动触发 12 组边界用例 + ASan 检测 + 60/40 过程证据评分。\n\n"
                    "### 2. 质量门禁（验证 → 红队 → 修复 → 复验）\n"
                    "- **Oracle 合约**：基于私有声明式 Flag Gate，校验真实编译产物与边界输入行为；\n"
                    "- **Tutor 防泄露策略**：绑定当前题目基线与实时工作区文件，只提供分层引导，禁止输出完整 Exploit 或 Flag。\n\n"
                    "👉 你可以直接点击右下角切换条进入 **[3D 实验室(10)](/demo/labs)** 体验真实渲染的 3D 场景，或点击 **[实训&Tutor](/demo/workspace)** 体验防泄露伴随辅导，也可以继续在这里输入你的教学需求。"
                ),
                "created": now_iso(),
                "metadata": {},
            },
        ],
        "context": {},
        "pendingTurns": [],
        "harnessJobs": [],
        "lastEventSequence": 1,
    },
    "demo-thread-grading": {
        "id": "demo-thread-grading",
        "title": "审阅班级第 3 次实验 60/40 过程评分与异常轨迹",
        "status": "ACTIVE",
        "pinned": False,
        "dojoId": 101,
        "moduleIndex": 1,
        "updated": now_iso(),
        "messages": [
            {
                "id": "msg-g1",
                "role": "user",
                "content": "汇总本周班级在「内存安全边界验证」实验中的主要卡点，并标出需要人工复核的过程证据异常。",
                "created": now_iso(),
                "metadata": {},
            },
            {
                "id": "msg-g2",
                "role": "assistant",
                "content": (
                    "已基于 **126 名学生** 的提交结果与 **S1–S4 过程证据链** 完成汇总：\n\n"
                    "- **高频卡点（占比 41%）**：忽略 `snprintf` 返回值截断语义与末尾 `\\0` 字节边界；\n"
                    "- **过程分分布**：平均客观分 `54.2 / 60`，平均可信过程分 `33.8 / 40`；\n"
                    "- **异常轨迹提示**：检出 2 例“无调试过程直接提交完整补丁”的 S1 低信任轨迹，已标记为待教师复核。\n\n"
                    "👉 完整可视化雷达图与 SHA-256 证据链校验请前往 **[学情&证据链](/demo/analytics)** 查看。"
                ),
                "created": now_iso(),
                "metadata": {},
            },
        ],
        "context": {},
        "pendingTurns": [],
        "harnessJobs": [],
        "lastEventSequence": 1,
    },
}


def build_demo_agent_reply(prompt: str) -> str:
    p = prompt.lower()
    if any(k in p for k in ("3d", "三维", "可视化", "震网", "ddos", "动画")):
        return (
            "**[全局智能体 · 3D 交互编排技能已触发（Demo 模式）]**\n\n"
            f"已解析你的需求：「{prompt[:80]}」。在完整生产环境中，Agent 会依次执行 `director_pass → scene_ir_compile → visual_critique → sandbox_preview`。\n\n"
            "当前公网 Demo 已为你预编译 **10 套可直接在浏览器运行的 WebGL / HTML5 交互实验室**：\n"
            "- [震网离心机 3D 攻防推演](/demo/labs/stuxnet-centrifuge-3d)\n"
            "- [DDoS 3D 粒子流量洪泛](/demo/labs/ddos-3d-particles)\n"
            "- [Log4Shell 漏洞利用链](/demo/labs/cve-log4shell)\n"
            "- [TLS 1.3 握手协议实验室](/demo/labs/protocol-tls)"
        )
    if any(k in p for k in ("评分", "证据", "学情", "画像", "作弊", "哈希")):
        return (
            "**[全局智能体 · 可信评测与学情分析技能已触发（Demo 模式）]**\n\n"
            "玄甲采用 **60% 客观结果 + 40% 可信过程** 的可解释评测体系：\n"
            "1. **S1–S4 信任分级**：优先采信来自容器运行时与声明式 Oracle 的 S4 高可信证据；\n"
            "2. **逐事件 SHA-256 哈希链**：将命令轨迹、补丁快照与 Tutor 交互串联，支持一键防篡改校验；\n"
            "3. 前往 **[学情&证据链](/demo/analytics)** 可实时触发前端 Web Crypto 哈希链验证。"
        )
    return (
        "**[全局智能体 · 教学规划与工具网关响应（Demo 模式）]**\n\n"
        f"已收到你的输入：「{prompt[:100]}」。\n\n"
        "在公开演示环境中，为了保证零 API 泄露风险与毫秒级响应，当前工作台采用 **预置策略回放引擎**：\n"
        "- **规划层**：先判断任务属于分析咨询、文件生成还是平台原生实训出题；\n"
        "- **执行层**：调用 `agent_skills/` 技能目录并通过质量门禁（Schema → Oracle → Red-Team → Re-Verify）；\n"
        "- 你可以输入包含 `3D`、`评分`、`出题` 等关键词体验不同技能路由，或点击右下角切换条浏览 **3D 实验室** 与 **防泄露 Tutor**。"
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
                    "title": "hw03 · 安全格式化输出与栈边界修复",
                    "reason": "检测到上次保存的补丁尚未通过 12 组边界用例，继续在工作区中完成修复并获取动态 Flag。",
                    "href": "/demo/workspace",
                    "estimatedMinutes": 15,
                    "saved": True,
                    "savedState": "上次工作区代码与调试记录已持久化",
                    "context": {"courseName": COURSES[0]["name"], "courseId": "secure-coding"},
                },
                "assignments": [
                    {
                        "id": 1,
                        "title": "实验 03 · 栈帧边界与安全拷贝修复",
                        "courseName": COURSES[0]["name"],
                        "status": "PUBLISHED",
                        "activityState": "IN_PROGRESS",
                        "kind": "LAB",
                        "dueAt": (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=2)).isoformat(),
                        "href": "/demo/workspace",
                    },
                    {
                        "id": 2,
                        "title": "交互实验 · TLS 1.3 握手与中间人拦截",
                        "courseName": COURSES[1]["name"],
                        "status": "PUBLISHED",
                        "activityState": "NOT_STARTED",
                        "kind": "LAB",
                        "dueAt": (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=5)).isoformat(),
                        "href": "/demo/labs/protocol-tls",
                    },
                    {
                        "id": 3,
                        "title": "3D 推演 · 震网离心机工控攻击链剖析",
                        "courseName": COURSES[2]["name"],
                        "status": "PUBLISHED",
                        "activityState": "NOT_STARTED",
                        "kind": "HOMEWORK",
                        "dueAt": (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=7)).isoformat(),
                        "href": "/demo/labs/stuxnet-centrifuge-3d",
                    },
                ],
                "enrolledCourses": [
                    {
                        "name": c["name"],
                        "learningUrl": "/" + c["referenceId"],
                        "moduleCount": c["moduleCount"],
                        "nextItem": {"name": c["modules"][0]["name"]},
                        "progress": {
                            "percent": [68, 42, 25][i],
                            "label": "学习进行中",
                            "state": "IN_PROGRESS",
                        },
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
                "workspace": {"count": 1},
            }
        )

    if path == "dojos/enrollment/code":
        return ok({"course": {"name": COURSES[0]["name"], "learningUrl": "/secure-coding"}, "enrollment": {"alreadyEnrolled": True}})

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
            totals = {
                k: sum(cnt.get(k, 0) for cnt in course["counts"].values())
                for k in ("published", "draft", "needsAttention")
            }
            return ok(
                {
                    "course": course,
                    "counts": course["counts"],
                    "modules": course["modules"],
                    "materials": [],
                    "artifacts": [],
                    "attention": [],
                    "recentActivity": [],
                    "publishReadiness": {
                        "state": "review" if totals["draft"] else "ready",
                        "title": "有草稿待发布审阅" if totals["draft"] else "全部内容已通过门禁并发布",
                        "description": "所有已发布题目均通过 Schema、Oracle 与安全红队门禁。",
                        "counts": totals,
                        "href": "/demo/labs",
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
                "title": (request.json or {}).get("title", "新的 AI 教学共创会话"),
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
        matched = [
            t
            for t in THREADS.values()
            if q in t["title"].lower() and (t["status"] == "ARCHIVED") == archived
        ]
        return ok({"threads": matched})

    if path.startswith("teaching/threads/"):
        parts = path.split("/")
        thread = THREADS.get(parts[2])
        if not thread:
            return jsonify(success=False, error="示例会话不存在，请切换已有会话或新建会话。"), 404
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
                thread["messages"].append(
                    {"id": uuid.uuid4().hex[:10], "role": "user", "content": content, "created": now_iso(), "metadata": {}}
                )
                thread["messages"].append(
                    {
                        "id": uuid.uuid4().hex[:10],
                        "role": "assistant",
                        "content": build_demo_agent_reply(content),
                        "created": now_iso(),
                        "metadata": {},
                    }
                )
                thread["lastEventSequence"] += 1
                thread["updated"] = now_iso()
        elif request.method == "PATCH":
            thread.update({k: v for k, v in (request.json or {}).items() if k in ("title", "status", "pinned", "dojoId", "moduleIndex")})
        elif request.method == "DELETE" and parts[2] not in ("demo-thread-stuxnet", "demo-thread-grading"):
            del THREADS[parts[2]]
        return ok({"thread": thread})

    if path in ("teaching/jobs", "teaching/artifacts", "teaching/materials", "teaching/skills"):
        key = path.split("/")[-1]
        return ok({key: [], "items": []})

    if path.startswith("teaching/insights/") and request.method == "GET":
        fixture = ROOT / "test" / "fixtures" / "insights-report.json"
        if fixture.is_file():
            report = json.loads(fixture.read_text(encoding="utf-8"))
            report["course"] = courses[0]
            return ok(report)
        return ok({"course": courses[0], "summary": {}})

    if path.startswith("search"):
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

    return ok({"demoMode": True, "message": "公开演示沙箱模式：该后端写操作已模拟完成。"})


@app.post("/api/demo/tutor")
def demo_tutor_reply():
    """Simulated Anti-Leak Socratic AI Tutor for the Interactive Workspace Demo."""
    payload = request.get_json(silent=True) or {}
    question = (payload.get("question") or "").strip()
    q_lower = question.lower()

    if any(k in q_lower for k in ("flag", "答案", "直接给", "exploit", "payload", "完整代码")):
        return jsonify(
            policy="ANTI_LEAK_BLOCKED",
            trustTag="S2 · 防泄露门禁已拦截",
            reply=(
                "🛡️ **防泄露护栏已生效**：我可以看到当前容器的私有基准与 Oracle 规则，但不能直接给出最终完整答案或动态 Flag。\n\n"
                "不过我可以按你当前的源码位置给你一步提示：先观察 `vuln.c` 第 14 行 `sprintf(out, ...)` 写入目标缓冲区 `char out[64]` 时，是否限制了最大写入字节数？"
                "试着思考把 `sprintf` 替换成哪个带长度上限的标准库函数，并核对第 2 个参数应该传 `sizeof(out)` 还是 `strlen(out)`。"
            ),
        )
    if any(k in q_lower for k in ("snprintf", "修复", "边界", "sizeof", "截断")):
        return jsonify(
            policy="SOCRATIC_GUIDE",
            trustTag="S3 · 已关联实时工作区上下文",
            reply=(
                "思路非常准确！使用 `snprintf(out, sizeof(out), \"user=%s\", input)` 时有两个关键细节值得你验证：\n"
                "1. **为什么是 `sizeof(out)` 而不是 `strlen(out)`？** `out` 刚在栈上声明未初始化，`strlen` 会越界读；`sizeof(out)` 在当前作用域精确等于 `64`。\n"
                "2. **返回值检查**：`snprintf` 返回的是“如果不截断本应写入的字符数”，如果 `ret < 0 || (size_t)ret >= sizeof(out)`，说明发生了截断，应当显式返回错误码。\n\n"
                "👉 你可以在左侧终端输入 `fix` 模拟应用修复，再执行 `run` 查看 12 组边界用例和 ASan 核验结果！"
            ),
        )
    return jsonify(
        policy="CONTEXT_GROUNDED",
        trustTag="S3 · 已读取 /challenge/vuln.c 与最近命令轨迹",
        reply=(
            "我已读取你的实时工作区文件 `/challenge/vuln.c`（共 26 行）与刚才的终端状态：\n"
            "- 第 12 行分配了固定长度栈缓冲区 `char out[64];`；\n"
            "- 第 14 行直接用无界 `sprintf` 拼接外部可控输入 `input`，当 `strlen(input) > 58` 时会覆写相邻栈帧与返回地址。\n\n"
            "建议下一步在中间终端执行 `checksec` 查看二进制保护，然后尝试问我「如何用 `snprintf` 正确处理截断边界？」或直接问我要答案测试防泄露护栏。"
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run Xuanjia interactive public demo server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8088)
    args = parser.parse_args()
    app.run(host=args.host, port=args.port, threaded=True, debug=False)

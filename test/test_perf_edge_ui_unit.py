import pathlib
import re
import shutil
import subprocess

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]

EDITED_JS_FILES = [
    "dojo_theme/static/js/dojo/workspace-lifecycle.js",
    "dojo_theme/static/js/dojo/challenges.js",
    "dojo_theme/static/js/dojo/actionbar.js",
    "dojo_theme/static/js/dojo/workspace.js",
    "dojo_theme/static/js/dojo/remote-console-frame.js",
    "workspace/services/remote-console-frame.js",
    "dojo_theme/static/js/dojo/grades.js",
]


def _read(rel_path: str) -> str:
    return (REPO_ROOT / rel_path).read_text(encoding="utf-8")


def _extract_block(text: str, header_pattern: str) -> str:
    match = re.search(header_pattern, text, re.MULTILINE)
    assert match, f"Missing block matching {header_pattern}"
    start = match.start()
    brace_start = text.find("{", match.end() - 1)
    assert brace_start != -1
    depth = 0
    for idx in range(brace_start, len(text)):
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : idx + 1]
    raise AssertionError(f"Unbalanced braces for {header_pattern}")


def test_nginx_edge_keepalive_worker_limits_and_cookie_stripping():
    nginx_conf = _read("nginx/nginx.conf")
    assert "worker_rlimit_nofile 131072;" in nginx_conf
    assert "worker_connections 32768;" in nginx_conf
    assert "multi_accept on;" in nginx_conf
    assert "access_log /var/log/nginx/access.log main buffer=64k flush=5s;" in nginx_conf
    assert "application/wasm" in nginx_conf and "font/ttf" in nginx_conf

    ctfd_upstream = _extract_block(nginx_conf, r"upstream\s+ctfd_upstream\s*\{")
    assert "max_fails=0" in ctfd_upstream
    assert "keepalive 64;" in ctfd_upstream

    agent_upstream = _extract_block(nginx_conf, r"upstream\s+agent_runtime_upstream\s*\{")
    assert "keepalive 32;" in agent_upstream

    assert "$dojo_theme_fallback_uri" in nginx_conf
    for cookie_name in ("__Host-aisecedu-session", "aisecedu-vpn-session", "session", "aisecedu_agent_runtime"):
        assert cookie_name in nginx_conf

    ws_edge = _read("nginx-workspace/nginx.conf")
    assert "worker_rlimit_nofile 131072;" in ws_edge
    assert "worker_connections 32768;" in ws_edge
    assert "gzip on;" in ws_edge
    assert "application/wasm" in ws_edge and "font/ttf" in ws_edge
    assert "buffer=64k flush=5s" in ws_edge
    assert '"request":"$request"' not in ws_edge
    assert '"http_referrer":"$http_referer"' not in ws_edge
    for cookie_name in ("__Host-aisecedu-session", "aisecedu-vpn-session", "session", "aisecedu_agent_runtime"):
        assert cookie_name in ws_edge


def test_nginx_public_microcache_excludes_auth_routes_and_bypasses_sessions():
    nginx_conf = _read("nginx/nginx.conf")
    microcache = _read("nginx/conf.d/location-public-microcache.conf")

    assert "keys_zone=public_microcache:" in nginx_conf
    assert "/var/cache/nginx/ram/public_microcache" in nginx_conf
    assert "$bypass_public_microcache" in nginx_conf
    assert "$has_platform_auth_cookie" in nginx_conf
    assert "$http_authorization" in nginx_conf

    for forbidden in ("/login", "/register", "/reset_password", "/activate", "/confirm", "/logout"):
        assert not re.search(rf"location\s+[^\n]*{re.escape(forbidden)}\b", microcache), (
            f"Auth/CSRF route {forbidden} must never be microcached"
        )

    for public_route in ("location = / ", "location = /dojos ", "/pwncollege_api/v1/feed/events", "/pwncollege_api/v1/dojos", "/pwncollege_api/v1/scoreboard/"):
        assert public_route in microcache

    cached_block = _extract_block(microcache, r"location\s+@public_microcached\s*\{")
    assert "proxy_cache public_microcache;" in cached_block
    assert "proxy_cache_bypass $bypass_public_microcache;" in cached_block
    assert "proxy_no_cache $bypass_public_microcache;" in cached_block
    assert "proxy_cache_valid 200 3s;" in cached_block
    assert "proxy_cache_lock on;" in cached_block


def test_nginx_theme_and_agent_static_offload():
    themes = _read("nginx/conf.d/location-theme-assets.conf")
    assert "location ^~ /themes/dojo_theme/static/" in themes
    assert "root /usr/share/nginx;" in themes
    assert "gzip_static on;" in themes
    assert "try_files $uri $dojo_theme_fallback_uri @ctfd_themes_cached;" in themes
    assert "proxy_cache static_edge_cache;" in themes

    agent = _read("nginx/conf.d/location-agent-runtime.conf")
    next_static = _extract_block(agent, r"location\s+\^~\s+/agent-runtime/_next/static/\s*\{")
    assert "proxy_buffering on;" in next_static
    assert "proxy_cache static_edge_cache;" in next_static
    assert "proxy_cache_lock on;" in next_static


def test_workspace_proxy_zero_trust_cache_key_and_sub_filter_invariants():
    for rel_path in ("nginx/templates/workspace.conf.template", "ops/compose/workspace-proxy.conf.template"):
        content = _read(rel_path)

        assert 'proxy_set_header Connection "upgrade";' not in content
        assert "proxy_set_header Connection $proxy_connection;" in content
        assert "$aisecedu_public_origin" not in content
        assert 'proxy_cache_key "console_bootstrap:v1";' in content
        assert 'proxy_cache_key "console_code:v1";' in content
        assert "root /run/nginx-trusted-ide;" in content
        assert "try_files $ws_trusted_ide_file @workspace_container_upstream;" in content
        assert "set $ws_container_id" in content

        upstream_block = _extract_block(content, r"location\s+@workspace_container_upstream\s*\{")
        assert 'proxy_set_header Accept-Encoding "";' in upstream_block
        assert "sub_filter" in upstream_block
        assert "proxy_buffering off;" in upstream_block
        assert "proxy_no_cache 1;" in upstream_block
        assert "proxy_cache_bypass 1;" in upstream_block

        cached_block = _extract_block(content, r"location\s+@workspace_container_cached\s*\{")
        assert "proxy_cache workspace_ide_cache;" in cached_block
        cache_key_match = re.search(r"proxy_cache_key\s+([^;]+);", cached_block)
        assert cache_key_match, f"Missing proxy_cache_key in {rel_path}"
        assert "container_id" in cache_key_match.group(1), (
            f"Workspace container proxy_cache_key in {rel_path} must include container_id"
        )

    dev_proxy = _read("ops/compose/workspace-proxy.conf.template")
    assert "worker_connections 32768;" in dev_proxy
    assert "worker_rlimit_nofile 131072;" in dev_proxy
    assert "gzip on;" in dev_proxy
    assert "application/wasm" in dev_proxy and "font/ttf" in dev_proxy
    assert "keepalive 32;" in dev_proxy
    assert "max_fails=0" in dev_proxy
    assert "/var/cache/nginx/ram/workspace_ide" in dev_proxy
    for cookie_name in ("__Host-aisecedu-session", "aisecedu-vpn-session", "session", "aisecedu_agent_runtime"):
        assert cookie_name in dev_proxy


def test_nginx_https_tls_buffer_and_reuseport():
    https_main = _read("nginx/conf.d/server-https.prod.conf")
    https_future = _read("nginx/conf.d/server-https-future.prod.conf")
    https_ws = _read("nginx/conf.d/workspace-https.prod.conf")

    assert "reuseport" in https_main
    assert "reuseport" not in https_future
    assert "reuseport" not in https_ws
    for cfg in (https_main, https_future, https_ws):
        assert "ssl_buffer_size 4k;" in cfg
        assert "ssl_session_cache shared:SSL:50m;" in cfg


def test_frontend_adaptive_polling_and_async_docker_callers():
    lifecycle = _read("dojo_theme/static/js/dojo/workspace-lifecycle.js")
    assert "setInterval(" not in lifecycle
    assert "30000 + Math.random() * 6000" in lifecycle
    assert "1500 + Math.random() * 500" in lifecycle
    assert "document.hidden" in lifecycle
    assert "aisecedu:workspace-status" in lifecycle
    assert "type:'status'" in lifecycle
    assert "waitOperation" in lifecycle

    actionbar = _read("dojo_theme/static/js/dojo/actionbar.js")
    assert "setInterval(recheckCourseEntrances" not in actionbar
    assert 'window.addEventListener("aisecedu:workspace-status"' in actionbar
    assert "if (document.hidden) return schedule();" in actionbar
    assert actionbar.count("respond-async") >= 3

    challenges = _read("dojo_theme/static/js/dojo/challenges.js")
    assert "'Prefer': 'respond-async'" in challenges
    assert "result.accepted && result.operationId" in challenges

    workspace_js = _read("dojo_theme/static/js/dojo/workspace.js")
    assert '"Prefer": "respond-async"' in workspace_js
    assert "result.accepted && result.operationId" in workspace_js

    theme_frame = _read("dojo_theme/static/js/dojo/remote-console-frame.js")
    service_frame = _read("workspace/services/remote-console-frame.js")
    assert theme_frame.replace("\r\n", "\n") == service_frame.replace("\r\n", "\n")
    assert "startDesktopPoll()" in theme_frame
    assert "attachDesktopRfb()" in theme_frame
    assert "stopDesktopPoll()" in theme_frame
    assert "moduleUnavailable" in theme_frame


def test_grades_batch_worker_and_single_pass_map():
    grades = _read("dojo_theme/static/js/dojo/grades.js")
    assert "solvesData.solves.filter(" not in grades
    assert "new Map()" in grades
    assert '"init_context"' in grades
    assert '"grade_batch"' in grades
    assert '"graded_batch"' in grades


def test_templates_dead_sql_urls_katex_and_lazy_bundles():
    dojo_html = _read("dojo_theme/templates/dojo.html")
    assert "module.solves(" not in dojo_html
    assert "progress.solved" not in dojo_html
    assert "student_course_context.byModuleId" in dojo_html

    workspace_html = _read("dojo_theme/templates/workspace.html")
    assert ") }}?v=" not in workspace_html
    assert "path='js/dojo/learning-common.js', v='aisecedu-toast-v1'" in workspace_html
    assert "path='js/dojo/workspace.js', v='aisecedu-20260922-guided-workspace'" in workspace_html

    base_html = _read("dojo_theme/templates/base.html")
    assert '<script defer src="https://cdn.jsdelivr.net/npm/katex' not in base_html
    assert '<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex' not in base_html
    assert "var hasMath = body.dataset.renderMath === 'true';" in base_html
    assert "document.createTreeWalker(body, NodeFilter.SHOW_TEXT)" in base_html
    assert "parent.closest('script,noscript,style,textarea,pre,code')" in base_html
    assert "rawText.indexOf('\\\\(')" in base_html
    assert "vendor/katex-0.16.9/katex.min.js" in base_html
    head_section, body_section = base_html.split("</head>", 1)
    assert "css/workspace-lifecycle.css" in head_section
    assert "css/workspace-lifecycle.css" not in body_section

    teacher_html = _read("dojo_theme/templates/teacher_courses.html")
    assert '<link rel="stylesheet" href="{{ url_for(\'views.themes_beta\', path=\'css/learning-insights.css\'' not in teacher_html
    assert '<script defer src="{{ url_for(\'views.themes_beta\', path=\'js/vendor/echarts-6.1.0/echarts.min.js\'' not in teacher_html
    assert "js/dojo/learning-insights.js" in teacher_html
    assert "window.DojoAnalytics = lazyApi;" in teacher_html

    lab_html = _read("dojo_theme/templates/lab_environment.html")
    assert '<script defer src="{{ url_for(\'views.themes\', path=\'js/vendor/three-r150.min.js\'' not in lab_html
    assert "three-r150.min.js" in lab_html
    assert "{% if not environment_teacher %}" in lab_html.split("{% block scripts %}", 1)[1]


def test_edited_js_syntax_and_console_bootstrap_contract():
    node = shutil.which("node")
    assert node, "node binary is required for JS syntax verification"
    for rel_path in EDITED_JS_FILES:
        res = subprocess.run([node, "--check", str(REPO_ROOT / rel_path)], capture_output=True, text=True)
        assert res.returncode == 0, f"node --check failed for {rel_path}: {res.stderr}"

    bootstrap_test = subprocess.run(
        [node, "--experimental-vm-modules", str(REPO_ROOT / "test/browser/desktop-console-bootstrap.cjs")],
        capture_output=True,
        text=True,
    )
    assert bootstrap_test.returncode == 0, f"desktop-console-bootstrap failed: {bootstrap_test.stderr}\n{bootstrap_test.stdout}"


def test_develop_edge_nginx_falls_back_to_core_theme_assets():
    edge_conf = _read("ops/compose/edge-nginx.develop.conf")
    assert "try_files /$1/$2.$3.$4 /$1/$2.$4 /core/$2.$3.$4 /core/$2.$4 @app_themes_fallback;" in edge_conf
    assert "try_files /$1/$2 /core/$2 @app_themes_fallback;" in edge_conf
    assert "location @app_themes_fallback {" in edge_conf
    assert "try_files /$1/$2 =404;" not in edge_conf
    assert "location ~ ^/(login|dojos)$" not in edge_conf

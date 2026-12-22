"""Unified HTTP client, dual-driver detection, and Cordis plugin inspection for DeepSeek Harness."""

import os
from urllib.parse import urlsplit

import requests


_USAGE_FIELDS = ("prompt_tokens", "completion_tokens", "total_tokens")


def dsh_connection(*, require_token=True):
    """Validate and return (origin, token, model) for DeepSeek Harness."""
    origin = os.environ.get("HARNESS_INTERNAL_URL", "").strip().rstrip("/")
    url = urlsplit(origin)
    token = os.environ.get("HARNESS_SERVICE_SECRET", "").strip()
    model = os.environ.get("HARNESS_DEEPSEEK_MODEL", "").strip()
    if (
        url.scheme not in {"http", "https"}
        or not url.hostname
        or url.username is not None
        or url.path
        or url.query
        or url.fragment
        or not model
        or (require_token and not token)
    ):
        raise ValueError("教学问答的 DSH 连接尚未配置。")
    return origin, token, model


def active_driver():
    """Describe the active model driver without disclosing credentials."""
    origin = os.environ.get("HARNESS_INTERNAL_URL", "").strip().rstrip("/")
    token = os.environ.get("HARNESS_SERVICE_SECRET", "").strip()
    model = os.environ.get("HARNESS_DEEPSEEK_MODEL", "").strip() or None
    dsh_driver = os.environ.get("DSH_LLM_DRIVER", "").strip() or "deepseek-api-key"
    return {
        "driver": "official-dsh" if (origin and token) else "compat-direct",
        "urlConfigured": bool(origin),
        "model": model,
        "dshDriver": dsh_driver,
    }


def extract_usage_counts(result):
    """Extract normalized integer token counts from a DSH response dict."""
    usage = result.get("usage") if isinstance(result, dict) else None
    return {
        key: usage[key]
        for key in _USAGE_FIELDS
        if isinstance(usage, dict) and type(usage.get(key)) is int and usage[key] >= 0
    }


def is_measured_usage(usage):
    """Return True iff usage contains complete, consistent positive token counts."""
    return bool(
        isinstance(usage, dict)
        and set(usage) == set(_USAGE_FIELDS)
        and usage["prompt_tokens"] > 0
        and usage["completion_tokens"] > 0
        and usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]
    )


def _session_verify():
    return os.getenv("REQUESTS_CA_BUNDLE") or os.getenv("CURL_CA_BUNDLE") or True


def _request_json(
    method,
    base_url,
    secret,
    path,
    *,
    data=None,
    json_body=None,
    timeout=(8, 95),
    session_cls=None,
    parse_error_json=False,
):
    factory = session_cls or requests.Session
    headers = {"Authorization": f"Bearer {secret}"}
    if data is not None or json_body is not None:
        headers["Content-Type"] = "application/json"
    with factory() as session:
        session.trust_env = False
        session.verify = _session_verify()
        caller = session.post if method == "POST" else session.get
        kwargs = {"headers": headers, "timeout": timeout, "allow_redirects": False}
        if method == "POST":
            if data is not None:
                kwargs["data"] = data
            elif json_body is not None:
                kwargs["json"] = json_body
        with caller(f"{base_url.rstrip('/')}{path}", **kwargs) as response:
            status = response.status_code
            resp_headers = getattr(response, "headers", None) or {}
            if not 200 <= status < 300 and not parse_error_json:
                return status, resp_headers, None, False
            try:
                parsed = response.json()
                json_error = False
            except ValueError:
                parsed = None
                json_error = True
            return status, resp_headers, parsed, json_error


def dsh_post_json(
    base_url,
    secret,
    path,
    *,
    data=None,
    json_body=None,
    timeout=(8, 95),
    session_cls=None,
    parse_error_json=False,
):
    """Send an authenticated non-redirecting POST request to DSH and parse JSON."""
    return _request_json(
        "POST",
        base_url,
        secret,
        path,
        data=data,
        json_body=json_body,
        timeout=timeout,
        session_cls=session_cls,
        parse_error_json=parse_error_json,
    )


def dsh_get_json(base_url, secret, path, *, timeout=(5, 10), session_cls=None):
    """Send an authenticated non-redirecting GET request to DSH and parse JSON."""
    return _request_json(
        "GET",
        base_url,
        secret,
        path,
        timeout=timeout,
        session_cls=session_cls,
    )


def list_dsh_plugins(*, timeout=(3, 5), session_cls=None):
    """Query mounted Cordis plugins and profiles from DSH without raising on outages."""
    driver_info = active_driver()
    try:
        origin, token, _ = dsh_connection(require_token=True)
    except ValueError as exc:
        return {"available": False, "activeDriver": driver_info["driver"], "error": str(exc)}
    try:
        status, _, payload, json_error = dsh_get_json(
            origin, token, "/v1/plugins", timeout=timeout, session_cls=session_cls,
        )
    except (requests.RequestException, OSError):
        return {"available": False, "activeDriver": driver_info["driver"], "error": "无法连接 DSH 服务"}
    if status != 200 or json_error or not isinstance(payload, dict):
        return {
            "available": False,
            "activeDriver": driver_info["driver"],
            "error": f"DSH 返回 HTTP {status}",
        }
    return {"available": True, "activeDriver": driver_info["driver"], **payload}

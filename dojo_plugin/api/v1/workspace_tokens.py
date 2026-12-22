import base64
import datetime
import hashlib
import hmac
import json
import os
import secrets
import threading
import time

from flask import request
from flask_restx import Namespace, Resource
from CTFd.models import ma
from CTFd.utils.decorators import authed_only
from CTFd.utils.user import get_current_user

from ...models import WorkspaceTokens
from ...utils import generate_workspace_token

workspace_tokens_namespace = Namespace(
    "workspace_tokens", description="Endpoint to manage workspace tokens"
)

VALID_CLIPBOARD_POLICIES = ("bidirectional", "guest_to_host_only", "flag_only", "locked")
DEFAULT_CAPABILITY_TTL_SECONDS = 60
MAX_CAPABILITY_TTL_SECONDS = 300
DEFAULT_POLICY_CLAIM_TTL_SECONDS = 43200

_CAP_STORE_LOCK = threading.Lock()
_LOCAL_CAP_JTIS = {}


def _capability_secret(secret=None):
    if secret:
        return str(secret)
    try:
        from ...config import WORKSPACE_SECRET

        if WORKSPACE_SECRET:
            return str(WORKSPACE_SECRET)
    except Exception:
        pass
    env_secret = os.getenv("WORKSPACE_SECRET") or os.getenv("SECRET_KEY") or ""
    if not env_secret:
        raise ValueError("WORKSPACE_SECRET_MISSING")
    return env_secret


def _normalize_clipboard_policy(policy, *, exam_mode=False):
    normalized = str(policy or "").strip().lower()
    if normalized in VALID_CLIPBOARD_POLICIES:
        if exam_mode and normalized == "bidirectional":
            return "locked"
        return normalized
    return "locked" if exam_mode else "bidirectional"


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * ((4 - (len(encoded) % 4)) % 4)
    return base64.urlsafe_b64decode((encoded + padding).encode("ascii"))


def _sign_token(prefix: str, payload: dict, *, secret=None) -> str:
    key = _capability_secret(secret).encode("utf-8")
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    body = _b64url_encode(raw)
    signing_input = f"{prefix}.{body}".encode("ascii")
    sig = hmac.new(key, signing_input, hashlib.sha256).digest()
    return f"{prefix}.{body}.{_b64url_encode(sig)}"


def _verify_signed_token(token: str, expected_prefix: str, *, secret=None, now=None) -> dict:
    if not isinstance(token, str) or token.count(".") != 2:
        raise ValueError("INVALID_TOKEN_FORMAT")
    prefix, body, sig_b64 = token.split(".", 2)
    if prefix != expected_prefix:
        raise ValueError("INVALID_TOKEN_PREFIX")
    key = _capability_secret(secret).encode("utf-8")
    signing_input = f"{prefix}.{body}".encode("ascii")
    expected_sig = _b64url_encode(hmac.new(key, signing_input, hashlib.sha256).digest())
    if not hmac.compare_digest(sig_b64, expected_sig):
        raise ValueError("INVALID_TOKEN_SIGNATURE")
    try:
        claims = json.loads(_b64url_decode(body).decode("utf-8"))
    except Exception as exc:
        raise ValueError("INVALID_TOKEN_PAYLOAD") from exc
    if not isinstance(claims, dict):
        raise ValueError("INVALID_TOKEN_PAYLOAD")
    current_ts = time.time() if now is None else float(now)
    exp = float(claims.get("exp") or 0)
    if exp <= current_ts:
        raise ValueError("TOKEN_EXPIRED")
    return claims


def _store_jti(jti: str, ttl_seconds: int, redis_client=None):
    redis_key = f"workspace:cap:jti:{jti}"
    client = redis_client
    if client is None:
        try:
            from ...workspace_prewarm import get_workspace_redis

            client = get_workspace_redis(decode_responses=True)
        except Exception:
            client = None
    if client is not None:
        try:
            client.setex(redis_key, int(ttl_seconds), "1")
            return
        except Exception:
            pass
    now = time.time()
    with _CAP_STORE_LOCK:
        expired = [k for k, exp in _LOCAL_CAP_JTIS.items() if exp <= now]
        for k in expired:
            _LOCAL_CAP_JTIS.pop(k, None)
        _LOCAL_CAP_JTIS[jti] = now + int(ttl_seconds)


def _consume_jti(jti: str, redis_client=None) -> bool:
    redis_key = f"workspace:cap:jti:{jti}"
    client = redis_client
    if client is None:
        try:
            from ...workspace_prewarm import get_workspace_redis

            client = get_workspace_redis(decode_responses=True)
        except Exception:
            client = None
    if client is not None:
        try:
            deleted = client.delete(redis_key)
            return bool(deleted)
        except Exception:
            pass
    now = time.time()
    with _CAP_STORE_LOCK:
        exp = _LOCAL_CAP_JTIS.pop(jti, None)
        return exp is not None and exp > now


def reset_local_capability_tokens():
    with _CAP_STORE_LOCK:
        _LOCAL_CAP_JTIS.clear()


def issue_desktop_capability_token(
    *,
    user_id: int,
    container_id: str,
    service: str = "desktop",
    view_only: bool = False,
    clipboard_policy: str = "bidirectional",
    exam_mode: bool = False,
    ttl_seconds: int = DEFAULT_CAPABILITY_TTL_SECONDS,
    secret=None,
    redis_client=None,
    now=None,
) -> dict:
    ttl = max(10, min(MAX_CAPABILITY_TTL_SECONDS, int(ttl_seconds)))
    current_ts = int(time.time() if now is None else float(now))
    jti = secrets.token_hex(32)
    policy = _normalize_clipboard_policy(clipboard_policy, exam_mode=bool(exam_mode))
    claims = {
        "v": 1,
        "jti": jti,
        "uid": int(user_id),
        "cid": str(container_id)[:12],
        "svc": str(service or "desktop"),
        "vo": bool(view_only),
        "cp": policy,
        "exam": bool(exam_mode),
        "iat": current_ts,
        "exp": current_ts + ttl,
    }
    token = _sign_token("cap1", claims, secret=secret)
    _store_jti(jti, ttl, redis_client=redis_client)
    expires_dt = datetime.datetime.fromtimestamp(current_ts + ttl, tz=datetime.timezone.utc)
    return {
        "token": token,
        "jti": jti,
        "expiresAt": expires_dt.isoformat().replace("+00:00", "Z"),
        "ttlSeconds": ttl,
        "clipboardPolicy": policy,
        "examMode": bool(exam_mode),
    }


def verify_desktop_capability_token(
    token: str,
    *,
    consume: bool = True,
    expected_container_id: str | None = None,
    expected_user_id: int | None = None,
    secret=None,
    redis_client=None,
    now=None,
) -> dict:
    claims = _verify_signed_token(token, "cap1", secret=secret, now=now)
    jti = str(claims.get("jti") or "")
    if len(jti) != 64:
        raise ValueError("INVALID_TOKEN_JTI")
    if expected_container_id is not None and not hmac.compare_digest(
        str(claims.get("cid") or ""), str(expected_container_id)[:12]
    ):
        raise ValueError("CONTAINER_MISMATCH")
    if expected_user_id is not None and int(claims.get("uid") or -1) != int(expected_user_id):
        raise ValueError("USER_MISMATCH")
    policy = str(claims.get("cp") or "").strip().lower()
    if policy not in VALID_CLIPBOARD_POLICIES:
        raise ValueError("INVALID_CLIPBOARD_POLICY")
    if claims.get("exam") and policy == "bidirectional":
        raise ValueError("EXAM_POLICY_VIOLATION")
    if consume and not _consume_jti(jti, redis_client=redis_client):
        raise ValueError("CAPABILITY_TOKEN_REPLAYED")
    return {
        "jti": jti,
        "userId": int(claims["uid"]),
        "containerId": str(claims["cid"]),
        "service": str(claims.get("svc") or "desktop"),
        "viewOnly": bool(claims.get("vo")),
        "clipboardPolicy": policy,
        "examMode": bool(claims.get("exam")),
        "exp": int(claims["exp"]),
    }


def sign_workspace_policy_claim(
    *,
    container_id: str,
    clipboard_policy: str = "bidirectional",
    exam_mode: bool = False,
    ttl_seconds: int = DEFAULT_POLICY_CLAIM_TTL_SECONDS,
    secret=None,
    now=None,
) -> str:
    current_ts = int(time.time() if now is None else float(now))
    ttl = max(60, min(86400, int(ttl_seconds)))
    policy = _normalize_clipboard_policy(clipboard_policy, exam_mode=bool(exam_mode))
    claims = {
        "v": 1,
        "cid": str(container_id)[:12],
        "cp": policy,
        "exam": bool(exam_mode),
        "iat": current_ts,
        "exp": current_ts + ttl,
    }
    return _sign_token("pol1", claims, secret=secret)


def verify_workspace_policy_claim(
    claim_token: str,
    *,
    expected_container_id: str | None = None,
    secret=None,
    now=None,
) -> dict:
    claims = _verify_signed_token(claim_token, "pol1", secret=secret, now=now)
    if expected_container_id is not None and not hmac.compare_digest(
        str(claims.get("cid") or ""), str(expected_container_id)[:12]
    ):
        raise ValueError("CONTAINER_MISMATCH")
    policy = str(claims.get("cp") or "").strip().lower()
    if policy not in VALID_CLIPBOARD_POLICIES:
        raise ValueError("INVALID_CLIPBOARD_POLICY")
    return {
        "containerId": str(claims["cid"]),
        "clipboardPolicy": policy,
        "examMode": bool(claims.get("exam")),
        "exp": int(claims["exp"]),
    }


class WorkspaceTokenSchema(ma.ModelSchema):
    class Meta:
        model = WorkspaceTokens
        include_fk = True


@workspace_tokens_namespace.route("")
class TokenList(Resource):
    @authed_only
    @workspace_tokens_namespace.doc(description="Endpoint to list workspace tokens")
    def get(self):
        user = get_current_user()
        tokens = WorkspaceTokens.query.filter_by(user_id=user.id)
        schema = WorkspaceTokenSchema(only=["id", "expiration"], many=True)
        response = schema.dump(tokens)
        if response.errors:
            return {"success": False, "errors": response.errors}, 400
        return {"success": True, "data": response.data}

    @authed_only
    @workspace_tokens_namespace.doc(description="Endpoint to create a token object")
    def post(self):
        req = request.get_json(silent=True) or {}
        expiration = req.get("expiration")
        if expiration:
            try:
                expiration = datetime.datetime.strptime(str(expiration).strip(), "%Y-%m-%d")
            except ValueError:
                return {"success": False, "error": "Invalid expiration date format (expected YYYY-MM-DD)"}, 400
        else:
            expiration = None

        user = get_current_user()
        token = generate_workspace_token(user, expiration=expiration)
        schema = WorkspaceTokenSchema(only=["id", "expiration", "value"])
        response = schema.dump(token)

        if response.errors:
            return {"success": False, "errors": response.errors}, 400
        return {"success": True, "data": response.data}


@workspace_tokens_namespace.route("/desktop-capability")
class DesktopCapabilityToken(Resource):
    @authed_only
    @workspace_tokens_namespace.doc(description="Issue a one-time 256-bit desktop capability token")
    def post(self):
        from ...utils import get_current_container
        from ...workspace_lifecycle import resolve_clipboard_policy

        user = get_current_user()
        container = get_current_container(user)
        if container is None:
            return {"success": False, "error": "当前没有运行中的实验环境。"}, 409
        body = request.get_json(silent=True) or {}
        service = str(body.get("service") or "desktop").strip() or "desktop"
        policy = resolve_clipboard_policy(container, user=user)
        exam_mode = policy in {"locked", "flag_only"} or str(
            (container.labels or {}).get("dojo.exam_mode") or ""
        ).strip().lower() in {"1", "true", "yes", "on"}
        issued = issue_desktop_capability_token(
            user_id=user.id,
            container_id=container.id[:12],
            service=service,
            view_only=bool(body.get("viewOnly")),
            clipboard_policy=policy,
            exam_mode=exam_mode,
        )
        policy_claim = sign_workspace_policy_claim(
            container_id=container.id[:12],
            clipboard_policy=policy,
            exam_mode=exam_mode,
        )
        return {"success": True, "data": {**issued, "policyClaim": policy_claim}}, 201

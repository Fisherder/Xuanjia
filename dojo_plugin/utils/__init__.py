import collections
import datetime
import hashlib
import hmac
import io
import json
import logging
import os
import pytz
import re
import tarfile
import tempfile
import threading

import bleach
import docker
import docker.errors
from flask import current_app, Response, Markup, abort, g, has_request_context
from itsdangerous.url_safe import URLSafeSerializer
from CTFd.exceptions import UserNotFoundException, UserTokenExpiredException
from CTFd.models import db, Solves, Challenges, Users
from CTFd.utils.encoding import hexencode
from CTFd.utils.user import get_current_user
from CTFd.utils.modes import get_model
from CTFd.utils.config.pages import build_markdown
from CTFd.utils.security.sanitize import sanitize_html
from sqlalchemy import String, Integer
from sqlalchemy.sql import or_
from bleach.css_sanitizer import CSSSanitizer

from ..config import (
    DISPLAY_CONTAINER_NEGATIVE_TTL,
    DISPLAY_CONTAINER_POSITIVE_TTL,
    MAC_HOSTNAME,
    MAC_USERNAME,
    MARKDOWN_CACHE_TTL,
    WORKSPACE_NODES,
)
from ..models import Dojos, DojoMembers, DojoAdmins, DojoChallenges, WorkspaceTokens
from . import mac_docker
from .redis_pool import get_redis

_DOCKER_CLIENTS_LOCK = threading.Lock()
_DOCKER_CLIENTS = {}
_MARKDOWN_CACHE_LOCK = threading.Lock()
_MARKDOWN_L1_CACHE = collections.OrderedDict()
_MARKDOWN_L1_MAXSIZE = 4096

_DISPLAY_CONTAINER_CAS_LUA = """
local current_ver = redis.call('GET', KEYS[1]) or '0'
if current_ver == ARGV[1] then
    redis.call('SET', KEYS[2], ARGV[2], 'EX', tonumber(ARGV[3]))
    return 1
end
return 0
"""


class DisplayContainerProxy:
    def __init__(self, container_id, status, labels):
        self.id = container_id
        self.status = status
        self.labels = dict(labels or {})
        self.attrs = {"Id": container_id, "State": {"Status": status}}


def workspace_version_key(user_id):
    return f"workspace:ver:{user_id}"


def display_container_cache_key(user_id):
    return f"workspace:container:v1:{user_id}"


def bump_workspace_container_version(user_id):
    if user_id is None:
        return
    try:
        client = get_redis(decode_responses=True)
        pipe = client.pipeline()
        pipe.incr(workspace_version_key(user_id))
        pipe.delete(display_container_cache_key(user_id))
        pipe.execute()
    except Exception:
        pass


def reset_docker_clients():
    with _DOCKER_CLIENTS_LOCK:
        clients = list(_DOCKER_CLIENTS.values())
        _DOCKER_CLIENTS.clear()
    for client in clients:
        try:
            client.close()
        except Exception:
            pass


def _pooled_docker_client(base_url=None):
    pid = os.getpid()
    cache_key = (pid, base_url or "__env__")
    cached = _DOCKER_CLIENTS.get(cache_key)
    if cached is not None:
        return cached
    with _DOCKER_CLIENTS_LOCK:
        for existing_key in list(_DOCKER_CLIENTS):
            if existing_key[0] != pid:
                _DOCKER_CLIENTS.pop(existing_key, None)
        cached = _DOCKER_CLIENTS.get(cache_key)
        if cached is not None:
            return cached
        if base_url:
            try:
                client = docker.DockerClient(base_url=base_url, tls=False, timeout=10, max_pool_size=32)
            except TypeError:
                client = docker.DockerClient(base_url=base_url, tls=False, timeout=10)
        else:
            try:
                client = docker.from_env(timeout=10, max_pool_size=32)
            except TypeError:
                client = docker.from_env(timeout=10)
        _DOCKER_CLIENTS[cache_key] = client
        return client

ID_REGEX = "^[A-Za-z0-9_.-]+$"
def id_regex(s):
    return re.match(ID_REGEX, s) and ".." not in s


def container_name(user):
    return f"user_{user.id}"


def container_password(container, *args):
    key = container.labels["dojo.auth_token"].encode()
    message = "-".join(args).encode()
    return hmac.HMAC(key, message, "sha256").hexdigest()


def get_current_container(user=None):
    user = user or get_current_user()
    if not user:
        return None

    cache = None
    if has_request_context():
        cache = getattr(g, "_dojo_current_containers", None)
        if cache is None:
            cache = {}
            g._dojo_current_containers = cache
        if user.id in cache:
            return cache[user.id]

    docker_client = user_docker_client(user)

    try:
        container = docker_client.containers.get(container_name(user))
    except docker.errors.NotFound:
        container = None
    if cache is not None:
        cache[user.id] = container
    return container


def current_container_for_display_cached(user=None):
    """Passive SSR-only container lookup backed by CAS-versioned short-TTL Redis cache.

    Never call this from authoritative lifecycle/grading routes (/workspace*, docker.py, solve).
    """
    user = user or get_current_user()
    if not user:
        return None

    if has_request_context():
        req_cache = getattr(g, "_dojo_current_containers", None)
        if req_cache is not None and user.id in req_cache:
            return req_cache[user.id]

    ver_key = workspace_version_key(user.id)
    cache_key = display_container_cache_key(user.id)
    redis_client = None
    version_before = "0"

    try:
        redis_client = get_redis(decode_responses=True)
        raw = redis_client.get(cache_key)
        if raw:
            payload = json.loads(raw)
            if not payload.get("exists"):
                return None
            return DisplayContainerProxy(
                payload.get("id"),
                payload.get("status"),
                payload.get("labels") or {},
            )
        version_before = str(redis_client.get(ver_key) or "0")
    except Exception:
        redis_client = None

    docker_client = user_docker_client(user)
    try:
        container = docker_client.containers.get(container_name(user))
    except docker.errors.NotFound:
        container = None

    if redis_client is not None:
        if container is None:
            payload = {"exists": False}
            ttl = DISPLAY_CONTAINER_NEGATIVE_TTL
        else:
            payload = {
                "exists": True,
                "id": getattr(container, "id", None),
                "status": getattr(container, "status", None),
                "labels": dict(getattr(container, "labels", None) or {}),
            }
            ttl = DISPLAY_CONTAINER_POSITIVE_TTL
        try:
            redis_client.eval(
                _DISPLAY_CONTAINER_CAS_LUA,
                2,
                ver_key,
                cache_key,
                version_before,
                json.dumps(payload),
                str(ttl),
            )
        except Exception:
            pass

    return container


def get_all_containers(dojo=None):
    filters = dict(status="running", label="dojo.dojo_id")
    if dojo:
        filters["label"] = f"dojo.dojo_id={dojo.reference_id}"

    return [
        container
        for docker_client in all_docker_clients()
        for container in docker_client.containers.list(filters=filters, ignore_removed=True)
    ]


def serialize_user_flag(account_id, challenge_id, *, secret=None):
    if secret is None:
        secret = current_app.config["SECRET_KEY"]
    serializer = URLSafeSerializer(secret)
    data = [account_id, challenge_id]
    user_flag = serializer.dumps(data)[::-1]
    return user_flag


def user_node(user):
    return list(WORKSPACE_NODES)[user.id % len(WORKSPACE_NODES)] if WORKSPACE_NODES else None


def user_docker_client(user, image_name=None):
    if image_name and image_name.startswith("mac:"):
        return mac_docker.MacDockerClient(hostname=MAC_HOSTNAME,
                                          username=MAC_USERNAME,
                                          key_path="/var/mac/key")

    node_id = user_node(user)
    base_url = f"tcp://192.168.42.{node_id + 1}:2375" if node_id is not None else None
    return _pooled_docker_client(base_url)


def all_docker_clients():
    if WORKSPACE_NODES:
        return [_pooled_docker_client(f"tcp://192.168.42.{node_id + 1}:2375") for node_id in WORKSPACE_NODES]
    return [_pooled_docker_client(None)]


def user_ipv4(user):
    # Full Subnet: 10.0.0.0/8
    #           NODE            SERVICE_ID
    # 00001010  0000  00000000000000000000
    # SERVICE_IDs 0-255 are reserved for core services

    node_id = user_node(user) or 0
    service_id = user.id + 256
    assert node_id < 2**4
    assert service_id < 2**20
    return ".".join([
        "10",
        f"{(node_id << 4) | ((service_id >> 16) & 0xff)}",
        f"{(service_id >> 8) & 0xff}",
        f"{(service_id >> 0) & 0xff}",
    ])


def _filter_code_class(tag, name, value):
    if name == "class":
        classes = value.split()
        allowed = [c for c in classes if c.startswith("language-")]
        return " ".join(allowed) if allowed else None
    return None


_MARKDOWN_TAGS = [
    "h1", "h2", "h3", "h4", "h5", "h6",
    "p", "br", "hr", "blockquote",
    "b", "strong", "i", "em", "tt", "del", "code", "pre", "sub", "sup",
    "a", "img",
    "span", "div",
    "ul", "ol", "li", "dt", "dd",
    "table", "thead", "tbody", "tfoot", "tr", "th", "td", "caption", "colgroup", "col",
    "details", "summary",
]
_MARKDOWN_ATTRS = {
    "*": ["id"],
    "img": ["src", "alt", "title"],
    "a": ["href", "alt", "title"],
    "p": ["data-hide"],
    "code": _filter_code_class,
}


def _markdown_l1_get(key):
    with _MARKDOWN_CACHE_LOCK:
        value = _MARKDOWN_L1_CACHE.get(key)
        if value is not None:
            _MARKDOWN_L1_CACHE.move_to_end(key)
        return value


def _markdown_l1_set(key, value):
    with _MARKDOWN_CACHE_LOCK:
        _MARKDOWN_L1_CACHE[key] = value
        _MARKDOWN_L1_CACHE.move_to_end(key)
        while len(_MARKDOWN_L1_CACHE) > _MARKDOWN_L1_MAXSIZE:
            _MARKDOWN_L1_CACHE.popitem(last=False)


def clear_markdown_cache():
    with _MARKDOWN_CACHE_LOCK:
        _MARKDOWN_L1_CACHE.clear()


def render_markdown(s):
    text_value = s or ""
    is_trusted = bool(
        has_request_context()
        and "dojo" in g
        and (g.dojo.official or g.dojo.privileged)
    )
    digest = hashlib.sha256(text_value.encode("utf-8")).hexdigest()
    l1_key = (is_trusted, digest)
    cached = _markdown_l1_get(l1_key)
    if cached is not None:
        return cached

    redis_key = f"md:v1:{int(is_trusted)}:{digest}"
    redis_client = None
    try:
        redis_client = get_redis(decode_responses=True)
        redis_html = redis_client.get(redis_key)
        if redis_html is not None:
            result = Markup(redis_html)
            _markdown_l1_set(l1_key, result)
            return result
    except Exception:
        redis_client = None

    raw_html = build_markdown(text_value)
    rendered_html = (
        raw_html
        if is_trusted
        else bleach.clean(raw_html, tags=_MARKDOWN_TAGS, attributes=_MARKDOWN_ATTRS)
    )
    if redis_client is not None:
        try:
            redis_client.set(redis_key, rendered_html, ex=MARKDOWN_CACHE_TTL)
        except Exception:
            pass
    result = Markup(rendered_html)
    _markdown_l1_set(l1_key, result)
    return result

def sanitize_survey(data):
    allowed_tags = [
        "h1", "h2", "h3", "h4", "h5", "h6",
        "b", "i", "strong", "em", "tt",
        "p", "br",
        "span", "div", "blockquote", "code", "pre", "hr",
        "ul", "ol", "li", "dd", "dt",
        "sub", "sup",
        "style", "input", "label", "button"
    ]

    allowed_attrs = {
        "*": ["class", "style", "data-form-submit"],
        "input": ["type", "name", "checked", "value", "placeholder", "readonly"],
        "label": ["for"],
        "button": ["type"],
    }

    allowed_css = bleach.css_sanitizer.ALLOWED_CSS_PROPERTIES.union([
        "transition", "transform"
    ])

    return bleach.clean(data, tags=allowed_tags, attributes=allowed_attrs, css_sanitizer=CSSSanitizer(allowed_css_properties=allowed_css))

def unserialize_user_flag(user_flag, *, secret=None):
    if secret is None:
        secret = current_app.config["SECRET_KEY"]
    user_flag = re.sub(".+?{(.+)}", r"\1", user_flag)[::-1]
    serializer = URLSafeSerializer(secret)
    account_id, challenge_id = serializer.loads(user_flag)
    return account_id, challenge_id


def resolved_tar(dir, *, root_dir, filter=None):
    tar_buffer = io.BytesIO()
    tar = tarfile.open(fileobj=tar_buffer, mode='w')
    resolved_root_dir = root_dir.resolve()
    for path in dir.rglob("*"):
        if filter is not None and not filter(path):
            continue
        relative_path = path.relative_to(dir)
        if path.is_symlink():
            resolved_path = path.resolve()
            assert resolved_path.is_relative_to(resolved_root_dir), f"The symlink {path} points outside of the root directory"
            tar.add(resolved_path, arcname=relative_path)
        else:
            tar.add(path, arcname=relative_path, recursive=False)
    tar_buffer.seek(0)
    return tar_buffer


# https://github.com/CTFd/CTFd/blob/3.6.0/CTFd/utils/security/auth.py#L51-L59
def lookup_workspace_token(token):
    token = WorkspaceTokens.query.filter_by(value=token).first()
    if token:
        if datetime.datetime.utcnow() >= token.expiration:
            raise UserTokenExpiredException
        return token.user
    else:
        raise UserNotFoundException
    return None


# https://github.com/CTFd/CTFd/blob/3.6.0/CTFd/utils/security/auth.py#L37-L48
def generate_workspace_token(user, expiration=None):
    temp_token = True
    while temp_token is not None:
        value = "workspace_" + hexencode(os.urandom(32))
        temp_token = WorkspaceTokens.query.filter_by(value=value).first()

    token = WorkspaceTokens(
        user_id=user.id, expiration=expiration, value=value
    )
    db.session.add(token)
    db.session.commit()
    return token


def is_challenge_locked(dojo_challenge: DojoChallenges, user: Users) -> bool:
    module_challenges = [
        challenge
        for challenge in dojo_challenge.module.challenges
        if challenge.supported()
    ]
    position = next(
        (
            index
            for index, challenge in enumerate(module_challenges)
            if challenge.challenge_index == dojo_challenge.challenge_index
        ),
        0,
    )
    if all(
        (
            dojo_challenge.progression_locked,
            position > 0,
            not dojo_challenge.dojo.is_admin(),
        )
    ):
        previous_dojo_challenge = module_challenges[position - 1]
        return not (
            Solves.query.filter_by(
                user=user, challenge=dojo_challenge.challenge
            ).first()
            or Solves.query.filter_by(
                user=user, challenge=previous_dojo_challenge.challenge
            ).first()
        )
    return False


# based on https://stackoverflow.com/questions/36408496/python-logging-handler-to-append-to-list
class ListHandler(logging.Handler): # Inherit from logging.Handler
    def __init__(self, log_list):
        logging.Handler.__init__(self)
        self.log_list = log_list

    def emit(self, record):
        self.log_list.append(record.levelname + ": " + record.getMessage())

class HTMLHandler(logging.Handler): # Inherit from logging.Handler
    def __init__(self, start_tag="<code>", end_tag="</code>", join_tag="<br>"):
        logging.Handler.__init__(self)
        self.html = ""
        self.start_tag = start_tag
        self.end_tag = end_tag
        self.join_tag = join_tag

    def reset(self):
        self.html = ""

    def emit(self, record):
        if self.html:
            self.html += self.join_tag
        self.html += f"{self.start_tag}<b>{record.levelname}</b>: {sanitize_html(record.getMessage())}{self.end_tag}"

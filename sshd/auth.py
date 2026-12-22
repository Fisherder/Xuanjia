#!/usr/bin/env python3

import hashlib
import os
import pathlib
import sys
from urllib.parse import urlparse

import psycopg2

try:
    import redis
except ImportError:
    redis = None

ALLOWED_KEY_PREFIXES = ("ssh-", "ecdsa-", "sk-")
SSH_AUTH_CACHE_TTL = max(5, int(os.environ.get("SSH_AUTH_CACHE_TTL", "60")))
SSH_AUTH_NEGATIVE_CACHE_TTL = max(5, int(os.environ.get("SSH_AUTH_NEGATIVE_CACHE_TTL", "15")))
CACHE_NONE_SENTINEL = "NONE"


def error(msg):
    print(msg, file=sys.stderr)
    sys.exit(1)


def load_environment(env_path="/etc/environment"):
    try:
        content = pathlib.Path(env_path).read_text()
    except OSError:
        return
    for line in content.splitlines():
        if "=" not in line or line.lstrip().startswith("#"):
            continue
        key, value = line.split("=", maxsplit=1)
        key = key.strip()
        if key and key not in os.environ:
            os.environ[key] = value.strip()


def format_authorized_key(enter_path, user_id, key_type, key_blob):
    return (
        f'no-agent-forwarding,no-port-forwarding,no-X11-forwarding,no-user-rc,'
        f'command="{enter_path} user_{int(user_id)}" {key_type} {key_blob}'
    )


def canonicalize_key(key_type, key_blob):
    key_type = str(key_type or "").strip()
    key_blob = str(key_blob or "").strip()
    if not key_type.startswith(ALLOWED_KEY_PREFIXES):
        return None
    if not key_blob or any(ch.isspace() for ch in key_blob):
        return None
    return f"{key_type} {key_blob}"


def key_cache_key(canonical_key):
    digest = hashlib.sha256(canonical_key.encode()).hexdigest()
    return f"ssh:key:{digest}"


def create_redis_client():
    if redis is None:
        return None
    redis_url = os.environ.get("REDIS_URL")
    if not redis_url:
        return None
    try:
        return redis.from_url(redis_url, decode_responses=True, socket_connect_timeout=1, socket_timeout=1)
    except Exception:
        return None


def create_db_connection():
    load_environment()
    if not (db_url := os.environ.get("DATABASE_URL")):
        error("DATABASE_URL environment variable is not set")
    parsed = urlparse(db_url)
    return psycopg2.connect(
        host=parsed.hostname,
        port=parsed.port or 5432,
        database=parsed.path.lstrip("/"),
        user=parsed.username,
        password=parsed.password,
    )


def lookup_user_id_by_key(connection, canonical_key):
    with connection.cursor() as cursor:
        try:
            cursor.execute(
                "SELECT ssh_keys.user_id FROM ssh_keys "
                "JOIN users ON users.id = ssh_keys.user_id "
                "WHERE digest(ssh_keys.value, 'sha256') = digest(%s, 'sha256') "
                "AND ssh_keys.value = %s "
                "AND users.banned IS NOT TRUE "
                "LIMIT 1",
                (canonical_key, canonical_key),
            )
        except psycopg2.Error:
            connection.rollback()
            cursor.execute(
                "SELECT ssh_keys.user_id FROM ssh_keys "
                "JOIN users ON users.id = ssh_keys.user_id "
                "WHERE ssh_keys.value = %s "
                "AND users.banned IS NOT TRUE "
                "LIMIT 1",
                (canonical_key,),
            )
        row = cursor.fetchone()
        return int(row[0]) if row else None


def resolve_single_key(key_type, key_blob, enter_path, *, redis_client=None, db_factory=create_db_connection):
    canonical_key = canonicalize_key(key_type, key_blob)
    if not canonical_key:
        return None

    cache_key = key_cache_key(canonical_key)
    cache = redis_client if redis_client is not None else create_redis_client()
    if cache is not None:
        try:
            cached = cache.get(cache_key)
        except Exception:
            cached = None
        if cached == CACHE_NONE_SENTINEL:
            return None
        if cached is not None and str(cached).isdigit():
            return format_authorized_key(enter_path, int(cached), key_type, key_blob)

    connection = db_factory()
    try:
        user_id = lookup_user_id_by_key(connection, canonical_key)
    finally:
        connection.close()

    if cache is not None:
        try:
            if user_id is not None:
                cache.setex(cache_key, SSH_AUTH_CACHE_TTL, str(user_id))
            else:
                cache.setex(cache_key, SSH_AUTH_NEGATIVE_CACHE_TTL, CACHE_NONE_SENTINEL)
        except Exception:
            pass

    if user_id is None:
        return None
    return format_authorized_key(enter_path, user_id, key_type, key_blob)


def main(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    load_environment()
    enter_path = pathlib.Path(__file__).parent.resolve() / "enter.py"

    if len(args) >= 2:
        line = resolve_single_key(args[0], args[1], enter_path)
        if line:
            print(line)
        return 0

    connection = create_db_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT ssh_keys.user_id, ssh_keys.value FROM ssh_keys "
                "JOIN users ON users.id = ssh_keys.user_id "
                "WHERE users.banned IS NOT TRUE"
            )
            for user_id, key in cursor.fetchall():
                fields = str(key or "").split()
                if len(fields) != 2 or not fields[0].startswith(ALLOWED_KEY_PREFIXES):
                    continue
                print(format_authorized_key(enter_path, user_id, fields[0], fields[1]))
    finally:
        connection.close()
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)

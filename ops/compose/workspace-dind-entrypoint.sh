#!/usr/bin/env bash
set -euo pipefail

# Isolated DinD + homefs + dojofs + workspace-nginx bootstrap for aisecedu-develop (28080).

# 0. Prepare cgroup v2 nesting so inner runc containers can apply cpu/memory/pids limits.
if [ -f /sys/fs/cgroup/cgroup.controllers ]; then
    mkdir -p /sys/fs/cgroup/init
    xargs -rn1 < /sys/fs/cgroup/cgroup.procs > /sys/fs/cgroup/init/cgroup.procs 2>/dev/null || true
    sed -e 's/ / +/g' -e 's/^/+/' < /sys/fs/cgroup/cgroup.controllers > /sys/fs/cgroup/cgroup.subtree_control 2>/dev/null || true
fi

mkdir -p /run/workspace-docker /run/homefs /run/dojo /var/run/docker/plugins /data/dev-homefs

# 1. Mount isolated sparse Btrfs image at /run/homefs with shared propagation.
if [ "$(findmnt -nro FSTYPE -- /run/homefs 2>/dev/null || true)" != "btrfs" ]; then
    if [ ! -f /data/dev-homefs/btrfs.img ]; then
        truncate -s 8G /data/dev-homefs/btrfs.img
        mkfs.btrfs -q /data/dev-homefs/btrfs.img
    fi
    LOOP_DEV=$(losetup -f)
    if [ ! -e "$LOOP_DEV" ]; then
        LOOP_NUM=$(echo "$LOOP_DEV" | tr -cd '0-9')
        mknod "$LOOP_DEV" b 7 "$LOOP_NUM"
        chmod 0660 "$LOOP_DEV"
    fi
    losetup "$LOOP_DEV" /data/dev-homefs/btrfs.img
    mount -o nosuid "$LOOP_DEV" /run/homefs
fi
mount -o remount,nosuid /run/homefs 2>/dev/null || true
btrfs quota enable /run/homefs 2>/dev/null || true
mount --make-rshared /run/homefs

# 2. Ensure /run/dojo is a shared mountpoint for dojofs FUSE propagation.
if ! mountpoint -q /run/dojo; then
    mount --bind /run/dojo /run/dojo
fi
mount --make-rshared /run/dojo

# 3. Match host iptables backend (same fallback as dojo-init).
if [ -n "$(cat /proc/net/ip_tables_names 2>/dev/null || true)" ]; then
    update-alternatives --set iptables /usr/sbin/iptables-legacy >/dev/null 2>&1 || true
    update-alternatives --set ip6tables /usr/sbin/ip6tables-legacy >/dev/null 2>&1 || true
else
    nft list tables >/dev/null 2>&1 || true
    if [ ! -e /sys/module/nf_tables ]; then
        update-alternatives --set iptables /usr/sbin/iptables-legacy >/dev/null 2>&1 || true
        update-alternatives --set ip6tables /usr/sbin/ip6tables-legacy >/dev/null 2>&1 || true
    fi
fi

# 4. Bind 192.168.42.1 inside this container's isolated netns for challenge callbacks (pwn.college).
ip link show dojo0 >/dev/null 2>&1 || ip link add dojo0 type dummy
ip addr replace 192.168.42.1/32 dev dojo0
ip link set dojo0 up

# 5. Start inner dockerd exposing a private Unix socket shared ONLY with app/teaching-worker.
rm -f /var/run/docker.pid /var/run/docker.sock /run/workspace-docker/docker.sock
cat >/tmp/dev-daemon.json <<'JSON'
{
  "data-root": "/data/docker",
  "hosts": [
    "unix:///var/run/docker.sock",
    "unix:///run/workspace-docker/docker.sock"
  ],
  "storage-driver": "overlay2",
  "iptables": true
}
JSON
dockerd --config-file /tmp/dev-daemon.json >/tmp/dockerd.log 2>&1 &
DOCKERD_PID=$!

cleanup() {
    set +e
    [ -n "${RELAY_PID:-}" ] && kill "$RELAY_PID" 2>/dev/null || true
    docker rm -f dev-workspace-nginx dev-dojofs dev-homefs >/dev/null 2>&1 || true
    kill "$DOCKERD_PID" 2>/dev/null || true
    wait "$DOCKERD_PID" 2>/dev/null || true
    umount /run/homefs 2>/dev/null || true
    [ -n "${LOOP_DEV:-}" ] && losetup -d "$LOOP_DEV" 2>/dev/null || true
}
trap cleanup EXIT TERM INT

for _ in $(seq 1 60); do
    if docker info >/dev/null 2>&1; then
        break
    fi
    sleep 1
done
docker info >/dev/null 2>&1 || { echo "dockerd failed to start"; cat /tmp/dockerd.log; exit 1; }

chown root:36591 /run/workspace-docker/docker.sock
chmod 0660 /run/workspace-docker/docker.sock

# 6. Create inner workspace_net (10.0.0.0/8) isolated inside this container's netns.
if ! docker network inspect workspace_net >/dev/null 2>&1; then
    docker network create \
        --driver bridge \
        --subnet 10.0.0.0/8 \
        --gateway 10.0.0.1 \
        -o com.docker.network.bridge.name=workspace_net \
        workspace_net
fi

# 7. Start lightweight dynamic TCP relay 10.0.0.1:18000 -> app:8000 so inner nginx
#    resolves app's current compose IP on every connection even after app recreates.
python3 - <<'PY' &
import asyncio

async def pipe(reader, writer):
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except Exception:
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass

async def handle(client_reader, client_writer):
    try:
        upstream_reader, upstream_writer = await asyncio.open_connection("app", 8000)
    except Exception:
        client_writer.close()
        return
    await asyncio.gather(
        pipe(client_reader, upstream_writer),
        pipe(upstream_reader, client_writer),
    )

async def main():
    server = await asyncio.start_server(handle, "10.0.0.1", 18000)
    async with server:
        await server.serve_forever()

asyncio.run(main())
PY
RELAY_PID=$!

# 8. Start inner homefs plugin container.
docker rm -f dev-homefs >/dev/null 2>&1 || true
rm -f /var/run/docker/plugins/homefs.sock
docker run -d \
    --name dev-homefs \
    --restart unless-stopped \
    --privileged \
    --network host \
    -e STORAGE_ROOT=/run/homefs \
    -e STORAGE_HOST=127.0.0.1 \
    -v /run/homefs:/run/homefs:shared \
    -v /var/run/docker/plugins:/var/run/docker/plugins \
    pwncollege-homefs \
    gunicorn 'homefs:create_app()' \
        --bind=unix:/run/docker/plugins/homefs.sock \
        --bind=127.0.0.1:4201 \
        --workers=4 \
        --threads=4 \
        --timeout=300 >/dev/null

for _ in $(seq 1 30); do
    [ -S /var/run/docker/plugins/homefs.sock ] && break
    sleep 1
done
[ -S /var/run/docker/plugins/homefs.sock ] || { echo "homefs socket failed"; docker logs dev-homefs; exit 1; }

# 9. Start inner dojofs container.
docker rm -f dev-dojofs >/dev/null 2>&1 || true
docker run -d \
    --name dev-dojofs \
    --restart unless-stopped \
    --privileged \
    --pid host \
    -v /run/dojo:/run/dojo:shared \
    -v /var/run/docker.sock:/var/run/docker.sock:ro \
    pwncollege-dojofs >/dev/null

for _ in $(seq 1 30); do
    [ -d /run/dojo/dojofs ] && break
    sleep 1
done
[ -d /run/dojo/dojofs ] || { echo "dojofs failed"; docker logs dev-dojofs; exit 1; }

# 10. Render inner workspace-nginx config with WORKSPACE_SECRET and start workspace proxy.
python3 - <<'PY'
import os, pathlib
secret = os.environ.get("WORKSPACE_SECRET", "").strip()
if not secret:
    raise SystemExit("WORKSPACE_SECRET is required")
tpl = pathlib.Path("/etc/aisecedu/workspace-proxy.conf.template").read_text(encoding="utf-8")
pathlib.Path("/run/workspace-proxy.conf").write_text(
    tpl.replace("__WORKSPACE_SECRET__", secret),
    encoding="utf-8",
)
PY

docker rm -f dev-workspace-nginx >/dev/null 2>&1 || true
docker run -d \
    --name dev-workspace-nginx \
    --restart unless-stopped \
    --network workspace_net \
    -p 0.0.0.0:8081:8081 \
    -p 192.168.42.1:80:80 \
    -v /run/workspace-proxy.conf:/etc/nginx/workspace-proxy.conf:ro \
    pwncollege-nginx \
    nginx -c /etc/nginx/workspace-proxy.conf -g 'daemon off;' >/dev/null

for _ in $(seq 1 20); do
    if curl -fsS http://127.0.0.1:8081/healthz >/dev/null 2>&1; then
        break
    fi
    sleep 1
done
curl -fsS http://127.0.0.1:8081/healthz >/dev/null 2>&1 || { echo "workspace-nginx failed"; docker logs dev-workspace-nginx; exit 1; }

echo "workspace-dind ready (inner dockerd, homefs, dojofs, workspace-nginx up)"
wait "$DOCKERD_PID"

#!/usr/bin/env bash
set -euo pipefail

# One-click deployment script for Xuanjia Public Interactive Demo on a Linux VPS (e.g. GCP)
# Domain example: xuanjia.fisherder.top (behind Cloudflare DNS or direct Caddy HTTPS)

DOMAIN="${1:-xuanjia.fisherder.top}"
INSTALL_DIR="${INSTALL_DIR:-/opt/xuanjia-demo}"
REPO_URL="${REPO_URL:-https://github.com/Fisherder/Xuanjia.git}"

echo "==> Deploying Xuanjia Demo for https://${DOMAIN} into ${INSTALL_DIR}"

if ! command -v docker >/dev/null 2>&1; then
  echo "ERROR: Docker is not installed. Install Docker first: curl -fsSL https://get.docker.com | sh"
  exit 1
fi

if [[ -d "${INSTALL_DIR}/.git" ]]; then
  git -C "${INSTALL_DIR}" fetch --depth 1 origin main
  git -C "${INSTALL_DIR}" reset --hard origin/main
else
  sudo mkdir -p "${INSTALL_DIR}"
  sudo chown "$(id -u):$(id -g)" "${INSTALL_DIR}"
  git clone --depth 1 "${REPO_URL}" "${INSTALL_DIR}"
fi

cd "${INSTALL_DIR}"

# Build & launch lightweight demo container (binds 127.0.0.1:8088, ~150MB RAM, read-only rootfs)
DEMO_BIND_HOST=127.0.0.1 DEMO_PORT=8088 DEMO_PUBLIC_URL="https://${DOMAIN}" \
  docker compose -f docker-compose.demo.yml up -d --build

echo "==> Waiting for local health check..."
for i in $(seq 1 20); do
  if curl -fsS http://127.0.0.1:8088/healthz >/dev/null 2>&1; then
    echo "==> Demo container is healthy on http://127.0.0.1:8088"
    break
  fi
  sleep 1
done

cat <<EOF

====================================================================
Xuanjia Demo container is running on 127.0.0.1:8088!
Choose ONE reverse-proxy option to expose https://${DOMAIN}:

Option A — Caddy (zero-config automatic HTTPS, recommended):
  Add to /etc/caddy/Caddyfile:
    ${DOMAIN} {
      encode gzip zstd
      reverse_proxy 127.0.0.1:8088
    }
  Then run: sudo systemctl reload caddy

Option B — Nginx (with Cloudflare Full SSL / Certbot):
  location / {
    proxy_pass http://127.0.0.1:8088;
    proxy_set_header Host \$host;
    proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto \$scheme;
  }

Option C — Cloudflare Tunnel (zero open firewall ports on GCP):
  cloudflared tunnel --url http://127.0.0.1:8088
====================================================================
EOF

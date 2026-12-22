#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

echo "Running public-release sanitization audit in $ROOT_DIR ..."
FAILED=0

check_pattern() {
  local label="$1"
  local pattern="$2"
  local hits
  hits=$(grep -rnI --exclude-dir=.git --exclude-dir=node_modules --exclude-dir=.venv \
    --exclude='*.lock' --exclude='package-lock.json' --exclude='pnpm-lock.yaml' \
    --exclude='sanitize-audit.sh' -E "$pattern" . 2>/dev/null || true)
  if [[ -n "$hits" ]]; then
    echo "FAIL [$label]:"
    echo "$hits" | head -n 20
    FAILED=1
  else
    echo "PASS [$label]"
  fi
}

check_pattern "Internal/Prod Server IPs" '(10\.92\.[0-9]+\.[0-9]+|62\.234\.153\.107|192\.168\.3\.111)'
check_pattern "Real SSH Host Fingerprint" 'oUzIniKckOwsMCmyzF5nUuTIHFiPaJaMJTrk3rQqROQ'
check_pattern "Personal Local Paths" '/Users/fisherder'
check_pattern "Personal Email or Real Name" '(651057327@qq\.com|zhangyiao@bupt\.edu\.cn|张艺翱)'
check_pattern "University / VPN Identifiers" '(北京邮电|北邮|(^|[^A-Za-z0-9_])BUPT([^A-Za-z0-9_]|$)|bupt\.edu\.cn|aTrust)'
check_pattern "Live API Keys / Private Keys" '(sk-[a-zA-Z0-9]{20,}|ghp_[a-zA-Z0-9]{20,}|gho_[a-zA-Z0-9]{20,}|AKIA[0-9A-Z]{16}|BEGIN (RSA|OPENSSH|EC) PRIVATE KEY)'

if [[ "$FAILED" -ne 0 ]]; then
  echo "Sanitization audit FAILED. Fix items above before publishing."
  exit 1
fi

echo "All public-release sanitization checks PASSED."

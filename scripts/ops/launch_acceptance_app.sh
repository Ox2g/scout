#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  echo "Usage: $0 [isolated_acceptance_dir]"
  echo "Creates a fresh synthetic fixture or reuses a marked fixture, then launches ScoutApp."
  echo "Requires Python 3.11+ and Swift. Set SCOUT_PYTHON to use a specific Python executable."
  exit 0
fi

if [[ "$#" -gt 1 || "${1:-}" == -* ]]; then
  echo "Usage: $0 [isolated_acceptance_dir]" >&2
  exit 2
fi

if [[ -n "${SCOUT_PYTHON:-}" ]]; then
  candidates=("${SCOUT_PYTHON}")
else
  candidates=(python3 python3.14 python3.13 python3.12 python3.11)
fi
PYTHON_BIN=""
for candidate in "${candidates[@]}"; do
  if path="$(command -v "$candidate")" && "$path" -c 'import sys; raise SystemExit(sys.version_info < (3, 11))'; then
    PYTHON_BIN="$path"
    break
  fi
done
if [[ -z "$PYTHON_BIN" ]]; then
  echo "Scout requires Python 3.11 or newer. Set SCOUT_PYTHON to an installed interpreter." >&2
  exit 1
fi

if [[ "$#" -eq 1 ]]; then
  TARGET_DIR="$1"
else
  mkdir -p "$REPO_ROOT/.runtime-test"
  TARGET_DIR="$(mktemp -d "$REPO_ROOT/.runtime-test/acceptance.XXXXXX")"
fi
"$PYTHON_BIN" -B "$REPO_ROOT/scripts/ops/setup_acceptance_env.py" --target-dir "$TARGET_DIR"
TARGET_DIR="$(cd "$TARGET_DIR" && pwd -P)"

SWIFT_ARGS=(--package-path "$REPO_ROOT/client/macos")
if [[ -n "${SCOUT_SWIFT_BUILD_DIR:-}" ]]; then
  SWIFT_ARGS+=(--scratch-path "$SCOUT_SWIFT_BUILD_DIR")
fi
swift build "${SWIFT_ARGS[@]}"
APP_BIN="$(swift build "${SWIFT_ARGS[@]}" --show-bin-path)/ScoutApp"

export SCOUT_PYTHON="$PYTHON_BIN"
export SCOUT_CONFIG_PATH="$TARGET_DIR/isolated.toml"
export SCOUT_LOG_DIR="$TARGET_DIR/logs/app"
export SCOUT_VAULT_SETTINGS="$TARGET_DIR/vault-settings.json"
unset SCOUT_VAULT_ROOT SCOUT_DB_PATH
exec "${APP_BIN}" \
  --repo "${REPO_ROOT}" \
  --fallback-vault "${TARGET_DIR}/vault" \
  --fallback-db "${TARGET_DIR}/scout.sqlite3"

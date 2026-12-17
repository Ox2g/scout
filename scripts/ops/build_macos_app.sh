#!/usr/bin/env bash
set -euo pipefail

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  echo "Usage: bash $0"
  echo "Builds Scout.app and prints its path. Set SCOUT_SWIFT_BUILD_DIR to change the build directory."
  exit 0
fi
if [[ "$#" -ne 0 ]]; then
  echo "Usage: bash $0" >&2
  exit 2
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
MACOS_DIR="$REPO_ROOT/client/macos"
BUILD_DIR="${SCOUT_SWIFT_BUILD_DIR:-$MACOS_DIR/.build}"
mkdir -p "$BUILD_DIR"
BUILD_DIR="$(cd "$BUILD_DIR" && pwd -P)"
ARGS=(--package-path "$MACOS_DIR" --scratch-path "$BUILD_DIR")
swift build "${ARGS[@]}" >&2
BIN_DIR="$(swift build "${ARGS[@]}" --show-bin-path)"

APP="$BUILD_DIR/Scout.app"
CONTENTS="$APP/Contents"
mkdir -p "$CONTENTS/MacOS" "$CONTENTS/Resources"
install -m 644 "$MACOS_DIR/Packaging/Info.plist" "$CONTENTS/Info.plist"
plutil -insert ScoutRepoRoot -string "$REPO_ROOT" "$CONTENTS/Info.plist"
if [[ -n "${SCOUT_PYTHON:-}" ]]; then
  PYTHON_BIN="$(command -v "$SCOUT_PYTHON")"
  plutil -insert ScoutPythonExecutable -string "$PYTHON_BIN" "$CONTENTS/Info.plist"
fi
install -m 644 "$MACOS_DIR/Sources/ScoutCore/Resources/AppIcon.icns" "$CONTENTS/Resources/AppIcon.icns"
install -m 644 "$MACOS_DIR/Sources/ScoutCore/Resources/facets.json" "$CONTENTS/Resources/facets.json"
install -m 644 "$REPO_ROOT/docs/ops/agent-skills.md" "$CONTENTS/Resources/agent-skills.md"
TEMP_BINARY="$(mktemp "$CONTENTS/MacOS/.ScoutApp.XXXXXX")"
trap 'rm -f "$TEMP_BINARY"' EXIT
install -m 755 "$BIN_DIR/ScoutApp" "$TEMP_BINARY"
mv -f "$TEMP_BINARY" "$CONTENTS/MacOS/ScoutApp"
printf '%s\n' "$APP"

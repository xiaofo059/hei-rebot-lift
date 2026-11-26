#!/usr/bin/env bash
# USB entry point; shared startup and shutdown behavior lives in the existing launcher.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec bash "$ROOT/start_real_teleop.sh" --usb "$@"

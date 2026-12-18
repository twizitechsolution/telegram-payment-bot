#!/usr/bin/env bash
set -euo pipefail

# Run this script from the project root on your Linux aaPanel server, e.g.:
#   cd /www/wwwroot/tel-payment && bash deploy/aapanel/setup_linux.sh

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
echo "Project root: $PROJECT_DIR"

# 1. Backend Python 3.12 venv + dependencies
cd "$PROJECT_DIR/backend"
PYTHON_BIN="${PYTHON_BIN:-python3.12}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  PYTHON_BIN="python3"
fi
echo "Using Python: $($PYTHON_BIN --version)"

$PYTHON_BIN -m venv .venv
./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/pip install -r requirements.txt

# 2. Update automation_data/config.json paths for this Linux server
$PYTHON_BIN - <<PY
import json
from pathlib import Path

root = Path("$PROJECT_DIR")
cfg_path = root / "backend" / "automation_data" / "config.json"
if cfg_path.exists():
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["inboxDir"] = str(root / "automation" / "inbox")
    cfg["backupDir"] = str(root / "automation" / "backup")
    cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    print("Updated config.json inboxDir/backupDir to", cfg["inboxDir"])
PY

mkdir -p "$PROJECT_DIR/automation/inbox/Application Payment" \
         "$PROJECT_DIR/automation/inbox/Withdrawal Payment" \
         "$PROJECT_DIR/automation/backup/originals" \
         "$PROJECT_DIR/automation/backup/edited"

# 3. Frontend build (empty NEXT_PUBLIC_API_URL uses same-origin /api/* via Nginx)
cd "$PROJECT_DIR/frontend"
npm ci || npm install
NEXT_PUBLIC_API_URL="" npm run build

echo ""
echo "Setup complete! Start both Backend & Frontend with PM2:"
echo "  cd $PROJECT_DIR"
echo "  pm2 start deploy/aapanel/ecosystem.config.js"
echo "  pm2 save"

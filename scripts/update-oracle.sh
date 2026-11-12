#!/usr/bin/env bash
# Canvas Pulse — update the Oracle VM to the latest code on main.
# Run as the ubuntu user from anywhere on the VM:
#   ~/canvas-pulse/scripts/update-oracle.sh
set -euo pipefail
cd ~/canvas-pulse
git pull --ff-only
cd app
.venv/bin/pip install -q -r requirements.txt
sudo systemctl restart canvas-pulse.service
sudo systemctl reload caddy.service || true
echo "Updated. Check: systemctl status canvas-pulse"

#!/bin/bash
# Pull the latest committed code, reinstall, and restart. Run on the instance as ec2-user.
set -euo pipefail
cd /opt/studio
git pull --ff-only
.venv/bin/pip install -e .
sudo systemctl restart creative-studio
sleep 3
curl -fsS localhost/ >/dev/null && echo "up" || echo "check: journalctl -u creative-studio -n 50"

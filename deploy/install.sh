#!/usr/bin/env bash
# Build the environment, run the tests, install and start the service. Safe to re-run.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT=$PWD
LAKE=${BA_LAKE_DIR:-$HOME/market-lab/data/lake}
mkdir -p data "$HOME/.cache/py-yfinance"
uv sync -q
.venv/bin/python -W ignore -m pytest -q
sed -e "s#@USER@#$USER#g; s#@ROOT@#$ROOT#g; s#@HOME@#$HOME#g; s#@LAKE@#$LAKE#g" deploy/bloomadj.service | sudo tee /etc/systemd/system/bloomadj.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable -q bloomadj
sudo systemctl restart bloomadj
for _ in $(seq 30); do curl -fsS 2>/dev/null http://127.0.0.1:8151/api/health && echo && exit 0; sleep 1; done
journalctl -u bloomadj -n 30 --no-pager
exit 1

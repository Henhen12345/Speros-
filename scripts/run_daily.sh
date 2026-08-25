#!/usr/bin/env bash
# Daily batch refresh — schedule at 5am PT:
#   crontab: 0 5 * * * /path/to/Speros-/scripts/run_daily.sh >> /var/log/speros.log 2>&1
# (use `CRON_TZ=America/Los_Angeles` or convert to server TZ)
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -d .venv ]; then source .venv/bin/activate; fi
python -m app.pipeline

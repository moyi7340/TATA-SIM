#!/bin/bash
set -e
cd "$(dirname "$0")"
export MODE=demo DATA_DIR="$HOME/Library/Application Support/TATA-SIM/Demo"
PY=python3
if [ ! -x .venv/bin/python ]; then
  [ -x "$PY" ] || PY=python3
  "$PY" -m venv .venv
fi
.venv/bin/python -c 'import fastapi,uvicorn,gsm0338,cryptography,serial' 2>/dev/null || .venv/bin/pip install -r server/requirements.txt
if curl -fsS http://127.0.0.1:8765/ | grep -q 'TATA SIM'; then open http://127.0.0.1:8765/; exit; fi
(sleep 2; open http://127.0.0.1:8765/) &
exec .venv/bin/python -m uvicorn main:app --app-dir server --host 127.0.0.1 --port 8765 --no-access-log

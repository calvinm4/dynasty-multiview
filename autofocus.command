#!/bin/bash
# Start the screen reader that drives Auto focus. Extra arguments go to producer/producer.py.
cd "$(dirname "$0")" || exit 1
if [ ! -d .venv ]; then
  python3 -m venv .venv || exit 1
fi
.venv/bin/python -c "import ocrmac, streamlink" 2>/dev/null || .venv/bin/pip install -q -r producer/requirements.txt || exit 1
exec .venv/bin/python producer/producer.py "$@"

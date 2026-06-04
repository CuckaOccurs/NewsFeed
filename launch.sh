#!/bin/bash
# Launch NewsFeed
cd "$(dirname "$0")"
# Try uv-style .venv first, then legacy venv
if [ -f ".venv/bin/python" ]; then
    exec .venv/bin/python app.py "$@"
else
    exec venv/bin/python app.py "$@"
fi

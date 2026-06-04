#!/bin/bash
# NewsFeed Workbench — Stop
echo "🛑 Stopping NewsFeed workbench..."

echo -n "  app.py... "
PIDS=$(pgrep -f "python.*app.py" 2>/dev/null)
if [ -n "$PIDS" ]; then
    echo "$PIDS" | xargs kill 2>/dev/null
    echo "killed ($PIDS)"
else
    echo "not running"
fi

echo "✅ Done."
sleep 1

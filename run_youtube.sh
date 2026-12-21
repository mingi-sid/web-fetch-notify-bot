#!/bin/bash

# Runs the YouTube live-archive summary pipeline (run hourly).
#   ./run_youtube.sh            -> find new live archives, summarize, send
#   ./run_youtube.sh --dry-run  -> print instead of sending

export PATH="$HOME/.deno/bin:$PATH"
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" &>/dev/null && pwd)"
cd "$PROJECT_DIR"

# cron has a minimal PATH; let yt-dlp find deno (JS runtime) if installed.
export PATH="$HOME/.deno/bin:$PATH"

if [ -f ".venv/bin/activate" ]; then
    source .venv/bin/activate
fi

python3 youtube_main.py "$@"

# --- Cron Job Instructions ---
#
# 0 * * * * /path/to/web-fetch-notify-bot/run_youtube.sh >> /path/to/web-fetch-notify-bot/cron.log 2>&1

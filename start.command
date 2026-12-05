#!/bin/bash
# Serve the viewer on localhost and open it. Twitch embeds need an http address.
cd "$(dirname "$0")" || exit 1
PORT="${PORT:-8765}"
(sleep 1 && open "http://localhost:${PORT}/") &
exec python3 -m http.server "$PORT" --bind 127.0.0.1

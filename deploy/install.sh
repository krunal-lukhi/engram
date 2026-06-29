#!/usr/bin/env bash
# Install the Learning Assistant backend as a macOS launchd agent so it starts
# at login and stays running at http://localhost:8000 (serving API + dashboard).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LABEL="com.learningassistant.backend"
PLIST_DST="$HOME/Library/LaunchAgents/$LABEL.plist"

echo "Repo: $REPO_ROOT"
mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"

# Render the plist template with absolute paths.
sed -e "s|__REPO_ROOT__|$REPO_ROOT|g" -e "s|__HOME__|$HOME|g" \
    "$REPO_ROOT/deploy/$LABEL.plist" > "$PLIST_DST"
chmod +x "$REPO_ROOT/backend/run.sh"

# Reload if already installed.
launchctl unload "$PLIST_DST" 2>/dev/null || true
launchctl load "$PLIST_DST"

echo
echo "Installed + started '$LABEL'."
echo "  Dashboard + API: http://localhost:8000"
echo "  Logs:            ~/Library/Logs/learning-assistant.log"
echo "  Stop:            launchctl unload $PLIST_DST"
echo "  Start:           launchctl load   $PLIST_DST"

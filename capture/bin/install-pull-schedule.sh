#!/usr/bin/env bash
# Pull the capture inbox every 5 minutes with launchd. Usage: bash bin/install-pull-schedule.sh
# Safe to re-run: it replaces the job. Remove with:
#   launchctl bootout gui/$(id -u)/com.jetos.capture-pull && rm ~/Library/LaunchAgents/com.jetos.capture-pull.plist
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
label="com.jetos.capture-pull"
plist="$HOME/Library/LaunchAgents/$label.plist"
log="$HOME/Library/Logs/jetos-capture-pull.log"
aws_dir="$(dirname "$(command -v aws)")"
# launchd runs a copy from Application Support: on the mini, ~/projects is on an external drive, and
# macOS privacy controls stop background jobs from reading there ("Operation not permitted").
app_dir="$HOME/Library/Application Support/JetOS"

mkdir -p "$(dirname "$plist")" "$(dirname "$log")" "$app_dir"
install -m 755 "$root/bin/pull-inbox.sh" "$app_dir/capture-pull.sh"
cat > "$plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key>
  <array><string>/bin/bash</string><string>$app_dir/capture-pull.sh</string></array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>$aws_dir:/usr/bin:/bin</string>
    <key>HOME</key><string>$HOME</string>
  </dict>
  <key>StartInterval</key><integer>300</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$log</string>
  <key>StandardErrorPath</key><string>$log</string>
</dict>
</plist>
EOF
plutil -lint "$plist" >/dev/null
launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$plist"
echo "Scheduled $label every 5 minutes. Log: $log"

#!/usr/bin/env bash
# Copy captures from the S3 inbox to this machine. Usage: bash bin/pull-inbox.sh [destination]
# The bucket comes from ${XDG_CONFIG_HOME:-$HOME/.config}/jetos/capture.env, which deploy.sh writes.
# Uses the read-only `jetos-inbox` profile (bin/make-reader-key.sh) so it works unattended.
set -euo pipefail

config="${XDG_CONFIG_HOME:-$HOME/.config}/jetos/capture.env"
if [ -f "$config" ]; then
  . "$config"
fi
: "${JETOS_INBOX_BUCKET:?not set: run bin/deploy.sh, or put JETOS_INBOX_BUCKET in $config}"
profile="${JETOS_INBOX_PROFILE:-jetos-inbox}"
dest="${1:-${JETOS_INBOX_DIR:-$HOME/jetos-inbox}}"

mkdir -p "$dest"
aws s3 sync "s3://$JETOS_INBOX_BUCKET/inbox/" "$dest/" --profile "$profile" \
  --region "${JETOS_INBOX_REGION:-us-east-1}" --only-show-errors
echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) inbox synced to $dest"

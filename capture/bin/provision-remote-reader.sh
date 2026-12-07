#!/usr/bin/env bash
# Give another Mac (e.g. a second mini) its own read-only inbox key over SSH.
# Usage: bash bin/provision-remote-reader.sh <user@host>
#
# For a server whose Keychain is locked to SSH sessions. This Mac's admin profile creates the key; the
# key travels over SSH stdin into the remote ~/.aws/credentials (mode 600) as profile `jetos-inbox`.
# It is never printed or written on this Mac. The user chose a file over the Keychain for the mini on
# 2026-12-06: the key can only read inbox/, and pulled notes sit on that disk as plain files anyway.
set -euo pipefail

target="${1:?usage: bash bin/provision-remote-reader.sh <user@host>}"
admin_profile="${JETOS_AWS_PROFILE:-personal}"
config="${XDG_CONFIG_HOME:-$HOME/.config}/jetos/capture.env"
. "$config"
remote_path='export PATH=/opt/homebrew/bin:/usr/local/bin:$PATH'

if ssh "$target" "$remote_path; aws configure get aws_access_key_id --profile jetos-inbox" >/dev/null 2>&1; then
  echo "$target already has a jetos-inbox key."
else
  read -r key_id key_secret <<<"$(aws iam create-access-key --profile "$admin_profile" --user-name jetos-inbox-reader \
    --query 'AccessKey.[AccessKeyId,SecretAccessKey]' --output text)"
  if ! printf '%s %s\n' "$key_id" "$key_secret" | ssh "$target" "$remote_path; umask 077; read -r id secret; \
      aws configure set aws_access_key_id \"\$id\" --profile jetos-inbox && \
      aws configure set aws_secret_access_key \"\$secret\" --profile jetos-inbox && chmod 600 ~/.aws/credentials"; then
    aws iam delete-access-key --profile "$admin_profile" --user-name jetos-inbox-reader --access-key-id "$key_id"
    echo "Could not install the key on $target, so it was deleted again." >&2
    exit 1
  fi
  unset key_secret
  echo "Installed reader key $key_id on $target."
fi

ssh "$target" "$remote_path; aws configure set region '$JETOS_INBOX_REGION' --profile jetos-inbox; \
  mkdir -p ~/.config/jetos; \
  printf 'JETOS_INBOX_BUCKET=%s\nJETOS_INBOX_REGION=%s\n' '$JETOS_INBOX_BUCKET' '$JETOS_INBOX_REGION' > ~/.config/jetos/capture.env; \
  for attempt in 1 2 3 4 5 6; do \
    aws sts get-caller-identity --profile jetos-inbox --query Arn --output text 2>/dev/null && exit 0; sleep 5; \
  done; echo 'key not accepted after 30s (a new IAM key can take a few seconds)' >&2; exit 1"

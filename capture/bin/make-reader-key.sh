#!/usr/bin/env bash
# Give this Mac read-only access to the capture inbox, for unattended pulls.
# Usage: bash bin/make-reader-key.sh [--rotate]
#
# Creates an access key for the IAM user jetos-inbox-reader (it can only list and read inbox/), keeps it
# in this Mac's Keychain, and adds an AWS profile `jetos-inbox` that reads it from there through
# credential_process. Nothing is written to disk in plain text. One key per machine (IAM allows two per
# user, enough for the laptop and the mini). --rotate replaces only this machine's key.
set -euo pipefail

admin_profile="${JETOS_AWS_PROFILE:-personal}"
user_name="jetos-inbox-reader"
keychain_service="jetos-inbox-reader"
rotate="${1:-}"

if security find-generic-password -s "$keychain_service" -a "$USER" >/dev/null 2>&1 && [ "$rotate" != "--rotate" ]; then
  echo "This Mac already has a reader key (Keychain: $keychain_service)."
else
  old_key_id=""
  if [ "$rotate" = "--rotate" ]; then
    old_key_id="$(security find-generic-password -s "$keychain_service" -a "$USER" -w 2>/dev/null \
      | sed -E 's/.*"AccessKeyId":"([^"]+)".*/\1/' || true)"
  fi
  read -r key_id key_secret <<<"$(aws iam create-access-key --profile "$admin_profile" --user-name "$user_name" \
    --query 'AccessKey.[AccessKeyId,SecretAccessKey]' --output text)"
  security add-generic-password -U -s "$keychain_service" -a "$USER" \
    -w "$(printf '{"Version":1,"AccessKeyId":"%s","SecretAccessKey":"%s"}' "$key_id" "$key_secret")"
  unset key_secret
  echo "Created reader key $key_id and stored it in the Keychain ($keychain_service)."
  if [ -n "$old_key_id" ] && [ "$old_key_id" != "$key_id" ]; then
    aws iam delete-access-key --profile "$admin_profile" --user-name "$user_name" --access-key-id "$old_key_id"
    echo "Deleted this Mac's previous key $old_key_id."
  fi
fi

aws configure set profile.jetos-inbox.credential_process \
  "/usr/bin/security find-generic-password -s $keychain_service -a $USER -w"
aws configure set profile.jetos-inbox.region "$(aws configure get region --profile "$admin_profile")"
echo "AWS profile jetos-inbox is ready."

#!/usr/bin/env bash
# Deploy the JetOS capture connector.
# Usage: bash bin/deploy.sh <expected-aws-account-id>
# Refuses any other AWS account, refuses if the tests fail, and keeps the token in the macOS Keychain
# (only its SHA-256 goes to AWS).
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
profile="${JETOS_AWS_PROFILE:-personal}"
stack="jetos-capture"
function_name="jetos-capture"
keychain_service="jetos-capture-token"
expected_account="${1:?usage: bash bin/deploy.sh <expected-aws-account-id>}"

actual_account="$(aws sts get-caller-identity --profile "$profile" --query Account --output text)"
if [ "$actual_account" != "$expected_account" ]; then
  echo "Refusing: profile '$profile' is account $actual_account, not $expected_account." >&2
  exit 1
fi

(cd "$root" && python3 -m unittest -q) || { echo "Tests failed, not deploying." >&2; exit 1; }

if ! security find-generic-password -s "$keychain_service" -a "$USER" >/dev/null 2>&1; then
  security add-generic-password -s "$keychain_service" -a "$USER" -w "$(openssl rand -hex 32)"
  echo "Created a new connector token in the Keychain (service: $keychain_service)."
fi
token_sha256="$(security find-generic-password -s "$keychain_service" -a "$USER" -w | tr -d '\n' | shasum -a 256 | cut -d' ' -f1)"

aws cloudformation deploy --profile "$profile" --stack-name "$stack" \
  --template-file "$root/infra/template.yaml" --capabilities CAPABILITY_IAM CAPABILITY_NAMED_IAM \
  --parameter-overrides "TokenSha256=$token_sha256" --no-fail-on-empty-changeset

build_dir="$(mktemp -d)"
cp "$root/server.py" "$build_dir/"
(cd "$build_dir" && zip -q -X capture.zip server.py)
aws lambda update-function-code --profile "$profile" --function-name "$function_name" \
  --zip-file "fileb://$build_dir/capture.zip" --query CodeSha256 --output text
aws lambda wait function-updated --profile "$profile" --function-name "$function_name"

# Function URLs also need InvokeFunction scoped to URL calls. Added here because the CLI flag is certain.
if ! add_out="$(aws lambda add-permission --profile "$profile" --function-name "$function_name" \
  --statement-id public-invoke-via-url --action lambda:InvokeFunction --principal '*' \
  --invoked-via-function-url 2>&1)"; then
  case "$add_out" in
    *ResourceConflictException*) ;;  # already there
    *) echo "$add_out" >&2; exit 1 ;;
  esac
fi

aws cloudformation describe-stacks --profile "$profile" --stack-name "$stack" \
  --query 'Stacks[0].Outputs[].[OutputKey,OutputValue]' --output table

# Where the scheduled pull finds the bucket (kept outside the repo).
config_dir="${XDG_CONFIG_HOME:-$HOME/.config}/jetos"
mkdir -p "$config_dir"
bucket="$(aws cloudformation describe-stacks --profile "$profile" --stack-name "$stack" \
  --query "Stacks[0].Outputs[?OutputKey=='BucketName'].OutputValue" --output text)"
printf 'JETOS_INBOX_BUCKET=%s\nJETOS_INBOX_REGION=%s\n' "$bucket" "$(aws configure get region --profile "$profile")" \
  > "$config_dir/capture.env"
echo "Wrote $config_dir/capture.env"

# JetOS capture connector

Say "capture this..." to Claude on any device and the note lands in the user's S3 inbox. Claude shows the receipt ID the server returned.

- `server.py`: the MCP server (one tool, `capture`). Python standard library only, runs on AWS Lambda.
- `test_server.py`: `python3 -m unittest -v`.
- `infra/template.yaml`: S3 bucket (versioned, private, TLS only), Lambda with a public HTTPS URL, and a role that can only add objects under `inbox/`.
- `bin/deploy.sh <account-id>`: runs the tests, deploys, uploads the code. Refuses any other AWS account.
- `bin/probe.py`: live end-to-end check against the deployed connector.
- `bin/pull-inbox.sh`: copies the inbox to `$HOME/jetos-inbox` (or `$JETOS_INBOX_DIR`) with the read-only `jetos-inbox` profile.
- `bin/make-reader-key.sh`: gives this Mac a read-only inbox key, kept in the Keychain (one key per machine).
- `bin/provision-remote-reader.sh <user@host>`: the same for a server reached over SSH whose Keychain is locked (the mini). The key goes into its `~/.aws/credentials`, mode 600.
- `bin/install-pull-schedule.sh`: runs the pull every 5 minutes with launchd, from a copy in `~/Library/Application Support/JetOS`. Re-run it after changing `pull-inbox.sh`. Log: `~/Library/Logs/jetos-capture-pull.log`.

## Connect it to Claude (once, on claude.ai in a browser)

1. Copy the token: `security find-generic-password -s jetos-capture-token -a "$USER" -w | pbcopy`
2. claude.ai → Settings → Connectors → Add custom connector. URL: the `ConnectorUrl` from the deploy output.
3. Sign-in: **API key** with header `Authorization`, or **No sign-in** plus a request header `Authorization: Bearer <token>`. The server accepts either form.
4. It then shows up in the Claude phone app too.

To rotate the token: delete the Keychain item, run deploy, then remove and re-add the connector (claude.ai can't edit a connector's credentials).

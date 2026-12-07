"""Live end-to-end check of the deployed connector (ISC-12, ISC-25). Usage: python3 bin/probe.py

Leaves one note tagged `probe` in the inbox. Exits non-zero if any check fails.
"""
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
import uuid

PROFILE = os.environ.get("JETOS_AWS_PROFILE", "personal")
STACK = "jetos-capture"
results = []


def aws(*args):
    out = subprocess.run(["aws", *args, "--profile", PROFILE, "--output", "json"],
                         check=True, capture_output=True, text=True).stdout
    return json.loads(out) if out.strip() else None


def aws_raw(*args):
    return subprocess.run(["aws", *args, "--profile", PROFILE], capture_output=True, text=True)


def post(url, body, auth=None):
    headers = {"content-type": "application/json", "accept": "application/json, text/event-stream"}
    if auth:
        headers["authorization"] = auth
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        return e.code, None


def check(name, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""))


def rpc(method, params=None, msg_id=1):
    return {"jsonrpc": "2.0", "id": msg_id, "method": method, **({"params": params} if params is not None else {})}


def main():
    stack = aws("cloudformation", "describe-stacks", "--stack-name", STACK)["Stacks"][0]
    out = {o["OutputKey"]: o["OutputValue"] for o in stack["Outputs"]}
    url, bucket, role = out["ConnectorUrl"], out["BucketName"], out["FunctionRoleArn"]
    token = subprocess.run(["security", "find-generic-password", "-s", "jetos-capture-token", "-a", os.environ["USER"], "-w"],
                           check=True, capture_output=True, text=True).stdout.strip()
    bearer = f"Bearer {token}"

    status, _ = post(url, rpc("ping"))
    check("no token is refused (401)", status == 401, f"got {status}")
    status, _ = post(url, rpc("ping"), "Bearer not-the-token")
    check("wrong token is refused (401)", status == 401, f"got {status}")

    status, body = post(url, rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                "clientInfo": {"name": "jetos-probe", "version": "0"}}), bearer)
    check("initialize succeeds", status == 200 and body and body["result"]["protocolVersion"] == "2025-06-18", f"{status} {body}")

    status, body = post(url, rpc("tools/list"), bearer)
    names = [t["name"] for t in body["result"]["tools"]] if status == 200 else None
    check("capture is the only tool", names == ["capture"], f"{status} {names}")

    marker = f"JetOS probe {uuid.uuid4()}"
    status, body = post(url, rpc("tools/call", {"name": "capture", "arguments": {"text": marker, "tags": ["probe"]}}), bearer)
    data = (body or {}).get("result", {}).get("structuredContent") or {}
    check("capture returns a receipt", status == 200 and data.get("receipt", "").startswith("cap-"), f"{status} {body}")
    if data.get("key"):
        got = aws_raw("s3", "cp", f"s3://{bucket}/{data['key']}", "-")
        check("note is readable from this machine by its key", got.returncode == 0 and marker in got.stdout, got.stderr.strip())
        again = aws_raw("s3api", "put-object", "--bucket", bucket, "--key", data["key"], "--if-none-match", "*")
        check("S3 refuses a second write to the same key", again.returncode != 0 and "PreconditionFailed" in again.stderr,
              again.stderr.strip() or "write succeeded")

    sim = aws("iam", "simulate-principal-policy", "--policy-source-arn", role,
              "--action-names", "s3:PutObject", "s3:GetObject", "s3:DeleteObject", "s3:ListBucket",
              "--resource-arns", f"arn:aws:s3:::{bucket}/inbox/probe.md")
    decisions = {r["EvalActionName"]: r["EvalDecision"] for r in sim["EvaluationResults"]}
    check("connector role may add to inbox/", decisions.get("s3:PutObject") == "allowed", str(decisions))
    check("connector role cannot read, list or delete",
          all(decisions.get(a) != "allowed" for a in ("s3:GetObject", "s3:DeleteObject", "s3:ListBucket")), str(decisions))
    outside = aws("iam", "simulate-principal-policy", "--policy-source-arn", role,
                  "--action-names", "s3:PutObject", "--resource-arns", f"arn:aws:s3:::{bucket}/other/x.md")
    check("connector role cannot write outside inbox/", outside["EvaluationResults"][0]["EvalDecision"] != "allowed")

    reader = out.get("InboxReaderArn")
    if reader:
        rsim = aws("iam", "simulate-principal-policy", "--policy-source-arn", reader,
                   "--action-names", "s3:GetObject", "s3:PutObject", "s3:DeleteObject",
                   "--resource-arns", f"arn:aws:s3:::{bucket}/inbox/probe.md")
        rdec = {r["EvalActionName"]: r["EvalDecision"] for r in rsim["EvaluationResults"]}
        check("reader may read inbox/", rdec.get("s3:GetObject") == "allowed", str(rdec))
        check("reader cannot write or delete",
              all(rdec.get(a) != "allowed" for a in ("s3:PutObject", "s3:DeleteObject")), str(rdec))
        routside = aws("iam", "simulate-principal-policy", "--policy-source-arn", reader,
                       "--action-names", "s3:GetObject", "--resource-arns", f"arn:aws:s3:::{bucket}/other/x.md")
        check("reader cannot read outside inbox/", routside["EvaluationResults"][0]["EvalDecision"] != "allowed")

    print(f"\n{sum(results)}/{len(results)} checks passed")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()

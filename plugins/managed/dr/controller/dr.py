from __future__ import annotations

import argparse
import json
import os
import sys

import httpx


def call(method: str, path: str, **kwargs):
    base = os.environ.get("DR_CONTROLLER_URL", "http://127.0.0.1:8765")
    headers = kwargs.pop("headers", {})
    token = os.environ.get("DR_API_TOKEN")
    if token:
        headers["X-DR-Token"] = token
    with httpx.Client(base_url=base, headers=headers, timeout=30, trust_env=False) as client:
        response = client.request(method, path, **kwargs)
    if response.is_error:
        raise RuntimeError(f"{response.status_code}: {response.json().get('detail', response.text)}")
    return response.json() if response.content else None


def main() -> int:
    parser = argparse.ArgumentParser(prog="dr")
    sub = parser.add_subparsers(dest="command", required=True)
    start = sub.add_parser("start")
    start.add_argument("deal_id")
    start.add_argument("--package-version", default=os.environ.get("DR_PACKAGE_VERSION", "0.1.0"))
    for name in ("status", "resume", "cancel"):
        command = sub.add_parser(name)
        command.add_argument("run_id")
        if name == "cancel":
            command.add_argument("--actor", required=True)
            command.add_argument("--reason", required=True)
    args = parser.parse_args()
    if args.command == "start":
        result = call("POST", "/runs", json={"deal_id": args.deal_id, "package_version": args.package_version})
    elif args.command == "status":
        result = call("GET", f"/runs/{args.run_id}")
    elif args.command == "resume":
        result = call("POST", f"/runs/{args.run_id}/reconcile")
        if result.get("can_resume"):
            result["resume"] = call("POST", f"/runs/{args.run_id}/resume")
    else:
        run = call("GET", f"/runs/{args.run_id}")
        result = call("POST", f"/runs/{args.run_id}/cancel", json={
            "expected_revision": run["state_revision"], "actor": args.actor,
            "reason": args.reason, "idempotency_key": f"cli-cancel:{args.run_id}",
        })
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, httpx.HTTPError) as exc:
        print(json.dumps({"错误": str(exc)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)

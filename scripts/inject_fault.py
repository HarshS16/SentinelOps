"""Inject or clear ShopFlow fault scenarios (FI-01..FI-08).

Usage:
  python scripts/inject_fault.py FI-03 enable --service payment-service --port 8003
  python scripts/inject_fault.py FI-03 disable --service payment-service --port 8003
  python scripts/inject_fault.py clear --service order-service --port 8002
  python scripts/inject_fault.py list --service api-gateway --port 8001
"""

import argparse
import sys

import httpx

SERVICES = {
    "api-gateway": 8001,
    "order-service": 8002,
    "payment-service": 8003,
    "inventory-service": 8004,
}


def main() -> int:
    parser = argparse.ArgumentParser(description="ShopFlow fault injection")
    parser.add_argument("scenario", help="FI-01..FI-08, 'clear', or 'list'")
    parser.add_argument("action", nargs="?", choices=["enable", "disable"], default="enable")
    parser.add_argument("--service", default="api-gateway", choices=list(SERVICES))
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args()

    port = args.port or SERVICES[args.service]
    base = f"http://localhost:{port}"

    if args.scenario == "list":
        resp = httpx.get(f"{base}/admin/faults", timeout=5)
        resp.raise_for_status()
        for f in resp.json()["faults"]:
            print(f"{f['id']}  {'ACTIVE' if f['active'] else '      '}  {f['name']} — {f['description']}")
        return 0

    if args.scenario == "clear":
        resp = httpx.delete(f"{base}/admin/faults", timeout=5)
        resp.raise_for_status()
        print(f"cleared faults on {args.service}:{port}")
        return 0

    resp = httpx.post(
        f"{base}/admin/faults",
        json={"scenario": args.scenario, "enabled": args.action == "enable"},
        timeout=5,
    )
    if resp.status_code >= 400:
        print(resp.text, file=sys.stderr)
        return 1
    print(resp.json())
    return 0


if __name__ == "__main__":
    sys.exit(main())

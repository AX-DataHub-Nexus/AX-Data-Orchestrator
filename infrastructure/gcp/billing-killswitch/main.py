"""GCP spending stop (ADR-0015 §8, security review 2026-12-28 C2). Cloud Run function on the budget's Pub/Sub topic.

When the budget notification reports any cost (costAmount > 0, or >= the budget), this function:
  1. adds two priority-0 deny firewall rules (all ingress, all egress) on the VM's network: GCP firewalls are stateful,
     so an egress deny alone would still let replies to inbound connections out;
  2. stops the VM (its disk is kept: nothing is deleted).
It never disables billing: Google may delete resources of a project without billing (the single VM's database and
backups). Disabling billing stays a manual last resort (README.md). Idempotent: rules that exist and a stopped VM are
fine. Its own service account holds only the permissions below; the VM's service account holds no billing permission.
"""
import base64
import json
import os

import functions_framework
import google.auth
from google.auth.transport.requests import AuthorizedSession

PROJECT, ZONE, INSTANCE = os.environ["PROJECT_ID"], os.environ["ZONE"], os.environ["INSTANCE"]
NETWORK = os.environ.get("NETWORK", "default")
# Cost already looked at after a stop (README §5): the month's later alerts at or below it do not stop the VM again.
ACK_COST = float(os.environ.get("ACK_COST") or 0)
API = f"https://compute.googleapis.com/compute/v1/projects/{PROJECT}"


def _session() -> AuthorizedSession:
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/compute"])
    return AuthorizedSession(creds)


def should_stop(data: dict) -> bool:
    cost, budget = float(data.get("costAmount", 0)), float(data.get("budgetAmount", 0))
    if cost <= ACK_COST:
        return False
    return cost > 0 or (budget > 0 and cost >= budget)


def _ok(r, what: str) -> None:
    if r.status_code == 409:  # already there
        print(f"{what}: already done")
        return
    r.raise_for_status()
    print(f"{what}: requested")


def stop(s: AuthorizedSession) -> None:
    """VM first (it is what costs), then the two rules. Every call is tried; any failure raises at the end so the
    trigger retries (--retry) and the log shows which step failed."""
    calls = [(f"stop {INSTANCE}", f"{API}/zones/{ZONE}/instances/{INSTANCE}/stop", None)]
    for direction, ranges in (("INGRESS", "sourceRanges"), ("EGRESS", "destinationRanges")):
        name = f"udcp-killswitch-deny-{direction.lower()}"
        calls.append((name, f"{API}/global/firewalls", {
            "name": name, "network": f"projects/{PROJECT}/global/networks/{NETWORK}", "direction": direction,
            "priority": 0, "denied": [{"IPProtocol": "all"}], ranges: ["0.0.0.0/0"],
            "description": "budget kill switch (ADR-0015 §8): remove by hand after review"}))
    failed = []
    for what, url, body in calls:
        try:
            _ok(s.post(url, json=body), what)
        except Exception as e:  # noqa: BLE001  try the remaining steps first
            print(f"{what}: FAILED {type(e).__name__}")
            failed.append(what)
    if failed:
        raise RuntimeError(f"kill switch steps failed: {failed}")


@functions_framework.cloud_event
def stop_spending(event) -> None:
    data = json.loads(base64.b64decode(event.data["message"]["data"]))
    print(f"budget {data.get('budgetDisplayName')}: cost {data.get('costAmount')} of {data.get('budgetAmount')} "
          f"{data.get('currencyCode')}")
    if not should_stop(data):
        return
    stop(_session())


if __name__ == "__main__":  # self-check of the trigger rule, no network: python main.py
    assert not should_stop({"costAmount": 0, "budgetAmount": 0.01})
    assert should_stop({"costAmount": 0.001, "budgetAmount": 0.01})
    assert should_stop({"costAmount": 0.01, "budgetAmount": 0.01})
    ACK_COST = 0.05
    assert not should_stop({"costAmount": 0.05, "budgetAmount": 0.01}) and should_stop({"costAmount": 0.06, "budgetAmount": 0.01})
    print("killswitch self-check: PASS")

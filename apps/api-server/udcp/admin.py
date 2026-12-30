"""Operator CLI (launch audit P0-9, P0-4). Runs in the worker container, where the system role lives:

  python -m udcp.admin list
  python -m udcp.admin suspend <slug> --reason "..."      ACTIVE -> SUSPENDED (state machine), API and worker stop
  python -m udcp.admin resume <slug> --reason "..."       SUSPENDED -> ACTIVE
  python -m udcp.admin credit adjust <slug> <amount> <reason>
  python -m udcp.admin refund <order_id> [--amount KRW] [--reason "..."]
  python -m udcp.admin usage                              free-plan usage vs hard stop this month (ADR-0015 §8)
  python -m udcp.admin allow add|remove|list [entry]      invite-only sign-up allowlist (email or domain), no redeploy
  python -m udcp.admin waitlist                           people refused by the allowlist (kept 90 days)
  python -m udcp.admin today                              morning check: last 24 h sign-ups, waitlist, runs, failures, usage

The system role only finds rows across workspaces; every change goes through tenant_session (RLS) with its audit
event in the same transaction, like the worker's own sweeps.
"""
import argparse
import logging
import getpass
import os
import sys
import time
from urllib.parse import quote

from sqlalchemy import text

from . import billing
from .audit import record
from .db import engine, tenant_session
from .auth import Principal
from .errors import UdcpError
from .platform_admin import audit_in, set_tenant_state
from .provisioning import system_engine


def _tenant_id(slug: str):
    with system_engine().connect() as c:
        tid = c.execute(text("select id from platform.tenants where slug = :s"), {"s": slug}).scalar()
    if tid is None:
        raise UdcpError("VAL.NOT_FOUND", f"no workspace {slug}")
    return tid


def list_tenants() -> list[dict]:
    with system_engine().connect() as c:
        return [dict(r) for r in c.execute(text("""select t.slug, t.state,
              (select count(*) from platform.memberships m where m.tenant_id = t.id) as members,
              coalesce((select balance from platform.credit_balances b where b.tenant_id = t.id), 0) as credits,
              coalesce((select messages from platform.ai_usage u where u.tenant_id = t.id and u.month = :m), 0) as ai_messages,
              coalesce((select sum(bytes) from platform.dataset_versions v where v.tenant_id = t.id), 0) as bytes
            from platform.tenants t where t.state <> 'DELETED' order by t.created_at"""),
            {"m": billing.month_start()}).mappings()]


def set_state(slug: str, to: str, reason: str, by: str) -> str:
    """suspend (to=SUSPENDED) or resume (to=ACTIVE); the same path as the operator console."""
    return set_tenant_state(_tenant_id(slug), to, reason, by)


def adjust_credits(slug: str, amount: int, reason: str, by: str) -> int:
    """Add (amount > 0) or take back (amount < 0) credits, ledger reason 'grant'. -> the new balance."""
    if amount == 0 or not reason.strip():
        raise UdcpError("VAL.INVALID_INPUT", "a non-zero amount and a reason are required")
    tid = _tenant_id(slug)
    with tenant_session(tid) as s:
        left = s.execute(text("""insert into platform.credit_balances (tenant_id, balance) values (:t, :a)
            on conflict (tenant_id) do update set balance = platform.credit_balances.balance + :a, updated_at = now()
            returning balance"""), {"t": tid, "a": amount}).scalar() if amount > 0 else \
            s.execute(text("update platform.credit_balances set balance = balance + :a, updated_at = now() "
                           "where balance + :a >= 0 returning balance"), {"a": amount}).scalar()
        if left is None:
            raise UdcpError("VAL.INVALID_INPUT", "the balance is smaller than the amount taken back")
        s.execute(text("insert into platform.credit_ledger (tenant_id, delta, reason, ref, actor) "
                       "values (:t, :d, 'grant', :r, :a)"), {"t": tid, "d": amount, "r": reason[:120], "a": f"operator:{by}"})
        record(s, tid, f"operator:{by}", "credits.adjusted", "tenant", str(tid), {"amount": amount, "reason": reason[:500]})
    return left


def refund(order_id: str, amount: int | None, reason: str, by: str) -> dict:
    """Cancel a DONE Toss top-up and take its credits back. -> {"state": REFUNDED | ALREADY_REFUNDED | SKIPPED, ...}.

    Without amount: the unused part, min(top-up credits, balance) credits, at the top-up's own won-per-credit price
    rounded down to the won (a partial cancel at Toss). With amount: that many won, if the balance still holds its credits.

    The top-up and balance rows stay locked through the Toss call, so two runs cannot both refund. Toss gets a fixed
    Idempotency-Key: if our commit fails after Toss cancelled, the next run gets the same answer and books it.
    shortcut: one refund per top-up (a second partial refund is refused); allow several when support needs it.
    """
    with system_engine().connect() as c:
        tid = c.execute(text("select tenant_id from platform.topups where order_id = :o"), {"o": order_id}).scalar()
    if tid is None:
        raise UdcpError("VAL.NOT_FOUND", "no such top-up")
    with tenant_session(tid) as s:
        t = s.execute(text("select * from platform.topups where order_id = :o for update"), {"o": order_id}).one()
        if t.refunded_amount:
            return {"state": "ALREADY_REFUNDED", "amount": t.refunded_amount}
        if t.state != "DONE" or t.provider != "toss" or not t.payment_key:
            raise UdcpError("VAL.INVALID_INPUT", f"only a DONE toss top-up can be refunded ({t.state}, {t.provider})")
        bal = s.execute(text("select balance from platform.credit_balances for update")).scalar() or 0
        if amount is None:
            credits = min(t.credits, bal)
            amount = credits * t.amount // t.credits
            if amount == 0:
                raise UdcpError("VAL.INVALID_INPUT", "nothing left to refund: this top-up's credits are all spent")
        else:
            if not 0 < amount <= t.amount:
                raise UdcpError("VAL.INVALID_INPUT", f"refund amount must be 1..{t.amount}")
            credits = t.credits * amount // t.amount
            if bal < credits:  # refuse before any money moves: the workspace already spent these credits
                raise UdcpError("VAL.INVALID_INPUT", f"balance {bal} is below the {credits} credits to take back")
        if not os.environ.get("TOSS_SECRET_KEY"):
            return {"state": "SKIPPED", "detail": "TOSS_SECRET_KEY not set"}
        d = billing._toss(f"/v1/payments/{quote(t.payment_key, safe='')}/cancel",
                          {"cancelReason": reason[:200], "cancelAmount": amount}, idem=f"refund-{order_id}")
        if d.get("status") not in ("CANCELED", "PARTIAL_CANCELED"):
            raise UdcpError("BILLING.PAYMENT_FAILED", f"toss cancel status {d.get('status')}")
        # A retry after a lost commit replays the first answer under the same Idempotency-Key; if the balance moved
        # meanwhile, book what Toss actually cancelled, not what we asked for this time.
        done = (d.get("cancels") or [{}])[-1].get("cancelAmount", amount)
        if done != amount:
            if not (isinstance(done, int) and 0 < done <= t.amount):
                raise UdcpError("BILLING.PAYMENT_FAILED", f"toss cancel amount {done!r}")
            amount, credits = done, min(bal, t.credits * done // t.amount)
        s.execute(text("update platform.topups set refunded_amount = :a, refunded_at = now(), updated_at = now() "
                       "where order_id = :o"), {"a": amount, "o": order_id})
        if credits:
            s.execute(text("update platform.credit_balances set balance = balance - :c, updated_at = now()"), {"c": credits})
            s.execute(text("insert into platform.credit_ledger (tenant_id, delta, reason, ref, actor) "
                           "values (:t, :d, 'refund', :r, :a)"), {"t": tid, "d": -credits, "r": order_id, "a": f"operator:{by}"})
        record(s, tid, f"operator:{by}", "credits.refunded", "topup", order_id,
               {"amount": amount, "credits": credits, "reason": reason[:500]})
    return {"state": "REFUNDED", "amount": amount, "credits": credits}


def allow(action: str, entry: str | None, by: str) -> list[str]:
    """The DB signup allowlist (tenants.signup_allowed). -> the entries after the change."""
    with system_engine().begin() as c:
        if action != "list":
            e = (entry or "").strip().lower().lstrip("@")
            if not e:
                raise UdcpError("VAL.INVALID_INPUT", "an email or domain is required")
            if action == "add":
                c.execute(text("insert into platform.signup_allow (entry, added_by) values (:e, :b) on conflict do nothing"),
                          {"e": e, "b": by[:100]})
            else:
                c.execute(text("delete from platform.signup_allow where entry = :e"), {"e": e})
            logging.getLogger("udcp.admin").warning("operator %s: allow %s", by, action)
        return list(c.execute(text("select entry from platform.signup_allow order by added_at")).scalars())


def waitlist() -> list[dict]:
    with system_engine().connect() as c:
        return [dict(r) for r in c.execute(text("select email, created_at from platform.waitlist order by created_at"))
                .mappings()]


def block(sub: str, by: str) -> dict:
    """The console's block from the command line: record, API tokens, sessions, workspace cleanup. Safe to repeat."""
    from . import moderation
    with system_engine().connect() as c:
        email = c.execute(text("select email from platform.memberships where user_sub = :s and email is not null limit 1"), {"s": sub}).scalar()

    def trail(c, new):
        audit_in(c, Principal(f"cli:{by}", None), "member.blocked", "user", sub, {"new": bool(new)}, None)
    return moderation.block_account(sub, email, "operator.manual", None, f"operator:cli:{by}", None, trail)


def unblock(sub: str, by: str) -> None:
    """Lift both blocks of one person: the account blacklist (Postgres) and the session block (Valkey), both or neither.
    Raises after the lift if the same address is still blocked under another id: refusing the lift instead would leave two
    such accounts holding each other blocked."""
    from . import session
    with system_engine().connect() as c:
        live = c.execute(text("select id, email from platform.account_blocks where user_sub = :s and lifted_at is null"), {"s": sub}).one_or_none()
        bid = live and live.id
        emails = list(c.execute(text("select distinct email from platform.memberships where user_sub = :s"), {"s": sub}).scalars())
        if live and live.email:  # someone who left every workspace: only the block still knows the address
            emails.append(live.email)
    with engine.begin() as c:
        if bid is not None:
            c.execute(text("select platform.account_unblock(:i, :b)"), {"i": bid, "b": f"cli:{by}"})
            audit_in(c, Principal(f"cli:{by}", None), "member.unblocked", "user", sub, {"block_id": bid}, None)
        others = c.execute(text("select user_sub from platform.account_blocks_list() where lifted_at is null and user_sub <> :s "
                                "and lower(email) = any(select lower(x) from unnest(cast(:e as text[])) x)"),
                           {"s": sub, "e": emails}).scalars().all()
        if not session.unblock(sub) and bid is None:  # last: a Valkey failure rolls the lift back
            raise UdcpError("VAL.NOT_FOUND", f"no live block for {sub}")
    if others:
        raise UdcpError("AUTH.ACCOUNT_BLOCKED", f"this block is lifted, but sign-in stays refused: the same address is "
                                                f"blocked under {', '.join(others)}")


def today() -> list[str]:
    """Counts only, never an address: safe to paste into a chat."""
    with system_engine().connect() as c:
        n = c.execute(text("""select
              (select count(*) from platform.tenants where created_at > now() - interval '1 day') as workspaces,
              (select count(*) from (select user_sub from platform.consents where doc = 'terms' group by user_sub
                 having min(accepted_at) > now() - interval '1 day') x) as people,
              (select count(*) from platform.waitlist) as waitlist,
              (select count(*) from platform.waitlist where created_at > now() - interval '1 day') as waitlist_new""")).one()
        lines = [f"new workspaces     {n.workspaces}", f"new people         {n.people} (first terms consent)",
                 f"waitlist           {n.waitlist} (+{n.waitlist_new} today)"]
        runs = c.execute(text("""select state, count(*) from platform.jobs where created_at > now() - interval '1 day'
            group by state order by state""")).all()
        lines.append("runs               " + (", ".join(f"{st} {n}" for st, n in runs) or "none"))
        fails = c.execute(text("""select kind, count(*) from platform.jobs where state = 'FAILED'
            and updated_at > now() - interval '1 day' group by kind order by kind""")).all()
        lines.append(f"failures           {sum(n for _, n in fails)}" + "".join(f", {k} {n}" for k, n in fails))
    try:
        from .config import OPTIONAL_MAIL_PER_DAY
        from .ratelimit import _client
        kv, day = _client(), int(time.time() // 86_400)
        sent = [int(kv.get(k) or 0) for k in kv.scan_iter(f"t:*:rl:mail:optional:{day}")]
        lines.append(f"optional mail      {sum(min(n, OPTIONAL_MAIL_PER_DAY) for n in sent)} "
                     f"({sum(n >= OPTIONAL_MAIL_PER_DAY for n in sent)} workspaces at the {OPTIONAL_MAIL_PER_DAY}/day cap)")
        for key, name in (("udcp:backup:last_ok", "backup"), ("udcp:backup:restore_ok", "restore-check")):
            t = kv.get(key)
            lines.append(f"{name:<18} " + (f"{(time.time() - float(t)) / 3600:.1f} h ago" if t else "no record"))
    except Exception as e:  # Valkey down: the DB counts above still help
        lines.append(f"valkey             unreadable ({type(e).__name__})")
    from . import freetier
    lines += [f"{n:<18} {100 * used / cap:5.1f}% of the free plan" for n, (used, cap) in freetier.usage().items()]
    return lines


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m udcp.admin")
    ap.add_argument("--by", default=getpass.getuser(), help="operator name for the audit trail")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    sub.add_parser("usage")
    sub.add_parser("waitlist")
    sub.add_parser("today")
    p = sub.add_parser("allow", help="invite-only sign-up allowlist (UDCP_SIGNUP=invite)")
    p.add_argument("action", choices=["add", "remove", "list"])
    p.add_argument("entry", nargs="?", help="email, or a Google Workspace domain")
    for name in ("suspend", "resume"):
        p = sub.add_parser(name)
        p.add_argument("slug")
        p.add_argument("--reason", required=True)
    p = sub.add_parser("credit")
    p.add_argument("action", choices=["adjust"])
    p.add_argument("slug")
    p.add_argument("amount", type=int)
    p.add_argument("reason")
    p = sub.add_parser("refund")
    p.add_argument("order_id")
    p.add_argument("--amount", type=int)
    p.add_argument("--reason", default="운영자 환불")
    for name, what in (("block", "refuse new sign-ins and end every session of one person now"),
                       ("unblock", "allow that person to sign in again")):
        p = sub.add_parser(name, help=f"{what} (sub, e.g. google:123)")
        p.add_argument("sub")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "list":
            for r in list_tenants():
                print(f"{r['slug']:<44} {r['state']:<19} members={r['members']} credits={r['credits']} "
                      f"ai_messages={r['ai_messages']} bytes={r['bytes']}")
        elif a.cmd == "usage":
            from . import freetier
            print(f"guard {'on' if freetier.on() else 'OFF (UDCP_FREE_TIER_GUARD != on: nothing is refused)'}")
            for name, (used, cap) in freetier.usage().items():
                print(f"{name:<18} {used:>15,} / {cap:>15,}  {100 * used / cap:5.1f}%")
        elif a.cmd == "allow":
            for e in allow(a.action, a.entry, a.by):
                print(e)
        elif a.cmd == "waitlist":
            for r in waitlist():
                print(f"{r['created_at']:%Y-%m-%d %H:%M}  {r['email']}")
        elif a.cmd == "today":
            print("\n".join(today()))
        elif a.cmd in ("suspend", "resume"):
            print(f"{a.slug}: {set_state(a.slug, 'SUSPENDED' if a.cmd == 'suspend' else 'ACTIVE', a.reason, a.by)}")
        elif a.cmd == "credit":
            print(f"{a.slug}: balance {adjust_credits(a.slug, a.amount, a.reason, a.by)}")
        elif a.cmd in ("block", "unblock"):
            r = block(a.sub, a.by) if a.cmd == "block" else unblock(a.sub, a.by)
            logging.getLogger("udcp.admin").warning("operator %s: %s %s", a.by, a.cmd, a.sub)
            if r and not (r["sessions_ended"] and r["cleanup_failed"] == 0):
                print(f"{a.sub}: blocked, but not finished (sessions ended: {r['sessions_ended']}, workspaces not cleaned "
                      f"up: {r['cleanup_failed']}). Run it again.", file=sys.stderr)
                return 1
            print(f"{a.sub}: {'blocked, every session ended' if r else 'unblocked'}")
        else:
            out = refund(a.order_id, a.amount, a.reason, a.by)
            print(f"{a.order_id}: {out}")
            return 2 if out["state"] == "SKIPPED" else 0
    except UdcpError as e:
        print(f"{e.code}: {e.entry['ko']} ({e.detail})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

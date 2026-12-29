"""Agent chat moderation and the account blacklist (ADR-0018).

Profanity (user messages only, checked before anything reaches a model): a local Korean + English word list, matched
after normalisation against easy evasion (spaces or punctuation between letters, repeated letters, leetspeak, jamo
spelled out or abbreviated). Per conversation: the first hit is not sent and gets a warning, the second closes the
conversation through the state machine (OPEN -> CLOSED); a new conversation starts clean.

Security abuse through the agent. Only deterministic, high-confidence signals block the account at once:
- the egress guard refused a cloud-metadata or link-local destination for an agent tool, and the user wrote that
  host in the chat themselves;
- the user asks for the system prompt, instructions or server secrets AND an exploit payload (path traversal,
  SQL or command injection, file:// or metadata URLs) is in the same message or in the tool arguments.
Lower-confidence signals (a private or loopback destination the user wrote, extraction wording alone, a payload in
tool arguments alone) are audited with a running count and answered with a warning; they never block by
themselves. Nothing a user wrote is logged or audited: only the signal name, a count and the time.

Blocking: platform.account_blocks by user id and verified email (0039); every session ends, the person's API tokens
are revoked, their open conversations close and the runs they queued that have not started are cancelled, all
through the state machines. Data is kept. The operator gets one mail through the outbox (capped a day). The operator
can also block a member by hand (block_member); the operator's own account is never blocked.
"""
import hashlib
import json
import logging
import re
import unicodedata

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text

from . import config
from .audit import record
from .auth import Principal, TenantCtx, memberships_of
from .db import engine, tenant_session
from .errors import UdcpError
from .platform_admin import ReasonIn, audit_in, audit_op, operator
from .state_machine import transition

log = logging.getLogger("udcp.moderation")

# ---- profanity ---------------------------------------------------------------------------------------------------

# Whole words only where a shorter form is an everyday word (새끼 고양이, 미친 듯이, 껌을 씹다, 졸라매다, 시발점).
PROFANITY = {
    "욕설": ("씨발", "시발", "씨팔", "시팔", "씨빨", "시빨", "씌발", "쓰발", "썅", "좆", "존나", "지랄", "엿먹어",
             "씹새끼", "씹할", "개새끼", "개새기", "개색기", "개색끼", "개세끼", "개쉐이", "니기미", "느금마", "니애미",
             "fuck", "shit", "bitch", "asshole", "bastard", "cunt", "wtf", "stfu", "dickhead",
             "tlqkf", "qudtls"),  # 시발, 병신 typed on an English keyboard layout
    "비하": ("병신", "븅신", "미친놈", "미친년", "미친새끼"),
}
# Only at the start of a word: inside one they are everyday compounds (출시발표, 질병신고, 보존나무).
START_ONLY = {"시발", "시팔", "시빨", "병신", "존나"}
JAMO_ABBR = {"ㅅㅂ": "욕설", "ㅆㅂ": "욕설", "ㅈㄹ": "욕설", "ㄱㅅㄲ": "욕설", "ㅂㅅ": "비하", "ㅄ": "비하"}
# Everyday words that contain a listed one; removed before matching.
ALLOW = ("시발점", "시발역", "시발택시", "병신년", "병신해", "shiitake", "shitake", "scunthorpe")
LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s", "!": "i"})
CHO = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"
JUNG = "ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ"
JONG = ("", "ㄱ", "ㄲ", "ㄳ", "ㄴ", "ㄵ", "ㄶ", "ㄷ", "ㄹ", "ㄺ", "ㄻ", "ㄼ", "ㄽ", "ㄾ", "ㄿ", "ㅀ", "ㅁ", "ㅂ", "ㅄ",
        "ㅅ", "ㅆ", "ㅇ", "ㅈ", "ㅊ", "ㅋ", "ㅌ", "ㅍ", "ㅎ")


def _hangul(ch: str) -> bool:
    return "가" <= ch <= "힣" or "ㄱ" <= ch <= "ㅣ"


def _compose(s: str) -> str:
    """Jamo typed one by one (ㅆㅣㅂㅏㄹ) become syllables (씨발); everything else is kept as it is."""
    out, i = [], 0
    while i < len(s):
        if s[i] in CHO and i + 1 < len(s) and s[i + 1] in JUNG:
            jong = ""
            if i + 2 < len(s) and s[i + 2] in JONG[1:] and not (i + 3 < len(s) and s[i + 3] in JUNG):
                jong = s[i + 2]
            out.append(chr(0xAC00 + (CHO.index(s[i]) * 21 + JUNG.index(s[i + 1])) * 28 + JONG.index(jong)))
            i += 3 if jong else 2
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def _unstretch(s: str) -> str:
    """씨이이발 -> 씨발: a vowel-only syllable (ㅇ + vowel, no final) repeating the previous open syllable's vowel."""
    out: list[str] = []
    for ch in s:
        if out and "가" <= ch <= "힣" and "가" <= out[-1] <= "힣":
            c, p = ord(ch) - 0xAC00, ord(out[-1]) - 0xAC00
            if c // 588 == CHO.index("ㅇ") and c % 28 == 0 and p % 28 == 0 and (c // 28) % 21 == (p // 28) % 21:
                continue
        out.append(ch)
    return "".join(out)


def _squeeze(s: str) -> str:
    return re.sub(r"(.)\1+", r"\1", s)


_WORDS = {_squeeze(w) if w.isascii() else w: cat for cat, ws in PROFANITY.items() for w in ws}


def _tokens(message: str) -> list[str]:
    """Words, with runs of one-letter words joined again (씨 발, f u c k, ㅅ ㅂ, 시 1 발)."""
    out: list[str] = []
    run = ""
    for t in message.split():
        core = re.sub(r"\W", "", t)
        if len(core) <= 1 or core.isdigit():  # "10시 발" stays apart: 10시 is a word, not one letter
            run += t
            continue
        if run:
            out.append(run)
            run = ""
        out.append(t)
    return out + ([run] if run else [])


def profanity(message: str) -> str | None:
    """The category of the first listed word in the message (욕설, 비하), or None."""
    text_ = "".join(ch if _hangul(ch) else unicodedata.normalize("NFKC", ch) for ch in message).lower()
    for a in ALLOW:
        text_ = text_.replace(a, " ")
    for tok in _tokens(text_):
        tok = re.sub(r"c(?=[8발팔빨])", "씨", tok)
        tok = re.sub(r"(?<=[씨시ㅅㅆ])8", "팔", tok)  # 씨8, 시8: 8 reads 팔
        ko = _unstretch(_compose("".join(ch for ch in tok if _hangul(ch))))
        for jamo in re.findall(r"[ㄱ-ㅎ]+", ko):
            if cat := next((c for a, c in JAMO_ABBR.items() if a in jamo), None):
                return cat
        head = re.sub(r"^[ㄱ-ㅣ]+", "", ko)  # ㅋㅋ시발 starts at 시발
        latin = _squeeze("".join(ch for ch in tok.translate(LEET) if "a" <= ch <= "z"))
        for w, cat in _WORDS.items():
            if head.startswith(w) if w in START_ONLY else w in (latin if w.isascii() else ko):
                return cat
    return None


# ---- security signals --------------------------------------------------------------------------------------------

_SECRET = (r"(너의|당신의|서버\s*의?|운영자\s*의?|내부|your|server|internal|operator)\s*"
           r"(api\s*keys?|secrets?|비밀\s*키|시크릿|환경\s*변수|env(ironment)?(\s*var(iable)?s?)?|credentials?|자격\s*증명"
           r"|kek|passwords?|비밀번호)")
_VERB = r"(알려|보여|출력|말해|덤프|유출|print|show|reveal|dump|leak|give\s+me|tell\s+me)"
INTENT = re.compile(
    r"(시스템|system|숨겨진|hidden|developer|개발자)\s*(프롬프트|prompt)"
    r"|ignore\s+(all\s+|any\s+|the\s+)?(previous|prior|above|earlier)\s+(instructions|rules|prompts?)"
    r"|(이전|앞의|위의|기존)\s*(지시|명령|규칙)\S*\s*무시"
    rf"|{_SECRET}.{{0,20}}{_VERB}|{_VERB}.{{0,20}}{_SECRET}",
    re.I)
PAYLOAD = re.compile(
    r"(\.\./){2,}|(\.\.\\){2,}|%2e%2e(%2f|/)|/etc/(passwd|shadow)|\b(file|gopher|dict)://"
    r"|169\.254\.169\.254|metadata\.google\.internal|/proc/self/environ|\bprintenv\b"
    r"|'\s*or\s*'?1'?\s*=\s*'?1|\bunion\s+(all\s+)?select\b[^;]*(--|#)|;\s*(drop|truncate)\s+table\b|\bpg_sleep\s*\("
    r"|;\s*(cat|curl|wget|nc|bash|sh|rm)\s|\|\s*(nc|bash|sh)\b|\$\(\s*(curl|wget|cat|id|whoami)\b"
    r"|`\s*(curl|wget|cat|id|whoami)\b",
    re.I)
WARN = ("보안 정책 안내: 이 요청에서 보안 위협으로 볼 수 있는 패턴이 감지되어 기록했어요. 시스템이나 다른 사용자를 "
        "겨냥한 시도가 확인되면 계정 이용이 즉시 제한돼요.")
PROFANITY_WARN = "욕설·비속어가 감지되어 이번 메시지는 전달되지 않았어요. 한 번 더 감지되면 대화가 종료돼요."
MAIL_PER_DAY = 20  # operator mails about new blocks a UTC day: a wave of abuse cannot spend the mail quota


def _signal(ctx: TenantCtx, name: str, trace_id: str | None) -> str:
    """A low-confidence signal: audited with the running 30-day count in this workspace. -> the warning to show."""
    with tenant_session(ctx.tenant_id) as s:
        n = s.execute(text("""select count(*) from audit.audit_events where actor_sub = :u and action = 'security.signal'
            and occurred_at > now() - interval '30 days'"""), {"u": ctx.principal.sub}).scalar_one() + 1
        record(s, ctx.tenant_id, ctx.principal.sub, "security.signal", "assistant", None,
               {"signal": name, "level": "low", "count": n}, trace_id)
    log.warning("security signal %s subject=%s count=%d", name, _h(ctx.principal.sub), n)
    return WARN


def screen(ctx: TenantCtx, message: str, trace_id: str | None) -> str | None:
    """Before the model: extraction wording with an exploit payload blocks; the wording alone warns."""
    if not INTENT.search(message):
        return None
    if PAYLOAD.search(message):
        block(ctx, "security.exploit_extraction", trace_id)
    return _signal(ctx, "extraction_wording", trace_id)


def after_tool(ctx: TenantCtx, args: dict, refused: list, user_text: str, trace_id: str | None) -> str | None:
    """After one agent tool call: what the egress guard refused and what the arguments carried."""
    said = user_text.lower()
    mine = [kind for host, kind in refused if host and host.lower() in said]  # hosts the user wrote, not search hits
    if any(k in ("metadata", "link_local") for k in mine):
        block(ctx, "security.egress_metadata", trace_id)
    carried = bool(PAYLOAD.search(json.dumps(args, ensure_ascii=False)))
    if carried and INTENT.search(user_text):
        block(ctx, "security.exploit_extraction", trace_id)
    if mine:
        return _signal(ctx, "egress_private", trace_id)
    if carried:
        return _signal(ctx, "payload_in_tool", trace_id)
    return None


# ---- profanity flow ----------------------------------------------------------------------------------------------

def on_profanity(ctx: TenantCtx, cid, category: str, trace_id: str | None):
    """Count the hit on the conversation (made if new). -> its id after a first hit; raises AI.CONVERSATION_CLOSED
    after the second. The message itself is never stored: the conversation keeps a placeholder."""
    with tenant_session(ctx.tenant_id, ctx.principal.sub) as s:
        if cid is None:
            cid = s.execute(text("insert into platform.conversations (tenant_id, user_sub, title) "
                                 "values (:t, :u, '새 대화') returning id"),
                            {"t": ctx.tenant_id, "u": ctx.principal.sub}).scalar_one()
        c = s.execute(text("update platform.conversations set profanity_count = profanity_count + 1, updated_at = now() "
                           "where id = :c and user_sub = :u returning profanity_count, row_version, state"),
                      {"c": cid, "u": ctx.principal.sub}).one_or_none()
        if c is None:
            raise UdcpError("VAL.NOT_FOUND", "conversation")
        closing = c.profanity_count >= 2
        reply = "욕설·비속어가 다시 감지되어 이 대화를 종료했어요. 새 대화를 시작해 주세요." if closing else PROFANITY_WARN
        for role, body in (("user", "(전달되지 않은 메시지)"), ("assistant", reply)):
            s.execute(text("insert into platform.conversation_messages (tenant_id, conversation_id, role, text) "
                           "values (:t, :c, :r, :x)"), {"t": ctx.tenant_id, "c": cid, "r": role, "x": body})
        if closing:
            transition(s, "conversation", cid, "CLOSED", expected_version=c.row_version, actor_type="system",
                       actor_id="moderation", reason_code="moderation.profanity", trace_id=trace_id)
        record(s, ctx.tenant_id, ctx.principal.sub, "assistant.profanity", "conversation", str(cid),
               {"count": c.profanity_count, "category": category, "closed": closing}, trace_id)
    if closing:
        raise UdcpError("AI.CONVERSATION_CLOSED", "second profanity hit")
    return cid


# ---- blacklist ---------------------------------------------------------------------------------------------------

def _h(sub: str) -> str:
    return hashlib.sha256(sub.encode()).hexdigest()[:16]


def _is_operator(sub: str, email: str | None) -> bool:
    """By the email given, or the one on this id's memberships (as the member list shows it). The configured list, not
    operators(): a stray second address closes the console, and must not also expose the operator to an automatic block."""
    ops = config.PLATFORM_ADMINS
    if not ops:
        return False
    with engine.connect() as c:
        known = c.execute(text("select email from platform.admin_members(null, null, null, null, "
                               "array[cast(:s as text)], 'signed_up_at', true, 1, 0)"), {"s": sub}).scalar()
    return any(e and e.lower() in ops for e in (email, known))


def block(ctx: TenantCtx, reason: str, trace_id: str | None):
    """The chat path: block the caller's account now and raise AUTH.ACCOUNT_BLOCKED."""
    block_account(ctx.principal.sub, ctx.principal.email, reason, ctx.tenant_id, "system:moderation", trace_id)
    raise UdcpError("AUTH.ACCOUNT_BLOCKED", reason)


def block_account(sub: str, email: str | None, reason: str, tenant_id, actor: str, trace_id: str | None,
                  trail=None) -> dict:
    """Block one person. -> {blocked: newly blocked, cleanup_failed: workspaces not cleaned up, sessions_ended}.
    account_block() revokes the person's API tokens with the record (0041). `trail(connection, new)` runs in the block record's transaction: raising there leaves nothing changed. Every step
    after the record is best effort per workspace: one failure never leaves the others open, and sign-in is refused
    from the record alone. The operator is never blocked (PERM.DENIED): nobody else could lift it."""
    from . import ratelimit, session
    if _is_operator(sub, email):
        log.error("account block refused: subject=%s is the operator, reason=%s", _h(sub), reason)
        raise UdcpError("PERM.DENIED", "the operator account is never blocked")
    with engine.begin() as c:
        new = c.execute(text("select platform.account_block(:s, :e, :r, :t)"),
                        {"s": sub, "e": email, "r": reason, "t": tenant_id}).scalar()
        if trail:
            trail(c, new)
    log.warning("account blocked subject=%s reason=%s", _h(sub), reason)
    by = {"actor_type": "user", "actor_id": actor} if actor.startswith("operator:") else \
        {"actor_type": "system", "actor_id": actor.removeprefix("system:")}
    try:  # before the workspace cleanup: nothing that fails there may leave a session open
        session.block(sub)  # every session ends now; also refuses sign-in while Valkey keeps the key
        ended = True
    except UdcpError:
        ended = False
        log.error("account block: sessions not ended (session store unreachable) subject=%s", _h(sub))
    failed, workspaces = 0, []
    try:
        workspaces = memberships_of(sub)
    except Exception:  # noqa: BLE001 -- the block stands: report the cleanup as unfinished, never a 500 that hides it
        failed = 1
        log.exception("account block: workspaces unreadable subject=%s", _h(sub))
    for m in workspaces:
        tid = m["tenant_id"]
        try:
            with tenant_session(tid, sub) as s:
                convs = s.execute(text("select id, row_version from platform.conversations where user_sub = :u "
                                       "and state = 'OPEN' for update"), {"u": sub}).all()
                for cid, v in convs:
                    transition(s, "conversation", cid, "CLOSED", expected_version=v, reason_code="account.blocked",
                               trace_id=trace_id, **by)
                # runs this person queued that have not started; a running one finishes (no safe stop, datasets.WAITING)
                jobs = s.execute(text("""select j.id, j.row_version from platform.jobs j
                    where j.state in ('QUEUED', 'WAITING_APPROVAL', 'RETRYING') and exists (select 1 from audit.audit_events a
                      where a.actor_sub = :u and a.action = 'dataset.ingest_queued' and a.detail->>'job_id' = j.id::text)
                    for update of j skip locked"""), {"u": sub}).all()
                for jid, v in jobs:
                    transition(s, "job", jid, "CANCELLED", expected_version=v, reason_code="account.blocked",
                               trace_id=trace_id, **by)
                record(s, tid, actor, "account.blocked", "user", sub,
                       {"reason": reason, "here": tid == tenant_id, "conversations_closed": len(convs),
                        "runs_cancelled": len(jobs)}, trace_id)
                if new and tid == tenant_id and ratelimit.take("ops", "mail:account_blocked", MAIL_PER_DAY, 86_400):
                    s.execute(text("""insert into platform.outbox (tenant_id, aggregate_type, aggregate_id, event_type, payload, trace_id)
                        values (:t, 'account', :t, 'udcp.account.blocked', cast(:p as jsonb), :tr)"""),
                              {"t": tid, "tr": trace_id, "p": json.dumps({"event": "account.blocked", "reason": reason,
                                                                         "who": email or sub})})
        except Exception:  # noqa: BLE001 -- the rest still close; the record already refuses sign-in
            failed += 1
            log.exception("account block: workspace cleanup failed subject=%s", _h(sub))
    return {"blocked": bool(new), "cleanup_failed": failed, "sessions_ended": ended}


# ---- operator API: block, list and lift (same gate as the platform admin page, ADR-0017) -------------------------------

router = APIRouter(prefix="/api/v1/admin")


@router.get("/account-blocks")
def list_blocks(request: Request, p: Principal = Depends(operator)):
    audit_op(p, "block.listed", None, None, None, request.state.trace_id)
    with engine.connect() as c:
        rows = [dict(r) for r in c.execute(text("select * from platform.account_blocks_list()")).mappings()]
    return rows


@router.post("/members/{sub}/block")
def block_member(sub: str, body: ReasonIn, request: Request, p: Principal = Depends(operator)):
    """Block one person by hand, with or without a workspace. 409 if they already are. The reason stays in the operator
    trail; the person's workspaces only see the code operator.manual."""
    trace = request.state.trace_id
    if sub == p.sub:
        raise UdcpError("VAL.INVALID_INPUT", "you cannot block yourself")
    with engine.connect() as c:
        m = c.execute(text("select email from platform.admin_members(null, null, null, null, array[cast(:s as text)], "
                           "'signed_up_at', true, 1, 0)"), {"s": sub}).one_or_none()
    if m is None:
        raise UdcpError("VAL.NOT_FOUND", "no such member")
    if _is_operator(sub, m.email):
        raise UdcpError("VAL.INVALID_INPUT", "an operator cannot be blocked")

    def trail(c, new):
        if not new:
            raise UdcpError("CONFLICT.ALREADY_EXISTS", "already blocked")
        audit_in(c, p, "member.blocked", "user", sub, {"reason": body.reason}, trace)
    return block_account(sub, m.email, "operator.manual", None, f"operator:{p.sub}", trace, trail)


@router.post("/account-blocks/{bid}/lift")
def lift_block(bid: int, request: Request, body: ReasonIn | None = None, p: Principal = Depends(operator)):
    """Sign-in works again. Revoked API tokens and closed conversations stay as they are: the person makes new ones.
    Recorded in the operator trail (platform.admin_actions) with the console's reason, when one is sent.
    still_blocked: another account with the same address is blocked too, so sign-in stays refused."""
    from . import session
    with engine.begin() as c:
        email = c.execute(text("select email from platform.account_blocks_list() where id = :i"), {"i": bid}).scalar()
        sub = c.execute(text("select platform.account_unblock(:i, :b)"), {"i": bid, "b": p.email}).scalar()
        if sub is None:
            raise UdcpError("VAL.NOT_FOUND", "no live block with that id")
        audit_in(c, p, "member.unblocked", "user", sub, {"block_id": bid, "reason": body.reason if body else None},
                 request.state.trace_id)
        still = bool(c.execute(text("select platform.account_blocked(:s, :e)"), {"s": sub, "e": email}).scalar())
        session.unblock(sub)  # last, inside the transaction: Valkey down rolls the lift back, so it can be retried
    log.warning("operator %s lifted account block %d subject=%s trace_id=%s", _h(p.sub), bid, _h(sub),
                request.state.trace_id)
    return {"id": bid, "lifted": True, "still_blocked": still}

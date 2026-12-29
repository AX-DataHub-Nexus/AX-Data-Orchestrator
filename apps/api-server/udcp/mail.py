"""Outbound email: plain text + HTML, over SMTP or the Brevo HTTPS API (MAIL_TRANSPORT). Every delivery failure
becomes NET.MAIL_FAILED with only the exception type as detail. Invitation links carry the token in the URL fragment
(#) so it never reaches server logs."""
import json
import logging
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import getaddresses, parseaddr
from html import escape

import httpx

from .config import (APP_ENV, BREVO_API_KEY, CONSOLE_URL, MAIL_FROM, MAIL_TRANSPORT, SMTP_HOST, SMTP_PASSWORD, SMTP_PORT,
                     SMTP_STARTTLS, SMTP_USER)
from .errors import UdcpError
from .ratelimit import _client

log = logging.getLogger("udcp.mail")
BREVO_URL = "https://api.brevo.com/v3/smtp/email"  # a fixed platform host, like billing's TOSS_API; freetier counts it
if APP_ENV == "production" and MAIL_TRANSPORT == "smtp":
    log.warning("MAIL_TRANSPORT=smtp in production: Render free blocks outbound 587, set MAIL_TRANSPORT=brevo (ADR-0016)")
ROLE_KO = {"owner": "소유자", "admin": "관리자", "editor": "편집자", "viewer": "뷰어"}  # = console lib/ui.tsx ROLE_KO


_FONT = "-apple-system,BlinkMacSystemFont,'Pretendard','Apple SD Gothic Neo','Malgun Gothic','Segoe UI',sans-serif"


# Light is inline (every client); dark swaps colours and the logo where the client honours prefers-color-scheme
# (Apple Mail, iOS, Outlook.com via [data-ogsc]); Gmail ignores it and may invert on its own.
_DARK_CSS = (":root{color-scheme:light dark;supported-color-schemes:light dark}"
             ".dk{display:none!important;max-height:0;overflow:hidden;mso-hide:all}"
             "@media (prefers-color-scheme:dark){.bg{background:#101418!important}.card{background:#1b2028!important}"
             ".ink{color:#f2f4f6!important}.body{color:#c5ccd3!important}.sub{color:#8b95a1!important}"
             ".lnk{color:#7aa7ff!important}.lt{display:none!important}.dk{display:block!important;max-height:none!important}}"
             "[data-ogsc] .lt{display:none!important}[data-ogsc] .dk{display:block!important;max-height:none!important}"
             "[data-ogsc] .ink{color:#f2f4f6!important}[data-ogsc] .body{color:#c5ccd3!important}")


def _html(title: str, text: str, link: str | None = None, link_label: str = "열기") -> str:
    """The HTML part: every value escaped, inline styles and tables (mail clients), no tracking. The only images are
    the two static wordmarks served by the console (light and dark). Colours are the console tokens (index.css)."""
    paras = "".join(f'<p class="body" style="margin:0 0 14px;font-size:15px;line-height:1.7;color:#4e5968">'
                    f'{escape(p).replace(chr(10), "<br>")}</p>' for p in text.strip().split("\n\n") if p.strip())
    button = ""
    if link:
        href = escape(link, quote=True)
        button = (f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:28px 0 8px"><tr>'
                  f'<td style="border-radius:12px;background:#2a6de6"><a href="{href}" style="display:inline-block;padding:14px 24px;'
                  f'font-size:15px;font-weight:700;color:#ffffff;text-decoration:none;border-radius:12px">{escape(link_label)}</a></td>'
                  f'</tr></table><p class="sub" style="margin:16px 0 0;font-size:12px;line-height:1.6;color:#646e7b;word-break:break-all">'
                  f'버튼이 열리지 않으면 이 주소를 복사해 브라우저에 붙여 넣으세요.<br>'
                  f'<span class="lnk" style="color:#1d5fd6">{href}</span></p>')
    t = escape(title)
    logo = escape(f"{CONSOLE_URL}/brand/mail/nexus-lockup", quote=True)
    img = 'width="104" height="32" alt="Nexus" style="display:block;border:0;outline:none;width:104px;height:32px"'
    return (f'<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta name="color-scheme" content="light dark"><meta name="supported-color-schemes" content="light dark">'
            f'<title>{t}</title><style>{_DARK_CSS}</style></head>'
            f'<body class="bg" style="margin:0;padding:0;background:#f2f4f6;font-family:{_FONT};-webkit-text-size-adjust:100%">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" class="bg" style="background:#f2f4f6"><tr>'
            f'<td align="center" style="padding:40px 16px">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:520px">'
            f'<tr><td style="padding:0 4px 18px"><img class="lt" src="{logo}.png" {img}>'
            f'<div class="dk" style="display:none;max-height:0;overflow:hidden;mso-hide:all"><img src="{logo}-inverse.png" {img}></div></td></tr>'
            f'<tr><td role="article" aria-label="{t}" class="card" style="background:#ffffff;border-radius:20px;padding:36px 32px">'
            f'<h1 class="ink" style="margin:0 0 18px;font-size:22px;line-height:1.4;font-weight:700;letter-spacing:-0.02em;color:#191f28">{t}</h1>'
            f'{paras}{button}</td></tr>'
            f'<tr><td class="sub" style="padding:20px 8px 0;font-size:12px;line-height:1.6;color:#8b95a1">이 메일은 Nexus 계정 알림으로 발송됐어요. '
            f'회신하면 확인되지 않아요.</td></tr>'
            f'</table></td></tr></table></body></html>')


def _message(to: str, subject: str, text: str, html: str, bcc: list[str] | None = None) -> EmailMessage:
    msg = EmailMessage()
    # names typed by users end up in the subject: one line, so a newline cannot fail or forge a header
    msg["From"], msg["To"], msg["Subject"] = MAIL_FROM, to, " ".join(subject.split())
    if bcc:
        msg["Bcc"] = ", ".join(bcc)
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    return msg


def invitation(to: str, workspace: str, inviter: str | None, role: str, token: str) -> EmailMessage:
    link = f"{CONSOLE_URL}/invite#token={token}"
    who, role_ko = inviter or "관리자", ROLE_KO.get(role, role)
    title = f"'{workspace}' 워크스페이스에 초대되었습니다"
    body = (f"{who}님이 '{workspace}' 워크스페이스에 {role_ko} 역할로 초대했습니다.\n\n"
            f"아래 링크를 열고 이 이메일 주소({to})의 Google 계정으로 로그인하면 참여됩니다.\n\n"
            "링크는 7일 동안 유효하며 한 번만 쓸 수 있습니다. 요청한 적이 없다면 이 메일을 무시하세요.")
    return _message(to, f"[Nexus] {title}", f"{body}\n\n{link}\n", _html(title, body, link, "초대 수락하기"))


def send_invitation(to: str, workspace: str, inviter: str | None, role: str, token: str) -> None:
    # shortcut: synchronous inside the request so a failure rolls the invitation back; move to the outbox if mail gets slow.
    _deliver(invitation(to, workspace, inviter, role, token), "invitation")


def send(to: list[str], subject: str, body: str) -> None:
    """Mail to several people (udcp.notify). Recipients go in Bcc: no member sees another's address."""
    title = " ".join(subject.split()).removeprefix("[Nexus] ")
    # notify writes the console link on a line of its own (last, or before a closing note): that line becomes the button
    lines = body.strip().split("\n")
    i = next((n for n, ln in enumerate(lines) if ln.strip().startswith(CONSOLE_URL + "/") and " " not in ln.strip()), None)
    link = lines.pop(i).strip() if i is not None else None
    _deliver(_message(MAIL_FROM, subject, body, _html(title, "\n".join(lines), link, "Nexus에서 열기"), bcc=to))


def _deliver(msg: EmailMessage, kind: str = "notice") -> None:
    try:
        _brevo(msg) if MAIL_TRANSPORT == "brevo" else _smtp(msg)
    except (OSError, UnicodeError, httpx.HTTPError) as e:  # SMTPException is an OSError; no host or address leaks
        reason = f"{MAIL_TRANSPORT}: {type(e).__name__}"
        count_failed(reason)
        raise UdcpError("NET.MAIL_FAILED", reason) from None
    except UdcpError as e:  # a refusal by Brevo or a missing key (this module's own words), or another module's code only
        count_failed(e.detail if e.code == "NET.MAIL_FAILED" else e.code)
        raise
    count_sent(sum(1 for _, a in getaddresses([msg["To"] or "", msg["Bcc"] or ""]) if a), kind)  # Brevo counts To and Bcc


RECENT = "udcp:mail:recent"


def count_sent(n: int, kind: str = "notice") -> None:
    """Recipients sent this UTC day (Brevo free: 300 a day) and by kind, plus the last 50 sends (time, kind, recipient
    count; never addresses or bodies), for the operator console. Kept 15 days. Best-effort: never fails a mail."""
    day = int(time.time() // 86_400)
    key, kinds = f"udcp:mail:sent:{day}", f"udcp:mail:kind:{day}"
    entry = json.dumps({"at": time.time(), "kind": kind, "n": n})
    try:
        _client().pipeline().incrby(key, n).expire(key, 15 * 86_400).hincrby(kinds, kind, n).expire(kinds, 15 * 86_400) \
            .lpush(RECENT, entry).ltrim(RECENT, 0, 49).execute()
    except Exception as e:  # noqa: BLE001
        log.warning("mail counter unavailable (%s)", type(e).__name__)


LAST_FAILURE = "udcp:mail:last_failure"


def count_failed(reason: str) -> None:
    """Mails that failed this UTC day and the last reason ("brevo HTTP 401", never an address), for the operator
    console. Kept 15 days. Best-effort: the caller still gets the mail's own error."""
    log.warning("mail delivery failed: %s", reason)
    key = f"udcp:mail:failed:{int(time.time() // 86_400)}"
    try:
        _client().pipeline().incr(key).expire(key, 15 * 86_400) \
            .set(LAST_FAILURE, json.dumps({"at": time.time(), "reason": reason}), ex=15 * 86_400).execute()
    except Exception as e:  # noqa: BLE001
        log.warning("mail counter unavailable (%s)", type(e).__name__)


def _smtp(msg: EmailMessage) -> None:
    if SMTP_USER and not SMTP_STARTTLS:
        raise smtplib.SMTPException("SMTP login needs SMTP_STARTTLS=1")  # never a password in plain text
    with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=10) as s:
        if SMTP_STARTTLS:
            s.starttls(context=ssl.create_default_context())
        if SMTP_USER:
            s.login(SMTP_USER, SMTP_PASSWORD)
        s.send_message(msg)


def _brevo(msg: EmailMessage) -> None:
    if not BREVO_API_KEY:
        raise UdcpError("NET.MAIL_FAILED", "BREVO_API_KEY not set")
    name, sender = parseaddr(msg["From"])
    body = {"sender": {"email": sender, **({"name": name} if name else {})},
            "to": [{"email": a} for _, a in getaddresses([msg["To"]])], "subject": msg["Subject"],
            "textContent": msg.get_body(("plain",)).get_content(), "htmlContent": msg.get_body(("html",)).get_content()}
    if msg["Bcc"]:
        body["bcc"] = [{"email": a} for _, a in getaddresses([msg["Bcc"]])]
    # one try, no retries in the request: the invitation rolls back, the relay retries on its next sweep
    r = httpx.post(BREVO_URL, json=body, headers={"api-key": BREVO_API_KEY, "accept": "application/json"}, timeout=10)
    if not 200 <= r.status_code < 300:
        raise UdcpError("NET.MAIL_FAILED", f"brevo HTTP {r.status_code}")

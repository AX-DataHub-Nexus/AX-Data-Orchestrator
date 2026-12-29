"""Outbound email: plain text + HTML, over SMTP or the Brevo HTTPS API (MAIL_TRANSPORT). Every delivery failure
becomes NET.MAIL_FAILED with only the exception type as detail. Invitation links carry the token in the URL fragment
(#) so it never reaches server logs."""
import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import getaddresses, parseaddr
from html import escape

import httpx

from .config import (APP_ENV, BREVO_API_KEY, CONSOLE_URL, MAIL_FROM, MAIL_TRANSPORT, SMTP_HOST, SMTP_PASSWORD, SMTP_PORT,
                     SMTP_STARTTLS, SMTP_USER)
from .errors import UdcpError

log = logging.getLogger("udcp.mail")
BREVO_URL = "https://api.brevo.com/v3/smtp/email"  # a fixed platform host, like billing's TOSS_API; freetier counts it
if APP_ENV == "production" and MAIL_TRANSPORT == "smtp":
    log.warning("MAIL_TRANSPORT=smtp in production: Render free blocks outbound 587, set MAIL_TRANSPORT=brevo (ADR-0016)")
ROLE_KO = {"owner": "소유자", "admin": "관리자", "editor": "편집자", "viewer": "뷰어"}  # = console lib/ui.tsx ROLE_KO


def _html(title: str, text: str, link: str | None = None, link_label: str = "열기") -> str:
    """The HTML part: every value escaped, inline styles only, no images or tracking."""
    paras = "".join(f'<p style="margin:0 0 16px">{escape(p).replace(chr(10), "<br>")}</p>'
                    for p in text.strip().split("\n\n") if p.strip())
    button = ""
    if link:
        href = escape(link, quote=True)
        button = (f'<p style="margin:24px 0"><a href="{href}" style="display:inline-block;background:#1d4ed8;color:#ffffff;'
                  f'padding:12px 20px;border-radius:6px;text-decoration:none;font-weight:600">{escape(link_label)}</a></p>'
                  f'<p style="margin:0 0 16px;font-size:13px;color:#4b5563;word-break:break-all">버튼이 열리지 않으면 이 주소를 '
                  f'복사해 브라우저에 붙여 넣으세요.<br>{href}</p>')
    t = escape(title)
    return (f'<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            f'<title>{t}</title></head><body style="margin:0;padding:24px;background:#f3f4f6;color:#111827;font-family:'
            f"-apple-system,'Segoe UI','Apple SD Gothic Neo','Malgun Gothic',sans-serif;font-size:15px;line-height:1.6\">"
            f'<div role="article" aria-label="{t}" style="max-width:560px;margin:0 auto;background:#ffffff;border-radius:8px;'
            f'padding:32px"><p style="margin:0 0 8px;font-size:13px;font-weight:700;color:#4b5563">Nexus</p>'
            f'<h1 style="margin:0 0 20px;font-size:20px;line-height:1.4">{t}</h1>{paras}{button}</div></body></html>')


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
    _deliver(invitation(to, workspace, inviter, role, token))


def send(to: list[str], subject: str, body: str) -> None:
    """Mail to several people (udcp.notify). Recipients go in Bcc: no member sees another's address."""
    title = " ".join(subject.split()).removeprefix("[Nexus] ")
    _deliver(_message(MAIL_FROM, subject, body, _html(title, body), bcc=to))


def _deliver(msg: EmailMessage) -> None:
    try:
        _brevo(msg) if MAIL_TRANSPORT == "brevo" else _smtp(msg)
    except (OSError, UnicodeError, httpx.HTTPError) as e:  # SMTPException is an OSError; no host or address leaks
        log.warning("mail delivery failed via %s: %s", MAIL_TRANSPORT, type(e).__name__)
        raise UdcpError("NET.MAIL_FAILED", f"{MAIL_TRANSPORT}: {type(e).__name__}") from None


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

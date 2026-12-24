"""Outbound email. Invitation links carry the token in the URL fragment (#) so it never reaches server logs."""
import smtplib
import ssl
from email.message import EmailMessage

from .config import CONSOLE_URL, MAIL_FROM, SMTP_HOST, SMTP_PASSWORD, SMTP_PORT, SMTP_STARTTLS, SMTP_USER


def send_invitation(to: str, workspace: str, inviter: str | None, role: str, token: str) -> None:
    link = f"{CONSOLE_URL}/invite#token={token}"
    msg = EmailMessage()
    msg["From"], msg["To"] = MAIL_FROM, to
    msg["Subject"] = f"[UDCP] '{workspace}' 워크스페이스에 초대되었습니다"
    msg.set_content(
        f"{inviter or '관리자'}님이 '{workspace}' 워크스페이스에 {role} 역할로 초대했습니다.\n\n"
        f"아래 링크를 열고 이 이메일 주소({to})의 Google 계정으로 로그인하면 참여됩니다.\n{link}\n\n"
        "링크는 7일 동안 유효하며 한 번만 쓸 수 있습니다. 요청한 적이 없다면 이 메일을 무시하세요.\n")
    # shortcut: synchronous SMTP inside the request; move to the outbox + worker when the job runner lands.
    _deliver(msg)


def send(to: list[str], subject: str, body: str) -> None:
    """Plain-text mail to several people (failure notices, udcp.notify). Recipients go in Bcc: no member sees another's address."""
    msg = EmailMessage()
    # names typed by users end up in the subject: one line, so a newline cannot fail or forge a header
    msg["From"], msg["To"], msg["Bcc"], msg["Subject"] = MAIL_FROM, MAIL_FROM, ", ".join(to), " ".join(subject.split())
    msg.set_content(body)
    _deliver(msg)


def _deliver(msg: EmailMessage) -> None:
    if SMTP_USER and not SMTP_STARTTLS:
        raise smtplib.SMTPException("SMTP login needs SMTP_STARTTLS=1")  # never a password in plain text
    with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=10) as s:
        if SMTP_STARTTLS:
            s.starttls(context=ssl.create_default_context())
        if SMTP_USER:
            s.login(SMTP_USER, SMTP_PASSWORD)
        s.send_message(msg)

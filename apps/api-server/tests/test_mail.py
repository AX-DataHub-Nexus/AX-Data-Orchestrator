"""Mail content and transports without a network: HTML escaping, the Brevo API call (httpx mocked), error mapping."""
import json
import time

import httpx
import pytest

from udcp import mail
from udcp.errors import UdcpError


def test_invitation_is_multipart_branded_and_escapes_user_values():
    msg = mail.invitation("guest@example.com", '<script>x</script>"팀"', "a&b<i>@example.com", "editor", "tok_123")
    assert msg["Subject"].startswith("[Nexus] ")
    text, html = msg.get_body(("plain",)).get_content(), msg.get_body(("html",)).get_content()
    assert "편집자" in text and "#token=tok_123" in text and "7일" in text and "무시" in text
    assert "<script>" not in html and "&lt;script&gt;" in html and "a&amp;b&lt;i&gt;" in html
    logos = [f"{mail.CONSOLE_URL}/brand/mail/nexus-lockup.png", f"{mail.CONSOLE_URL}/brand/mail/nexus-lockup-inverse.png"]
    assert html.count("<img") == 2 and all(f'src="{u}"' in html for u in logos)  # only our static wordmarks, no tracking
    rest = html.replace(f"{mail.CONSOLE_URL}/invite#token=tok_123", "")
    for u in logos:
        rest = rest.replace(u, "")
    assert "http" not in rest and "prefers-color-scheme:dark" in html


def test_a_trailing_console_link_becomes_the_button_and_others_stay_text(monkeypatch):
    sent = []
    monkeypatch.setattr(mail, "_deliver", sent.append)
    mail.send(["a@example.com"], "[Nexus] 알림", f"본문이에요.\n\n{mail.CONSOLE_URL}/app/w/x/members\n")
    mail.send(["a@example.com"], "[Nexus] 알림", "본문이에요.\n\nhttps://evil.example/x\n")
    html = [m.get_body(("html",)).get_content() for m in sent]
    assert f'href="{mail.CONSOLE_URL}/app/w/x/members"' in html[0] and "Nexus에서 열기" in html[0]
    assert "href=" not in html[1] and "https://evil.example/x" in html[1]  # only our own console gets a button
    assert sent[0].get_body(("plain",)).get_content().rstrip().endswith("/app/w/x/members")  # text part unchanged


def test_a_newline_in_a_workspace_name_stays_out_of_the_headers():
    assert mail.invitation("g@example.com", "a\r\nBcc: x@example.com", None, "viewer", "t")["Subject"] == \
        "[Nexus] 'a Bcc: x@example.com' 워크스페이스에 초대되었습니다"


def test_smtp_failure_becomes_mail_failed_without_detail(monkeypatch):
    monkeypatch.setattr(mail, "SMTP_HOST", "127.0.0.1")
    monkeypatch.setattr(mail, "SMTP_PORT", 1)  # nothing listens: connection refused
    with pytest.raises(UdcpError) as e:
        mail.send(["x@example.com"], "s", "b")
    assert e.value.code == "NET.MAIL_FAILED" and e.value.entry["retryable"] and "x@example.com" not in str(e.value)


@pytest.fixture
def brevo(monkeypatch):
    monkeypatch.setattr(mail, "MAIL_TRANSPORT", "brevo")
    monkeypatch.setattr(mail, "BREVO_API_KEY", "test-key")
    class Calls(list):
        response = staticmethod(lambda url: httpx.Response(201, json={"messageId": "m"}))
    calls = Calls()

    def post(url, **kw):
        calls.append((url, kw))
        return calls.response(url)
    monkeypatch.setattr(mail.httpx, "post", post)
    return calls


def test_brevo_sends_text_html_sender_and_bcc(brevo):
    mail.send(["a@example.com", "b@example.com"], "[Nexus] 제목", "본문")
    (url, kw), = brevo
    assert url == "https://api.brevo.com/v3/smtp/email" and kw["headers"]["api-key"] == "test-key" and kw["timeout"] == 10
    body = kw["json"]
    assert body["sender"]["email"] and body["subject"] == "[Nexus] 제목" and "본문" in body["textContent"]
    assert "<html" in body["htmlContent"] and [b["email"] for b in body["bcc"]] == ["a@example.com", "b@example.com"]


@pytest.mark.parametrize("fail", [lambda u: httpx.Response(401), lambda u: (_ for _ in ()).throw(httpx.ConnectError("x"))])
def test_brevo_failures_become_mail_failed(brevo, fail):
    brevo.response = fail
    with pytest.raises(UdcpError) as e:
        mail.send(["a@example.com"], "s", "b")
    assert e.value.code == "NET.MAIL_FAILED" and "test-key" not in str(e.value)


def test_a_brevo_401_is_counted_and_still_raises(brevo, monkeypatch):
    kv = mail._client()
    key = f"udcp:mail:failed:{int(time.time() // 86_400)}"
    before = int(kv.get(key) or 0)
    brevo.response = lambda u: httpx.Response(401)
    with pytest.raises(UdcpError):
        mail.send(["a@example.com"], "s", "b")
    last = json.loads(kv.get(mail.LAST_FAILURE))
    assert int(kv.get(key)) == before + 1 and 0 < kv.ttl(key) <= 15 * 86_400
    assert last["reason"] == "brevo HTTP 401" and abs(last["at"] - time.time()) < 60
    for error, stored in ((httpx.ConnectError("no route to api.brevo.com for a@example.com"), "brevo: ConnectError"),
                          (UdcpError("RATE.FREE_TIER_REACHED", "a@example.com"), "RATE.FREE_TIER_REACHED")):
        brevo.response = lambda u, error=error: (_ for _ in ()).throw(error)
        with pytest.raises(UdcpError):
            mail.send(["a@example.com"], "s", "b")
        assert json.loads(kv.get(mail.LAST_FAILURE))["reason"] == stored  # never an address, host or body
    brevo.response = lambda u: httpx.Response(401, text="bad key for a@example.com")
    monkeypatch.setattr(mail, "_client", lambda: (_ for _ in ()).throw(ConnectionError("valkey down")))
    with pytest.raises(UdcpError) as e:  # the counter is best effort: the mail's own error still comes out
        mail.send(["a@example.com"], "s", "b")
    assert e.value.detail == "brevo HTTP 401"


def test_brevo_without_a_key_fails_closed(brevo, monkeypatch):
    monkeypatch.setattr(mail, "BREVO_API_KEY", "")
    with pytest.raises(UdcpError) as e:
        mail.send(["a@example.com"], "s", "b")
    assert e.value.code == "NET.MAIL_FAILED" and not brevo

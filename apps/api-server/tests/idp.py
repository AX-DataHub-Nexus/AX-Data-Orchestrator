"""Test identities (ADR-0015 §3): no external IdP. A User is a verified identity; token() starts a real BFF session
in-process through session.start, the same function the verified OIDC callback uses, and returns its sid."""
import uuid

from udcp import session


def reachable() -> bool:
    """Sessions live in Valkey: without it nothing can sign in."""
    try:
        session._kv()
        return True
    except Exception:  # noqa: BLE001
        return False


class User:
    def __init__(self, verified: bool = True, consented: bool = True):
        self.email = f"t-{uuid.uuid4().hex[:10]}@example.com"
        self.id = f"google:zz-test-{uuid.uuid4().hex}"  # the account id the API stores (memberships.user_sub)
        self.verified = verified
        self._sid: str | None = None
        if consented:  # most tests are about what comes after the consent screen (M1)
            from sqlalchemy import text

            from udcp.config import LEGAL_VERSION
            from udcp.db import engine
            with engine.begin() as c:
                for doc in ("terms", "privacy", "age14"):
                    c.execute(text("select platform.consent_add(:s, :d, :v)"), {"s": self.id, "d": doc, "v": LEGAL_VERSION})

    def token(self) -> str:
        """The session id of this user's one test session (sent as the session cookie)."""
        if self._sid is None or session._load(session._kv(), self._sid) is None:
            self._sid = session.start({"sub": self.id, "email": self.email, "name": "Test User",
                                       "email_verified": self.verified})
        return self._sid

    def delete(self) -> None:
        session.end_all(self.id)

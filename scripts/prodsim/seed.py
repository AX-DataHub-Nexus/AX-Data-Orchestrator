"""prodsim: one verified test identity with consents and a real BFF session (the same session.start the Google callback
uses), printed as its sid. Runs in its own container from the API image (not the measured one), against the throwaway DB."""
import uuid

from sqlalchemy import text

from udcp import session
from udcp.config import LEGAL_VERSION
from udcp.db import engine

sub = f"google:zz-prodsim-{uuid.uuid4().hex}"
with engine.begin() as c:
    for doc in ("terms", "privacy", "age14"):
        c.execute(text("select platform.consent_add(:s, :d, :v)"), {"s": sub, "d": doc, "v": LEGAL_VERSION})
print(session.start({"sub": sub, "email": "prodsim@example.com", "name": "prodsim"}))

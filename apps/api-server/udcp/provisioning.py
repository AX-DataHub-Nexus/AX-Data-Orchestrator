"""Tenant provisioning. Runs as udcp_system (BYPASSRLS), never with the API's app-role credentials.

shortcut: no signup flow yet; callers are tests and admin scripts. Move behind a separate provisioning service
(own credentials) when self-service signup lands.
"""
import uuid
from functools import cache

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from .config import db_url
from .db import CONNECT, NULLPOOL


@cache
def system_engine() -> Engine:
    if NULLPOOL:  # Neon free (ADR-0016 §4): one in-process worker (slot, heartbeat, sweeper), a small pool
        return create_engine(db_url("system"), pool_pre_ping=True, pool_size=1, max_overflow=2, pool_timeout=10,
                             connect_args=CONNECT)
    return create_engine(db_url("system"), pool_pre_ping=True, connect_args=CONNECT)


def create_tenant(slug: str, name: str) -> uuid.UUID:
    with system_engine().begin() as c:
        return c.execute(text("insert into platform.tenants (slug, name) values (:slug, :name) returning id"),
                         {"slug": slug, "name": name}).scalar_one()

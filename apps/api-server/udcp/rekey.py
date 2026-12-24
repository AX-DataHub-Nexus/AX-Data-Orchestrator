"""KEK rotation job (P0, ADR-0012 §6): re-wrap every stored DEK under the current KEK, tenant by tenant.

Rotate: put the new key first in UDCP_VAULT_KEYS_<ENV> (keep the old one after it), or set UDCP_TRANSIT_*, then
run `make rewrap`. Only the DEK is re-sealed (vault.rewrap); ciphertext and AAD stay. When it reports 0 left on
the old key, the old key can leave the keyring. Per tenant: secret_versions as udcp_system, ai_keys as udcp_app under RLS.
"""
from sqlalchemy import text

from . import vault
from .assistant import _aad
from .config import APP_ENV
from .db import tenant_session
from .provisioning import system_engine


def current_kek_id() -> str:
    t = vault._transit()
    return f"transit:{t['key']}" if t else vault.keyring(APP_ENV)[0][0]


# A Transit key rotated in place keeps its name (kek_id "transit:<key>") but gets a new version, so Transit rows are
# always re-wrapped: Transit decrypts with whatever version wrapped them and re-encrypts with the latest. After a run
# with 0 failures, raise the key's min_decryption_version to retire the old versions.
_STALE = "(kek_id <> :k or kek_id like 'transit:%')"


def rewrap_tenant(tid) -> tuple[int, int]:
    """-> (rows moved to the current KEK, rows that could not be opened: their KEK is gone from the keyring)"""
    now, moved, failed = current_kek_id(), 0, 0
    # key material in secret_versions is write-protected from udcp_app (0006); only the system role re-wraps it
    with system_engine().begin() as s:
        for r in s.execute(text("select id, connection_id, version, kek_id, wrapped_dek, ciphertext from platform.secret_versions "
                                "where tenant_id = :t and status <> 'destroyed' and environment = :e and " + _STALE + " for update"),
                           {"t": tid, "e": APP_ENV, "k": now}).all():
            try:
                new = vault.rewrap(vault.Sealed(r.kek_id, bytes(r.wrapped_dek), bytes(r.ciphertext)),
                                   vault.aad(tid, r.connection_id, r.version))
            except vault.VaultError:
                failed += 1
                continue
            s.execute(text("update platform.secret_versions set kek_id = :k, wrapped_dek = :w where id = :i"),
                      {"k": new.kek_id, "w": new.wrapped_dek, "i": r.id})
            moved += 1
    with tenant_session(tid) as s:
        for r in s.execute(text("select provider, key_id, kek_id, wrapped_dek, ciphertext from platform.ai_keys "
                                "where " + _STALE + " for update"), {"k": now}).all():
            try:
                new = vault.rewrap(vault.Sealed(r.kek_id, bytes(r.wrapped_dek), bytes(r.ciphertext)), _aad(tid, r.provider, r.key_id))
            except vault.VaultError:
                failed += 1
                continue
            s.execute(text("update platform.ai_keys set kek_id = :k, wrapped_dek = :w where provider = :p"),
                      {"k": new.kek_id, "w": new.wrapped_dek, "p": r.provider})
            moved += 1
    return moved, failed


def main() -> None:
    with system_engine().connect() as c:  # tenant list only; the rows themselves go through RLS
        tenants = c.execute(text("select id from platform.tenants")).scalars().all()
    moved = failed = 0
    for t in tenants:  # one workspace's error (DB, Transit) must not stop the others
        try:
            m, f = rewrap_tenant(t)
        except Exception as e:
            print(f"rewrap: workspace {t} failed ({type(e).__name__}); its keys stay on the old KEK")
            m, f = 0, 1
        moved, failed = moved + m, failed + f
    print(f"rewrap: {moved} keys moved to {current_kek_id()} across {len(tenants)} workspaces, {failed} could not be opened")
    if failed:  # keep the old key in the keyring until this is 0
        raise SystemExit(1)


if __name__ == "__main__":
    main()

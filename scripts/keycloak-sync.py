#!/usr/bin/env python3
"""Idempotently apply UDCP's identity policy to the Keycloak realm `udcp` via the admin REST API.

Why a script: --import-realm only runs when the realm does not exist yet, so later policy changes must be applied
to existing realms. infrastructure/keycloak/import/realm-udcp.json bootstraps; this script is the source of truth
for everything below. Policy (ADR-0008, user decision 2026-12-16): sign-up and login are Google SSO only.
Development exception (user decision 2026-12-16): with APP_ENV=development and no Google credentials, local
email/password sign-up and login are enabled (verification mail goes to Mailpit) so the console can be used now.
Any other APP_ENV, or Google credentials present, restores Google-only.

Reads from the environment (make keycloak-sync loads .env): KEYCLOAK_PORT, KEYCLOAK_ADMIN_PASSWORD,
GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, KEYCLOAK_BFF_CLIENT_SECRET, CONSOLE_URL, BFF_BACKCHANNEL_URL,
DEV_LOGIN_PASSWORD. Never prints secret values.
"""
import json
import os
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request

K = f"http://127.0.0.1:{os.environ.get('KEYCLOAK_PORT', '18080')}"
REALM = f"{K}/admin/realms/udcp"


def call(method: str, url: str, body=None, token: str | None = None, form: bool = False):
    data, headers = None, {}
    if body is not None:
        data = urllib.parse.urlencode(body).encode() if form else json.dumps(body).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data, headers, method=method)) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")[:300]


def ok(status, what):
    if status >= 300:
        sys.exit(f"FAIL  {what}: HTTP {status}")
    print(f"OK    {what}")


def main() -> None:
    st, tok = call("POST", f"{K}/realms/master/protocol/openid-connect/token", {
        "grant_type": "password", "client_id": "admin-cli", "username": "udcp-admin",
        "password": os.environ["KEYCLOAK_ADMIN_PASSWORD"]}, form=True)
    ok(st, "admin login")
    t = tok["access_token"]
    cid, secret = os.environ.get("GOOGLE_CLIENT_ID", ""), os.environ.get("GOOGLE_CLIENT_SECRET", "")
    dev_local = os.environ.get("APP_ENV") == "development" and not (cid and secret)

    # 1. Local sign-up and password reset: off (Google only), except the development exception above.
    # Sessions: 30 min idle, 10 h max; refresh tokens are single-use so a stolen one dies on next use.
    ok(call("PUT", REALM, {"ssoSessionIdleTimeout": 1800, "ssoSessionMaxLifespan": 36000,
                           "revokeRefreshToken": True, "refreshTokenMaxReuse": 0, "accessTokenLifespan": 300}, t)[0],
       "realm: session idle 30m / max 10h, single-use refresh tokens, access token 5m")
    ok(call("PUT", REALM, {"loginTheme": "nexus", "displayName": "Nexus"}, t)[0], "realm: Nexus login theme and display name")
    ok(call("PUT", REALM, {"registrationAllowed": dev_local, "resetPasswordAllowed": dev_local}, t)[0],
       "realm: local registration and password reset " + ("ON (development, no Google credentials)" if dev_local else "off"))

    # 2. Google identity provider. Google verifies email, so trust it (email_verified=true in our tokens).
    if cid and secret:
        idp = {"alias": "google", "providerId": "google", "displayName": "Google", "enabled": True,
               "trustEmail": True, "storeToken": False, "linkOnly": False,
               "firstBrokerLoginFlowAlias": "first broker login",
               # shortcut: client secret stored in Keycloak's own DB (masked in admin UI); production uses
               # Keycloak's vault SPI (${vault.*}) backed by KMS/OpenBao.
               "config": {"clientId": cid, "clientSecret": secret, "syncMode": "IMPORT",
                          "defaultScope": "openid email profile", "guiOrder": "1"}}
        exists = call("GET", f"{REALM}/identity-provider/instances/google", token=t)[0] == 200
        st = call("PUT" if exists else "POST",
                  f"{REALM}/identity-provider/instances" + ("/google" if exists else ""), idp, t)[0]
        ok(st, f"identity provider google ({'updated' if exists else 'created'})")
    else:
        print("SKIP  identity provider google: GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET not set in .env")

    # 3. Browser flow goes straight to Google (no Keycloak login form).
    st, execs = call("GET", f"{REALM}/authentication/flows/browser/executions", token=t)
    ok(st, "read browser flow")
    redirector = next(e for e in execs if e.get("providerId") == "identity-provider-redirector")
    cfg = {"alias": "udcp-google-only", "config": {"defaultProvider": "google"}}
    if redirector.get("authenticationConfig"):
        cfg_id = redirector["authenticationConfig"]
        ok(call("PUT", f"{REALM}/authentication/config/{cfg_id}", {"id": cfg_id, **cfg}, t)[0],
           "browser flow: default provider google (updated)")
    else:
        ok(call("POST", f"{REALM}/authentication/executions/{redirector['id']}/config", cfg, t)[0],
           "browser flow: default provider google (created)")

    # 3b. Google-only: the password form and organization login are off, so browser login fails closed until the
    #     Google IdP exists. Development exception: the password form is on (the redirector skips a missing IdP).
    #     Direct-grant (dev tests) is a separate flow.
    for e in execs:
        if e["level"] != 0 or e.get("displayName") not in ("forms", "Organization"):
            continue
        want = "ALTERNATIVE" if dev_local and e["displayName"] == "forms" else "DISABLED"
        if e["requirement"] != want:
            ok(call("PUT", f"{REALM}/authentication/flows/browser/executions",
                    {"id": e["id"], "requirement": want}, t)[0], f"browser flow: '{e['displayName']}' {want}")

    # 4. Names are optional (Korean names often have no separate given/family split in Google profiles),
    #    so first login never stops on a "complete your profile" form.
    st, profile = call("GET", f"{REALM}/users/profile", token=t)
    ok(st, "read user profile")
    for a in profile["attributes"]:
        if a["name"] in ("firstName", "lastName"):
            a.pop("required", None)
    ok(call("PUT", f"{REALM}/users/profile", profile, t)[0], "user profile: first/last name optional")

    # 5. Account deletion (PIPA): the user deletes their own identity through kc_action=delete_account after the
    #    console removed their memberships (DELETE /api/v1/me). Needs the required action and the account role.
    st, ra = call("GET", f"{REALM}/authentication/required-actions/delete_account", token=t)
    ok(st, "read required action delete_account")
    ok(call("PUT", f"{REALM}/authentication/required-actions/delete_account", {**ra, "enabled": True}, t)[0],
       "required action delete_account: enabled")
    st, clients = call("GET", f"{REALM}/clients?clientId=account", token=t)
    ok(st, "read account client")
    st, role = call("GET", f"{REALM}/clients/{clients[0]['id']}/roles/delete-account", token=t)
    ok(st, "read role account/delete-account")
    ok(call("POST", f"{REALM}/roles/default-roles-udcp/composites", [role], t)[0],
       "default roles: users may delete their own account")

    # 6. BFF client (ADR-0010): confidential code flow + PKCE; tokens stay on the API server, the browser gets a cookie.
    #    Same audience as the old console client so the API and Keycloak's Account API accept its tokens.
    console = os.environ.get("CONSOLE_URL", "http://127.0.0.1:5173").rstrip("/")
    aud = {"name": "aud-udcp-api", "protocol": "openid-connect", "protocolMapper": "oidc-audience-mapper",
           "config": {"included.custom.audience": "udcp-api", "access.token.claim": "true", "id.token.claim": "false"}}
    bff = {"clientId": "udcp-bff", "name": "Nexus console (BFF)", "enabled": True, "publicClient": False,
           "secret": os.environ["KEYCLOAK_BFF_CLIENT_SECRET"], "standardFlowEnabled": True, "implicitFlowEnabled": False,
           "directAccessGrantsEnabled": False, "serviceAccountsEnabled": False, "frontchannelLogout": False,
           "redirectUris": [f"{console}/api/v1/auth/callback"], "webOrigins": [],
           "attributes": {"pkce.code.challenge.method": "S256", "post.logout.redirect.uris": f"{console}/*",
                          # empty in local dev: Keycloak runs in a container and cannot reach the API on host loopback
                          "backchannel.logout.url": os.environ.get("BFF_BACKCHANNEL_URL", ""),
                          "backchannel.logout.session.required": "true"}}
    st, found = call("GET", f"{REALM}/clients?clientId=udcp-bff", token=t)
    ok(st, "read client udcp-bff")
    if found:
        cid_ = found[0]["id"]
        ok(call("PUT", f"{REALM}/clients/{cid_}", {**found[0], **bff}, t)[0], "client udcp-bff: updated (secret from .env)")
    else:
        ok(call("POST", f"{REALM}/clients", {**bff, "protocolMappers": [aud]}, t)[0], "client udcp-bff: created")
        cid_ = call("GET", f"{REALM}/clients?clientId=udcp-bff", token=t)[1][0]["id"]
    st, mappers = call("GET", f"{REALM}/clients/{cid_}/protocol-mappers/models", token=t)
    ok(st, "read udcp-bff mappers")
    if not any(m["name"] == aud["name"] for m in mappers):
        ok(call("POST", f"{REALM}/clients/{cid_}/protocol-mappers/models", aud, t)[0], "udcp-bff: audience udcp-api")

    # 7. The SPA client minted tokens in the browser; after the BFF cut-over it must not mint any.
    st, old = call("GET", f"{REALM}/clients?clientId=udcp-console", token=t)
    ok(st, "read client udcp-console")
    if old and old[0].get("enabled"):
        ok(call("PUT", f"{REALM}/clients/{old[0]['id']}", {**old[0], "enabled": False}, t)[0], "client udcp-console: disabled")

    # 7b. The test client (password grant) ships in the realm import for local tests only: removed elsewhere.
    if os.environ.get("APP_ENV") != "development":
        st, dev = call("GET", f"{REALM}/clients?clientId=udcp-dev-tests", token=t)
        ok(st, "read client udcp-dev-tests")
        if dev:
            ok(call("DELETE", f"{REALM}/clients/{dev[0]['id']}", token=t)[0], "client udcp-dev-tests: deleted (not development)")

    # 8. Development only: dev@nexus.local with the password from .env, used by the API's dev login (no admin
    #    credential in the API process).
    pw = os.environ.get("DEV_LOGIN_PASSWORD", "")
    if dev_local and pw:
        email = "dev@nexus.local"
        st, users = call("GET", f"{REALM}/users?email={urllib.parse.quote(email)}&exact=true", token=t)
        ok(st, "read dev user")
        if not users:
            ok(call("POST", f"{REALM}/users", {"username": email, "email": email, "firstName": "개발", "lastName": "사용자",
                                              "enabled": True, "emailVerified": True}, t)[0], "dev user: created")
            users = call("GET", f"{REALM}/users?email={urllib.parse.quote(email)}&exact=true", token=t)[1]
        works = call("POST", f"{K}/realms/udcp/protocol/openid-connect/token", {
            "grant_type": "password", "client_id": "udcp-dev-tests", "username": email, "password": pw,
            "client_secret": os.environ.get("KEYCLOAK_DEV_TEST_CLIENT_SECRET", "")}, form=True)[0] == 200
        if works:
            print("OK    dev user: password from .env already set")
        else:
            reset = f"{REALM}/users/{users[0]['id']}/reset-password"
            # passwordHistory(3) refuses a recent password: push it out with throwaway ones first (dev user only)
            for _ in range(3):
                call("PUT", reset, {"type": "password", "value": secrets.token_urlsafe(24), "temporary": False}, t)
            ok(call("PUT", reset, {"type": "password", "value": pw, "temporary": False}, t)[0], "dev user: password from .env")
    else:
        print("SKIP  dev user: not development without Google, or DEV_LOGIN_PASSWORD missing")

    # 9. Directory client (P1, udcp.directory): the worker's read-only check for identities deleted at Keycloak.
    #    No login flow; its service account holds realm-management/view-users and nothing else. Keycloak 26.8+
    #    admin API also wants the kc-admin-api client scope (audience) on any custom client, or it answers 401.
    dsec = os.environ.get("KEYCLOAK_DIRECTORY_CLIENT_SECRET", "")
    master = f"{K}/admin/realms/master"
    st, stale = call("GET", f"{master}/clients?clientId=udcp-directory", token=t)
    if st == 200 and stale:  # an earlier sync tried master (cross-realm admin): wider than needed
        ok(call("DELETE", f"{master}/clients/{stale[0]['id']}", token=t)[0], "master client udcp-directory: removed")
    if dsec:
        d = {"clientId": "udcp-directory", "name": "Nexus worker (read-only directory)", "enabled": True, "publicClient": False,
             "secret": dsec, "standardFlowEnabled": False, "implicitFlowEnabled": False, "directAccessGrantsEnabled": False,
             "serviceAccountsEnabled": True, "fullScopeAllowed": False, "redirectUris": [], "webOrigins": []}
        st, found = call("GET", f"{REALM}/clients?clientId=udcp-directory", token=t)
        ok(st, "read client udcp-directory")
        if found:
            ok(call("PUT", f"{REALM}/clients/{found[0]['id']}", {**found[0], **d}, t)[0], "client udcp-directory: updated (secret from .env)")
        else:
            ok(call("POST", f"{REALM}/clients", d, t)[0], "client udcp-directory: created")
            found = call("GET", f"{REALM}/clients?clientId=udcp-directory", token=t)[1]
        did = found[0]["id"]
        st, sa = call("GET", f"{REALM}/clients/{did}/service-account-user", token=t)
        ok(st, "read udcp-directory service account")
        st, rm = call("GET", f"{REALM}/clients?clientId=realm-management", token=t)
        ok(st, "read client realm-management")
        st, role = call("GET", f"{REALM}/clients/{rm[0]['id']}/roles/view-users", token=t)
        ok(st, "read role realm-management/view-users")
        ok(call("POST", f"{REALM}/users/{sa['id']}/role-mappings/clients/{rm[0]['id']}", [role], t)[0],
           "udcp-directory: realm-management/view-users only")
        # full scope is off: the token carries only the roles in this client's scope
        ok(call("POST", f"{REALM}/clients/{did}/scope-mappings/clients/{rm[0]['id']}", [role], t)[0],
           "udcp-directory: token scope realm-management/view-users")
        st, scopes = call("GET", f"{REALM}/client-scopes", token=t)
        ok(st, "read client scopes")
        adm = next((s for s in scopes if s["name"] == "kc-admin-api"), None)
        if adm:
            ok(call("PUT", f"{REALM}/clients/{did}/default-client-scopes/{adm['id']}", token=t)[0], "udcp-directory: scope kc-admin-api")
        else:
            print("SKIP  kc-admin-api scope: not in this Keycloak (before 26.8, not needed)")
    else:
        print("SKIP  client udcp-directory: KEYCLOAK_DIRECTORY_CLIENT_SECRET missing")


if __name__ == "__main__":
    main()

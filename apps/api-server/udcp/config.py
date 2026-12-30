import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]  # repo root
ENVIRONMENTS = ("development", "staging", "production")


def db_url(role: str) -> str:
    """DSN for one DB role (app, migrator, system). DATABASE_URL_<ROLE> overrides; else built from PG_* env."""
    e = os.environ
    if url := e.get(f"DATABASE_URL_{role.upper()}") or (role == "app" and e.get("DATABASE_URL")):
        return url
    return (f"postgresql+psycopg://udcp_{role}:{e[f'PG_{role.upper()}_PASSWORD']}@{e.get('PG_HOST', '127.0.0.1')}"
            f":{e.get('PG_PORT', '15432')}/{e.get('PG_DATABASE', 'udcp')}")


APP_ENV = os.environ.get("APP_ENV", "")
if APP_ENV not in ENVIRONMENTS:  # no default: a process that forgot APP_ENV must not quietly load a dev keyring
    raise RuntimeError(f"APP_ENV must be set to one of {ENVIRONMENTS}")
DATABASE_URL = db_url("app")

# Outbound mail (dev: Mailpit sink on loopback; production: a real provider with SPF/DKIM).
SMTP_HOST = os.environ.get("SMTP_HOST", "127.0.0.1")
SMTP_PORT = int(os.environ.get("SMTP_PORT") or os.environ.get("MAILPIT_SMTP_PORT", "11025"))
MAIL_FROM = os.environ.get("MAIL_FROM", "Nexus <no-reply@udcp.local>")
# smtp, or brevo (HTTPS API) where outbound SMTP is blocked (Render free, ADR-0016). A typo fails at start-up.
MAIL_TRANSPORT = os.environ.get("MAIL_TRANSPORT", "smtp")
if MAIL_TRANSPORT not in ("smtp", "brevo"):
    raise RuntimeError("MAIL_TRANSPORT must be smtp or brevo")
BREVO_API_KEY = os.environ.get("BREVO_API_KEY", "")
# Outside development mail goes over STARTTLS with a verified certificate; a login never travels in plain text.
SMTP_STARTTLS = os.environ.get("SMTP_STARTTLS", "1" if APP_ENV == "production" else "0") == "1"
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
CONSOLE_URL = os.environ.get("CONSOLE_URL", "http://127.0.0.1:5173")

# Public egress addresses (NAT gateway) that customers allowlist on their firewalls. Comma separated; empty until the
# deployment has fixed egress. Parsed strictly: a typo must fail at start-up, not show a wrong address to customers.
import ipaddress  # noqa: E402


def parse_ips(raw: str) -> list[str]:
    nets = [ipaddress.ip_network(x.strip()) for x in raw.split(",") if x.strip()]
    return [str(n.network_address) if n.prefixlen == n.max_prefixlen else str(n) for n in nets]


EGRESS_IPS = parse_ips(os.environ.get("EGRESS_IPS", ""))

# Terms and privacy policy version people accept (feature-gap M1): = console lib/operator.ts BIZ.effective. Raising it
# asks everyone to accept again before their next workspace creation.
LEGAL_VERSION = os.environ.get("UDCP_LEGAL_VERSION", "2027-01-06")
# Optional mail (job failures) per workspace per UTC day (M3); security, invitation and deletion mail is not counted.
OPTIONAL_MAIL_PER_DAY = int(os.environ.get("UDCP_OPTIONAL_MAIL_PER_DAY", "20"))
# Worker housekeeping period, and the longest the sweeper sleeps. Production on Neon: 3600, so the DB can suspend (ADR-0016 §2).
SWEEP_EVERY = int(os.environ.get("UDCP_SWEEP_EVERY", "30"))
# Platform operators (ADR-0017): verified sign-in emails that see /admin. Empty: nobody.
PLATFORM_ADMINS = frozenset(e.strip().lower() for e in os.environ.get("UDCP_PLATFORM_ADMINS", "").split(",") if e.strip())
# More than one address is refused (nobody is operator) unless this is 1: production holds exactly the owner's email.
PLATFORM_ADMINS_ALLOW_MANY = os.environ.get("UDCP_PLATFORM_ADMINS_ALLOW_MANY") == "1"


def operators() -> frozenset[str]:
    """Who may open /admin and gets operator mail. Fail closed: a stray second address grants and mails nothing."""
    return PLATFORM_ADMINS if len(PLATFORM_ADMINS) <= 1 or PLATFORM_ADMINS_ALLOW_MANY else frozenset()


WORKSPACE_EXPORT_MAX_BYTES = 5 * 1024 * 1024  # definitions only, never row data (M2)

#!/usr/bin/env bash
# Create/update the FreeLLMAPI router Space on Hugging Face: Space secrets + Dockerfile + README (deploy/freellm-space).
# UNTESTED: written before any HF token or provider key existed. Run it once by hand and check the Space logs.
#
# Env (required): HF_TOKEN (write token), HF_SPACE (owner/name), FREELLM_BACKUP_URL
#                 (https://<api host>/api/v1/system/freellm/backup), FREELLM_ADMIN_EMAIL (router dashboard login)
# Files: ~/.udcp/freellm_providers.env   lines `platform=key`, e.g. groq=gsk_... (ids: deploy/freellm-space/README.md)
#        ~/.udcp/freellm_space.env       created on first run (0600): ENCRYPTION_KEY, backup token, admin password.
#                                        Keep it: a new ENCRYPTION_KEY makes the stored backup unreadable.
# No secret value is printed or put on a command line: everything goes from Python straight into HTTPS bodies.
set -euo pipefail
cd "$(dirname "$0")/../.."
: "${HF_TOKEN:?}" "${HF_SPACE:?owner/name}" "${FREELLM_BACKUP_URL:?}" "${FREELLM_ADMIN_EMAIL:?}"

exec python3 -I - "$PWD/deploy/freellm-space" <<'PY'
import base64, json, os, secrets, stat, sys, urllib.error, urllib.request
from pathlib import Path

# Platform ids the router accepts (server/src/providers, v0.16.90). Anything else is refused, not guessed.
PLATFORMS = {"groq", "google", "cerebras", "openrouter", "mistral", "cohere", "nvidia", "cloudflare", "huggingface"}
API = "https://huggingface.co/api"
src, space, token = Path(sys.argv[1]), os.environ["HF_SPACE"], os.environ["HF_TOKEN"]
home = Path.home() / ".udcp"


def read_env(p: Path) -> dict:
    out = {}
    for n, line in enumerate(p.read_text().splitlines(), 1):
        line = line.strip()
        if line and not line.startswith("#"):
            k, sep, v = line.partition("=")
            if not sep or not v.strip():
                sys.exit(f"{p}:{n}: expected name=value")
            out[k.strip()] = v.strip()
    return out


def call(method: str, url: str, body=None, ctype="application/json", ok_conflict=False) -> tuple[int, bytes]:
    data = body if isinstance(body, bytes) else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": ctype})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        if ok_conflict and e.code == 409:
            return 409, b""
        sys.exit(f"{method} {url.split('?')[0]}: HTTP {e.code}")  # no body: it could echo what we sent


providers = read_env(home / "freellm_providers.env")
unknown = len(set(providers) - PLATFORMS)
if unknown:  # count only: a reversed line (key=platform) would otherwise print the key
    sys.exit(f"{unknown} line(s) in freellm_providers.env name an unknown platform id (see deploy/freellm-space/README.md)")
if not os.environ["FREELLM_BACKUP_URL"].startswith("https://"):
    sys.exit("FREELLM_BACKUP_URL must be https:// (the router sends its bearer token there)")
if not providers:
    sys.exit("freellm_providers.env has no keys")

state_file = home / "freellm_space.env"
if not state_file.exists():
    home.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(state_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(f"ENCRYPTION_KEY={secrets.token_hex(32)}\nFREELLM_BACKUP_TOKEN={secrets.token_urlsafe(36)}\n"
                f"FREELLM_ADMIN_PASSWORD={secrets.token_urlsafe(18)}\n")
    print(f"created {state_file} (0600): set its FREELLM_BACKUP_TOKEN as UDCP_FREELLM_BACKUP_TOKEN on the API")
if state_file.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
    sys.exit(f"{state_file} must be 0600")
state = read_env(state_file)

config = {"admin": {"email": os.environ["FREELLM_ADMIN_EMAIL"], "password": state["FREELLM_ADMIN_PASSWORD"]},
          "keys": [{"platform": p, "key": k, "label": "env"} for p, k in sorted(providers.items())]}
space_secrets = {
    "ENCRYPTION_KEY": state["ENCRYPTION_KEY"],
    "FREEAPI_CONFIG_JSON": json.dumps(config, separators=(",", ":")),
    "FREEAPI_DB_BACKUP_URL": os.environ["FREELLM_BACKUP_URL"],
    "FREEAPI_DB_BACKUP_TOKEN": state["FREELLM_BACKUP_TOKEN"],
}

owner, name = space.split("/", 1)
me = json.loads(call("GET", f"{API}/whoami-v2")[1])["name"]
repo = {"type": "space", "name": name, "sdk": "docker", "private": False}  # public: the API calls it without HF auth
if owner != me:
    repo["organization"] = owner
created, _ = call("POST", f"{API}/repos/create", repo, ok_conflict=True)
print("space created" if created != 409 else "space exists")
for k, v in space_secrets.items():
    call("POST", f"{API}/spaces/{space}/secrets", {"key": k, "value": v})
    print(f"secret set: {k}")

files = {"Dockerfile": (src / "Dockerfile").read_bytes(), "README.md": (src / "SPACE_README.md").read_bytes()}
lines = [{"key": "header", "value": {"summary": "deploy freellm router"}}] + [
    {"key": "file", "value": {"path": p, "content": base64.b64encode(b).decode(), "encoding": "base64"}}
    for p, b in files.items()]
call("POST", f"{API}/spaces/{space}/commit/main", "\n".join(json.dumps(x) for x in lines).encode(),
     ctype="application/x-ndjson")
host = f"{owner}-{name}".replace("_", "-").replace(".", "-").lower()
print(f"uploaded {', '.join(files)}; the Space rebuilds now: https://{host}.hf.space (router API: https://{host}.hf.space/v1)")
PY

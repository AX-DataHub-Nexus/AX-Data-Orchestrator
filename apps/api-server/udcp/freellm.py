"""Backup target for the operator's FreeLLMAPI router (deploy/freellm-space, ADR-0016 hosting).

The router runs on a Hugging Face Space with an ephemeral disk, so its SQLite DB (unified key, usage) is gone after
every restart. It uploads the DB, already AES-256-GCM encrypted with its own ENCRYPTION_KEY, to FREEAPI_DB_BACKUP_URL
and reads it back at boot when the DB is missing (server/src/lib/db-backup.ts, v0.16.90):
  PUT  <url>  Content-Type: application/octet-stream, Authorization: Bearer <FREEAPI_DB_BACKUP_TOKEN>  -> any 2xx
  GET  <url>  Authorization: Bearer <token>  -> 200 body = the blob; 404 or 204 = no backup yet; anything else fails boot
The blob is opaque here and stored at one fixed key outside every tenant prefix.

The router calls the API directly, not through the Pages proxy, so main.OriginLock lets exactly PATH through; this
bearer token is the guard. Unset (or shorter than 32 characters) the route answers 404 like any unknown path, or 503
to a caller that sends a bearer (the router), so it never boots empty over an existing backup.
"""
import hmac
import os

from fastapi import APIRouter, Request, Response
from starlette.concurrency import run_in_threadpool

from . import ratelimit, storage
from .errors import UdcpError

PATH = "/api/v1/system/freellm/backup"
KEY = "system/freellm/db.backup"
MAX_BACKUP = 2 * 1024 * 1024  # = main.MAX_BODY, which refuses anything larger before it gets here
RATE, WINDOW = 30, 3600  # boot restores plus one upload per FREEAPI_DB_BACKUP_INTERVAL_MS (30 min suggested)

router = APIRouter(include_in_schema=False)  # operator plumbing, not part of the public API


def _authorize(request: Request) -> None:
    token = os.environ.get("UDCP_FREELLM_BACKUP_TOKEN", "").encode()
    got = request.headers.get("authorization", "").encode()
    if len(token) < 32:
        # the router reads 404 as "no backup yet", boots empty and its next PUT would replace the good backup:
        # a caller that sends a bearer gets a 503 (boot fails loudly) instead
        raise UdcpError("STORAGE.UNAVAILABLE" if got else "VAL.NOT_FOUND", "freellm backup not configured")
    if not hmac.compare_digest(got, b"Bearer " + token):
        raise UdcpError("AUTH.UNAUTHENTICATED", "freellm backup token")
    if not ratelimit.take("system", "freellm_backup", RATE, WINDOW):
        raise UdcpError("RATE.LIMITED", "freellm backup calls")


@router.get(PATH)
def read_backup(request: Request) -> Response:
    _authorize(request)
    return Response(storage.get(KEY), media_type="application/octet-stream")  # none yet: VAL.NOT_FOUND 404


@router.put(PATH, status_code=204)
async def write_backup(request: Request) -> Response:
    _authorize(request)
    body = await request.body()
    if len(body) > MAX_BACKUP:
        raise UdcpError("FILE.TOO_LARGE", f"backup over {MAX_BACKUP} bytes")
    if not body:
        raise UdcpError("VAL.INVALID_INPUT", "empty backup")
    await run_in_threadpool(storage.overwrite, KEY, body)  # storage is sync httpx: keep it off the event loop
    return Response(status_code=204)

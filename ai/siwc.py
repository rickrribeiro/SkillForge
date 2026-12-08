"""Sign in with ChatGPT (open-source / locally hosted flow).

Implements the official OAuth 2.0 + PKCE flow documented at
https://developers.openai.com/siwc/token-sharing-open-source so the app can
use the learner's own ChatGPT plan. Each install registers its own client on
first sign-in (``client_id=dynamic_agent_client``) and keeps the issued id.

Credentials are stored in ``var/openai_credentials.json`` (mode 0600), never
in the product database, logs or the repository.
"""

import base64
import hashlib
import json
import logging
import os
import secrets
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

import httpx
import jwt
from django.conf import settings

logger = logging.getLogger("skillforge.ai")

ISSUER = "https://auth.openai.com"
AUTHORIZE_URL = f"{ISSUER}/api/accounts/authorize"
TOKEN_URL = f"{ISSUER}/api/accounts/oauth/token"
REVOKE_URL = f"{ISSUER}/api/accounts/oauth/revoke"
JWKS_URL = f"{ISSUER}/.well-known/jwks.json"
API_BASE = "https://api.openai.com/v1"
RESOURCE = API_BASE
REGISTRATION_CLIENT_ID = "dynamic_agent_client"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
SCOPES = f"openid profile email offline_access resource.invoke {PLAN_SCOPE}"
CALLBACK_PATH = "/ai/openai/callback/"
APP_NAME = "SkillForge"
TERMINAL_REFRESH_ERRORS = {
    "invalid_grant",
    "invalid_refresh_token",
    "token_expired",
    "refresh_token_expired",
    "refresh_token_invalidated",
    "refresh_token_reused",
}

_refresh_lock = threading.Lock()


class SignInError(Exception):
    """A sign-in step failed. The message is safe to show (no secrets)."""


class SessionExpired(Exception):
    """The refresh token is no longer valid; the user must sign in again."""


# --- credential file -------------------------------------------------------


def _path() -> Path:
    return Path(settings.SKILLFORGE_OPENAI_CREDENTIALS_FILE)


def load_credentials() -> dict:
    try:
        return json.loads(_path().read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_credentials(data: dict) -> None:
    """Atomic, owner-only write."""
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".cred-")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump(data, fh)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def clear_tokens() -> None:
    """Forget tokens but keep the host id and the registered client id."""
    data = load_credentials()
    keep = {k: data[k] for k in ("host_id", "client_id") if k in data}
    save_credentials(keep)


def host_id() -> str:
    data = load_credentials()
    if "host_id" not in data:
        data["host_id"] = f"urn:uuid:{uuid.uuid4()}"
        save_credentials(data)
    return data["host_id"]


@dataclass(frozen=True)
class Connection:
    email: str
    plan_usage: bool
    expires_at: float

    @property
    def masked_email(self) -> str:
        """Enough to recognise the account, not enough to read it off a screen or recording."""
        local, _, domain = self.email.partition("@")
        if not domain:
            return ""
        name, _, tld = domain.rpartition(".")
        return f"{local[:1]}•••@{name[:1]}•••.{tld}" if name else f"{local[:1]}•••@•••"


def current_connection() -> Connection | None:
    data = load_credentials()
    if not data.get("refresh_token"):
        return None
    return Connection(
        email=data.get("email", ""),
        plan_usage=PLAN_SCOPE in data.get("scope", "").split(),
        expires_at=data.get("expires_at", 0),
    )


# --- authorization ---------------------------------------------------------


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def begin_authorization(redirect_uri: str) -> tuple[str, dict]:
    """Return the authorize URL and the pending state to keep in the session."""
    data = load_credentials()
    verifier = _b64url(secrets.token_bytes(48))
    pending = {
        "state": secrets.token_urlsafe(24),
        "nonce": secrets.token_urlsafe(24),
        "verifier": verifier,
        "redirect_uri": redirect_uri,
        "client_id": data.get("client_id", REGISTRATION_CLIENT_ID),
    }
    params = {
        "response_type": "code",
        "client_id": pending["client_id"],
        "redirect_uri": redirect_uri,
        "scope": SCOPES,
        "state": pending["state"],
        "nonce": pending["nonce"],
        "code_challenge": _b64url(hashlib.sha256(verifier.encode()).digest()),
        "code_challenge_method": "S256",
        "resource": RESOURCE,
        "ext_agent_host_id": host_id(),
    }
    if pending["client_id"] == REGISTRATION_CLIENT_ID:
        params["agent_name_hint"] = APP_NAME
    return f"{AUTHORIZE_URL}?{urlencode(params)}", pending


def complete_authorization(pending: dict, query: dict) -> Connection:
    if not pending or query.get("state") != pending.get("state"):
        raise SignInError("The sign-in response did not match this browser session. Try again.")
    if error := query.get("error"):
        if error == "access_denied":
            raise SignInError("Access was not granted. Nothing was connected.")
        raise SignInError(f"Sign-in failed ({error}).")
    code = query.get("code")
    if not code:
        raise SignInError("The sign-in response had no authorization code.")

    client_id = pending["client_id"]
    issued = query.get("client_id")
    if client_id == REGISTRATION_CLIENT_ID:
        if not issued or issued == REGISTRATION_CLIENT_ID:
            raise SignInError("Registration did not complete (no client id issued). Try again.")
        client_id = issued
    elif issued and issued != client_id:
        raise SignInError("The sign-in response named an unexpected client. Try again.")

    tokens = _token_request(
        {
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "code_verifier": pending["verifier"],
            "redirect_uri": pending["redirect_uri"],
            "resource": RESOURCE,
        }
    )
    claims = _verify_id_token(tokens["id_token"], client_id, pending["nonce"])
    data = load_credentials()
    data.update(client_id=client_id, email=claims.get("email", ""))
    _store_tokens(data, tokens)
    return current_connection()


def _verify_id_token(id_token: str, client_id: str, nonce: str | None) -> dict:
    try:
        key = jwt.PyJWKClient(JWKS_URL, timeout=10).get_signing_key_from_jwt(id_token)
        claims = jwt.decode(
            id_token, key.key, algorithms=["RS256"], audience=client_id, issuer=ISSUER
        )
    except jwt.PyJWTError as exc:
        raise SignInError(f"The identity token could not be verified ({type(exc).__name__}).") from exc
    if nonce is not None and claims.get("nonce") != nonce:
        raise SignInError("The identity token nonce did not match.")
    return claims


def _token_request(form: dict) -> dict:
    try:
        response = httpx.post(TOKEN_URL, data=form, timeout=20)
    except httpx.HTTPError as exc:
        raise SignInError(f"Could not reach the OpenAI sign-in service ({type(exc).__name__}).") from exc
    if response.status_code != 200:
        try:
            code = response.json().get("error", "unknown_error")
        except ValueError:
            code = "unknown_error"
        raise SignInError(f"Token request failed: {code}")
    return response.json()


def _store_tokens(data: dict, tokens: dict) -> None:
    data.update(
        access_token=tokens["access_token"],
        refresh_token=tokens.get("refresh_token", data.get("refresh_token")),
        id_token=tokens.get("id_token", data.get("id_token", "")),
        scope=tokens.get("scope", data.get("scope", "")),
        expires_at=time.time() + int(tokens.get("expires_in", 3600)),
    )
    save_credentials(data)


# --- session use -----------------------------------------------------------


def access_token(force_refresh: bool = False) -> str | None:
    """A valid access token, refreshing it (serialized) when close to expiry."""
    data = load_credentials()
    if not data.get("refresh_token"):
        return None
    if not force_refresh and data.get("expires_at", 0) - 120 > time.time():
        return data["access_token"]
    with _refresh_lock:
        data = load_credentials()  # another thread may have refreshed already
        if not force_refresh and data.get("expires_at", 0) - 120 > time.time():
            return data["access_token"]
        try:
            response = httpx.post(
                TOKEN_URL,
                data={
                    "grant_type": "refresh_token",
                    "client_id": data["client_id"],
                    "refresh_token": data["refresh_token"],
                    "resource": RESOURCE,
                },
                timeout=20,
            )
        except httpx.HTTPError:
            # Temporary failure: keep credentials, let the caller report unavailability.
            return data.get("access_token")
        if response.status_code == 200:
            _store_tokens(data, response.json())
            return load_credentials()["access_token"]
        try:
            code = response.json().get("error", "")
        except ValueError:
            code = ""
        if code in TERMINAL_REFRESH_ERRORS:
            clear_tokens()
            raise SessionExpired(code)
        return data.get("access_token")


def disconnect() -> bool:
    """Revoke the refresh token remotely, then forget tokens locally.

    Returns whether remote revocation was confirmed.
    """
    data = load_credentials()
    confirmed = False
    if data.get("refresh_token"):
        try:
            response = httpx.post(
                REVOKE_URL,
                data={
                    "token": data["refresh_token"],
                    "token_type_hint": "refresh_token",
                    "client_id": data["client_id"],
                },
                timeout=15,
            )
            confirmed = response.status_code == 200
        except httpx.HTTPError:
            confirmed = False
    clear_tokens()
    return confirmed


def list_models() -> list[dict]:
    """Models this account can use, in server order: [{slug, display_name}]."""
    token = access_token()
    if not token:
        return []
    response = httpx.get(
        f"{API_BASE}/models", headers={"Authorization": f"Bearer {token}"}, timeout=20
    )
    response.raise_for_status()
    return [
        {"slug": m["slug"], "display_name": m.get("display_name") or m["slug"]}
        for m in response.json().get("models", [])
        if m.get("visibility") == "list"
    ]

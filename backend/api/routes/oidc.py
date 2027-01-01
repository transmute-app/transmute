import secrets
import time
import uuid

import httpx
from authlib.integrations.base_client.errors import InvalidIDTokenError, MismatchingStateError
from authlib.integrations.starlette_client import OAuth
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from joserfc.errors import JoseError
from pydantic import BaseModel, SecretStr
from starlette.middleware.sessions import SessionMiddleware

from api.deps import get_current_active_user, get_user_db, get_user_identity_db
from core import get_settings
from core.auth import UNUSABLE_PASSWORDS, create_access_token, verify_password
from db import UserDB, UserRole
from db.user_identity_db import UserIdentityDB

router = APIRouter(prefix="/oidc", tags=["oidc"])

_oauth: OAuth | None = None
_metadata_cache: dict | None = None

# Both the redirect code and the signed browser session are required for exchange.
_pending_codes: dict[tuple[str, str], tuple[str, int, float]] = {}
_CODE_TTL_SECONDS = 60
_LINK_TTL_SECONDS = 300


def _internal_base() -> str:
    """Return the origin the backend should use for server-to-server calls."""
    settings = get_settings()
    url = settings.oidc_internal_url or settings.oidc_issuer_url
    return _origin(url)


def _external_base() -> str:
    """Return the public origin the browser uses."""
    return _origin(get_settings().oidc_issuer_url)


def _origin(url: str) -> str:
    """Extract scheme + host + port from a URL (e.g. 'http://host:9000')."""
    from urllib.parse import urlparse
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}"


def _to_internal(url: str) -> str:
    """Rewrite a URL from the external (public) base to the internal (container) base."""
    ext = _external_base()
    internal = _internal_base()
    if ext != internal and url.startswith(ext):
        return internal + url[len(ext):]
    return url


def _to_external(url: str) -> str:
    """Rewrite a URL from the internal (container) base to the external (public) base."""
    ext = _external_base()
    internal = _internal_base()
    if ext != internal and url.startswith(internal):
        return ext + url[len(internal):]
    return url


async def _load_metadata() -> dict:
    """Fetch and cache OIDC discovery metadata, rewriting URLs as needed.

    Since we fetch from the internal URL, all endpoints in the response use
    the internal hostname.  Browser-facing endpoints must be rewritten to
    the public URL; server-to-server endpoints stay internal.
    """
    global _metadata_cache
    if _metadata_cache is not None:
        return _metadata_cache

    settings = get_settings()
    metadata_url = f"{(settings.oidc_internal_url or settings.oidc_issuer_url).rstrip('/')}/.well-known/openid-configuration"
    async with httpx.AsyncClient() as client:
        resp = await client.get(metadata_url)
        resp.raise_for_status()
        metadata = resp.json()

    if metadata.get("issuer") != settings.oidc_issuer_url:
        raise HTTPException(status_code=502, detail="OIDC discovery issuer does not match the configured issuer")

    # Browser-facing endpoints: rewrite internal → external (public) URL
    for key in ("authorization_endpoint", "end_session_endpoint"):
        if key in metadata:
            metadata[key] = _to_external(metadata[key])

    # Server-to-server endpoints are already internal from the fetch, but
    # ensure they use the internal base in case the provider returns a
    # different canonical URL.
    for key in ("token_endpoint", "userinfo_endpoint", "jwks_uri", "introspection_endpoint", "revocation_endpoint"):
        if key in metadata:
            metadata[key] = _to_internal(metadata[key])

    _metadata_cache = metadata
    return metadata


def _get_oauth() -> OAuth:
    """Return a lazily-configured Authlib OAuth registry."""
    global _oauth
    if _oauth is not None:
        return _oauth

    settings = get_settings()
    _oauth = OAuth()
    _oauth.register(
        name="oidc",  # nosec B106 - this is not a secret, just an identifier for the provider configuration
        client_id=settings.oidc_client_id,
        client_secret=settings.oidc_client_secret,
        token_endpoint_auth_method="client_secret_post",
        client_kwargs={"scope": "openid email profile"},
    )
    return _oauth


def _oidc_enabled() -> bool:
    settings = get_settings()
    return bool(settings.oidc_issuer_url and settings.oidc_client_id and settings.oidc_client_secret)


@router.get("/config", summary="Get OIDC configuration for the frontend")
def oidc_config():
    """Return whether OIDC is available and its display name (no secrets)."""
    settings = get_settings()
    return {
        "enabled": _oidc_enabled(),
        "display_name": settings.oidc_display_name,
        "allow_unauthenticated": settings.allow_unauthenticated,
        "auto_launch": settings.oidc_auto_launch,
    }


@router.get("/login", summary="Start OIDC login flow")
async def oidc_login(request: Request):
    """Redirect the user to the OIDC provider's authorization endpoint."""
    return await _authorize_redirect(request)


async def _authorize_redirect(request: Request, **params):
    if not _oidc_enabled():
        raise HTTPException(status_code=404, detail="OIDC is not configured")

    oauth = _get_oauth()
    metadata = await _load_metadata()
    oauth.oidc.server_metadata = metadata

    settings = get_settings()
    if not settings.app_url:
        # If no explicit app_url is set, we must assume the provider can reach us at the same URL we use to reach it.
        redirect_uri = str(request.url_for("oidc_callback"))
    else:
        # url_for already includes the sub-path (root_path), so combine it with
        # app_url's origin only to avoid doubling the prefix under a sub-path.
        redirect_uri = _origin(settings.app_url) + request.url_for("oidc_callback").path
    return await oauth.oidc.authorize_redirect(request, redirect_uri, nonce=secrets.token_urlsafe(32), **params)


def _linkable_user(user: dict) -> bool:
    return (
        not user["disabled"] and not user["is_guest"] and user["role"] != UserRole.GUEST.value
        and user["hashed_password"] not in UNUSABLE_PASSWORDS
    )


def _current_link(request: Request, user: dict) -> dict:
    link = request.session.get("oidc_link", {})
    if (link.get("user_uuid") == user["uuid"] and link["expires"] > time.time()
            and link.get("provider") == get_settings().oidc_issuer_url):
        return link
    return {}


@router.get("/link", summary="Get SSO linking status for the current account")
def link_status(
    request: Request,
    user: dict = Depends(get_current_active_user),
    identity_db: UserIdentityDB = Depends(get_user_identity_db),
):
    settings = get_settings()
    enabled = _oidc_enabled() and _linkable_user(user)
    linked = enabled and any(
        row["issuer"] == settings.oidc_issuer_url
        for row in identity_db.get_identities_for_user(user["uuid"])
    )
    link = _current_link(request, user)
    pending = None
    if enabled and "confirmation" in link:
        pending = {"account": link["account"], "confirmation": link["confirmation"]}
    return {"enabled": enabled, "provider": settings.oidc_display_name, "linked": linked, "pending": pending}


@router.post("/link/start", summary="Authenticate with the SSO provider to link a password account")
async def start_link(request: Request, user: dict = Depends(get_current_active_user)):
    if not _linkable_user(user):
        raise HTTPException(status_code=403, detail="A local password account is required")
    state = "link-" + secrets.token_urlsafe(32)
    redirect = await _authorize_redirect(request, state=state, prompt="login")
    request.session["oidc_link"] = {
        "state": state, "user_uuid": user["uuid"], "provider": get_settings().oidc_issuer_url,
        "expires": time.time() + _LINK_TTL_SECONDS,
    }
    return {"url": redirect.headers["location"]}


def _get_identity(user_db: UserDB, identity_db: UserIdentityDB, issuer: str, subject: str) -> dict | None:
    """Look up an SSO link in the caller's transaction, dropping one whose user was deleted."""
    identity = identity_db.get_by_issuer_subject(issuer, subject)
    if identity and not user_db.get_user(identity["user_uuid"]):
        identity_db.delete_identities_for_user(user_db.conn, identity["user_uuid"])
        return None
    return identity


class _LinkConfirmation(BaseModel):
    current_password: SecretStr
    confirmation: str


@router.post("/link/confirm", summary="Confirm the provider identity with the current account password")
def confirm_link(
    payload: _LinkConfirmation,
    request: Request,
    user: dict = Depends(get_current_active_user),
    user_db: UserDB = Depends(get_user_db),
    identity_db: UserIdentityDB = Depends(get_user_identity_db),
):
    link = _current_link(request, user)
    if not _oidc_enabled() or payload.confirmation != link.get("confirmation"):
        raise HTTPException(status_code=400, detail="Start a new SSO link from My Account")
    if not _linkable_user(user):
        raise HTTPException(status_code=403, detail="A local password account is required")
    if not verify_password(payload.current_password.get_secret_value(), user["hashed_password"]):
        raise HTTPException(status_code=403, detail="Current password is incorrect")
    # Serialize account changes and identity claims with provisioning on other workers.
    with user_db.conn:
        user_db.conn.execute("BEGIN IMMEDIATE")
        current = user_db.get_user(user["uuid"])
        if not current or not _linkable_user(current) or current["hashed_password"] != user["hashed_password"]:
            raise HTTPException(status_code=403, detail="A local password account is required")
        identity = _get_identity(user_db, identity_db, link["issuer"], link["subject"])
        if identity and identity["user_uuid"] != current["uuid"]:
            raise HTTPException(status_code=409, detail="This SSO identity already belongs to another account")
        if not identity:
            identity_db.insert_identity(user_db.conn, current["uuid"], link["issuer"], link["subject"])
    request.session.pop("oidc_link")
    return {"linked": True}


@router.get("/callback", name="oidc_callback", summary="OIDC callback")
async def oidc_callback(
    request: Request,
    user_db: UserDB = Depends(get_user_db),
    identity_db: UserIdentityDB = Depends(get_user_identity_db),
):
    """Handle the OIDC provider callback, link or create a user, and redirect with a session token."""
    if not _oidc_enabled():
        raise HTTPException(status_code=404, detail="OIDC is not configured")

    settings = get_settings()
    oauth = _get_oauth()
    metadata = await _load_metadata()
    oauth.oidc.server_metadata = metadata

    state = request.query_params.get("state", "")
    linking = state.startswith("link-")
    root_path = request.scope.get("root_path", "")
    if linking:
        link = request.session.get("oidc_link", {})
        if link.get("state") != state or link["expires"] <= time.time():
            raise HTTPException(status_code=400, detail="SSO link expired. Start again from My Account")
        if request.query_params.get("error") == "access_denied":
            request.session.pop("oidc_link")
            return RedirectResponse(url=f"{root_path}/account")

    try:
        token = await oauth.oidc.authorize_access_token(request)
    except (MismatchingStateError, InvalidIDTokenError, JoseError) as exc:
        raise HTTPException(status_code=400, detail="Invalid OIDC authentication response") from exc
    userinfo = token.get("userinfo")
    if "id_token" not in token or userinfo is None:
        raise HTTPException(status_code=400, detail="OIDC provider did not return user information")

    issuer = userinfo.get("iss")
    if issuer != settings.oidc_issuer_url:
        raise HTTPException(status_code=400, detail="Unexpected OIDC token issuer")
    subject = userinfo.get("sub")
    if not isinstance(subject, str) or not subject or not subject.isascii() or len(subject) > 255:
        raise HTTPException(status_code=400, detail="Invalid OIDC token subject")

    if linking:
        # Authlib has validated this browser's state, nonce and ID token. The
        # password-authenticated confirmation is the only step that saves a link.
        request.session["oidc_link"] = dict(
            link, state=None,
            issuer=issuer,
            subject=subject,
            account=_coerce_username_claim(userinfo.get("preferred_username")) or userinfo.get("email") or subject,
            confirmation=secrets.token_urlsafe(32),
        )
        return RedirectResponse(url=f"{root_path}/account")

    # Profile emails are user-editable. Only the issuer and subject identify a login.
    with user_db.conn:
        user_db.conn.execute("BEGIN IMMEDIATE")
        identity = _get_identity(user_db, identity_db, issuer, subject)
        if identity:
            user = user_db.get_user(identity["user_uuid"])
            if user["disabled"]:
                raise HTTPException(status_code=403, detail="User account is disabled")
            if user["is_guest"]:
                # Anonymous guest sessions could acquire an email-based link on older versions.
                raise HTTPException(status_code=403, detail="SSO sign-in to an anonymous guest account is disabled")
        elif settings.oidc_auto_create_users:
            email = userinfo.get("email")
            preferred = _coerce_username_claim(userinfo.get(settings.oidc_username_claim)) or email or subject
            user = user_db.insert_user_in_transaction({
                "uuid": str(uuid.uuid4()),
                "username": _unique_username(user_db, preferred),
                "email": email if _claim_is_true(userinfo.get("email_verified")) else None,
                "full_name": userinfo.get("name"),
                "hashed_password": _unusable_password(),
                "role": UserRole.MEMBER.value if user_db.has_users() else UserRole.ADMIN.value,
                "disabled": False,
            })
            identity_db.insert_identity(user_db.conn, user["uuid"], issuer, subject)
        else:
            raise HTTPException(status_code=403, detail=(
                "Automatic user creation is disabled. Sign in with your local password "
                "and link SSO from My Account."
            ))

    # --- Issue a JWT and redirect the browser back to the SPA ---
    access_token, expires_in = create_access_token(
        subject=user["uuid"],
        extra_claims={"username": user["username"], "role": user["role"]},
    )

    # Store the JWT behind a single-use opaque code so the token never
    # appears in access logs, proxy logs, or browser history.
    code = secrets.token_urlsafe(48)
    browser = secrets.token_urlsafe(32)
    request.session["oidc_exchange_browser"] = browser
    _purge_expired_codes()
    _pending_codes[code, browser] = (access_token, expires_in, time.monotonic() + _CODE_TTL_SECONDS)

    return RedirectResponse(url=f"{root_path}/?oidc_code={code}")


class _OidcExchangeRequest(BaseModel):
    code: str


@router.post("/exchange", summary="Exchange a one-time OIDC code for a JWT")
async def oidc_exchange(payload: _OidcExchangeRequest, request: Request):
    """Trade the short-lived code from the callback redirect for the real JWT."""
    _purge_expired_codes()
    entry = _pending_codes.pop((payload.code, request.session.get("oidc_exchange_browser", "")), None)
    if entry is None:
        raise HTTPException(status_code=400, detail="Invalid or expired OIDC code")
    del request.session["oidc_exchange_browser"]
    access_token, expires_in, _expiry = entry
    return {
        "access_token": access_token,
        "token_type": "bearer",  # nosec B105
        "expires_in": expires_in,
    }


def _purge_expired_codes() -> None:
    """Remove any codes that have passed their TTL."""
    now = time.monotonic()
    expired = [k for k, (_, _, exp) in _pending_codes.items() if exp <= now]
    for k in expired:
        del _pending_codes[k]


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _unusable_password() -> str:
    """Return a bcrypt-shaped hash that can never match any input.

    Users created via OIDC auto-provision don't have a password; this
    placeholder ensures the hashed_password column is always populated
    but can never validate.
    """
    return "!oidc-no-password"


def _claim_is_true(value) -> bool:
    """Interpret a boolean OIDC claim, failing closed when it is absent.

    Providers are inconsistent about JSON types here, so the string forms some
    IdPs emit are accepted alongside a real boolean.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() == "true"
    return False


def _coerce_username_claim(value) -> str | None:
    """Convert an OIDC claim into a usable username seed string."""
    if value is None:
        return None

    if isinstance(value, str):
        normalized = value.strip()
        return normalized or None

    if isinstance(value, (list, tuple, set)):
        parts = [str(item).strip() for item in value if str(item).strip()]
        return ".".join(parts) or None

    if isinstance(value, dict):
        return None

    normalized = str(value).strip()
    return normalized or None


def _unique_username(user_db: UserDB, base: str) -> str:
    """Derive a username that doesn't collide with existing accounts."""
    # Sanitize: keep only alphanumeric, dash, underscore, dot
    sanitized = "".join(c for c in base if c.isalnum() or c in "-_.")
    if not sanitized:
        sanitized = "user"
    candidate = sanitized
    suffix = 1
    while user_db.username_exists(candidate):
        candidate = f"{sanitized}_{suffix}"
        suffix += 1
    return candidate


def attach_session_middleware(app) -> None:
    """Add Starlette session middleware (required for Authlib OIDC state)."""
    settings = get_settings()
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.auth_secret_key,
        session_cookie="transmute_oidc_session",
        max_age=_LINK_TTL_SECONDS,  # only needed during the OIDC round-trip
        same_site="lax",
        https_only=settings.app_url.startswith("https://"),
    )

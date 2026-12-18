"""
Catalog TTL Cache

Lightweight process-level cache for Instana catalog API responses (metrics,
tags, plugins).  Catalog data is stable within a tenant — it changes only when
new integrations are deployed — so caching eliminates repeated round-trips that
happen on every LLM analyze workflow.

Cache store structure:
    _CATALOG_CACHE : { "<tenant>|<method>|<key_args>": (expires_at_monotonic, value) }
    _AUTHORISED    : { "<tenant>": { "<credential fingerprint>": expires_at_monotonic } }

One tenant : N credentials : 1 response.  The response is stored once per tenant
(responses are identical for every user of a tenant), so adding API tokens to a
tenant does not duplicate it.  What *is* per credential is the
right to read it:

  * A cache entry is served only to a credential that is in the tenant's
    authorised set and whose authorisation has not expired.
  * A credential enters the set only after a real backend call made with it
    succeeded (Instana accepted it).  Its expiry is set at that moment and is
    never extended by cache hits, so a revoked credential stops being served
    after at most the auth TTL (see ``resolve_auth_ttl``).

Tenant identity (see ``cache_identity``):

  * stdio mode : the process-level ``base_url`` (single principal, no set).
  * HTTP mode  : the per-request ``instana-base-url`` header, plus a keyed
                 fingerprint of the ``instana-api-token``.  ``self.base_url`` is
                 empty in HTTP mode, so it cannot be used.  Requests that
                 authenticate with a session or JWT are never cached.

Default TTL: 1800 s (30 minutes) for all catalog types.
Default auth TTL: 300 s (5 minutes), set by the ``INSTANA_CACHE_AUTH_TTL`` env var.

Isolation: an entry is stored as a JSON string and rebuilt on every hit, so a
caller can never hold (or mutate) the object the cache keeps.  One caller
editing a returned list therefore cannot change what the next caller receives,
on a hit or on the miss that filled the entry.  A value that is not
JSON-serialisable is simply not cached.

Memory bound: a store first runs a global sweep of expired entries and
authorisations, but at most once per ``INSTANA_CACHE_SWEEP_INTERVAL`` seconds
(default 60).  Then, if the cache still holds ``INSTANA_CACHE_MAX_ENTRIES``
entries (default 200), it evicts the entries closest to expiry until it fits.
Reads always check expiry themselves, so correctness never depends on the sweep.

TTLs: both are server configuration only and cannot be overridden by a request.
``INSTANA_CACHE_TTL`` sets the entry TTL and ``INSTANA_CACHE_AUTH_TTL`` sets the
authorisation TTL.  Storing over a live entry never shortens its expiry (entries
only; an authorisation is always set from the validating call).

Configuration
-------------
**stdio mode** (local / .bob/mcp.json):
    Cache settings are read from environment variables once at process startup.
    To change them, update the env block in .bob/mcp.json and let Bob restart
    the server — no hot-reload is needed since the server always reboots anyway.

    INSTANA_CACHE_ENABLED  — "false" / "0" / "no"  to disable (default: "true")
    INSTANA_CACHE_TTL      — integer seconds         (default: 1800)
    INSTANA_CACHE_MAX_ENTRIES — max cached responses, integer >= 1 (default: 200)
    INSTANA_CACHE_MAX_ENTRIES_PER_TENANT — max cached responses per tenant, integer >= 1 (default: 50)
    INSTANA_CACHE_MAX_CREDENTIALS_PER_TENANT — max authorised credentials per tenant, integer >= 1 (default: 100)
    INSTANA_CACHE_MAX_TENANTS — max tenants tracked in authorised store, integer >= 1 (default: 1000)
    INSTANA_CACHE_SWEEP_INTERVAL — seconds between global sweeps, >= 0 (default: 60)
    INSTANA_CACHE_AUTH_TTL — seconds a validated credential may read the cache, >= 0 (default: 300)

**streamable-http mode** (internal / production):
    The same env vars set the process-level defaults at startup.  In addition,
    every individual request can disable caching via an HTTP header — consistent
    with how instana-base-url / instana-api-token already work:

    instana-cache-enabled  — "false" / "0" / "no"  to disable for this request

    The header takes precedence over the process default, so you can flip
    caching on or off on the very next request without any restart.
"""

import functools
import hashlib
import hmac
import inspect
import json
import logging
import os
import time
from typing import Any, Callable, Dict, NamedTuple, Optional, Tuple

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Defaults & process-level config (set once at startup from env vars)
# ---------------------------------------------------------------------------

DEFAULT_CATALOG_TTL: int = 1800  # 30 minutes
DEFAULT_AUTH_TTL: int = 300  # 5 minutes: how long a validated credential may read cache entries
DEFAULT_MAX_ENTRIES: int = 200  # upper bound on cached responses (each is ~150-300 KB)
DEFAULT_MAX_ENTRIES_PER_TENANT: int = 50  # per-tenant quota to prevent cross-tenant eviction
DEFAULT_MAX_CREDENTIALS_PER_TENANT: int = 100  # upper bound on authorised credentials per tenant
DEFAULT_MAX_TENANTS: int = 1000  # upper bound on distinct tenants tracked in authorised store
DEFAULT_SWEEP_INTERVAL: int = 60  # seconds between global sweeps of expired items

# Process-level defaults — read from env vars at import time.
# In stdio mode these are the only values used.
# In http mode they serve as fallback when no per-request header is supplied.
def _parse_enabled(raw: str) -> bool:
    return raw.strip().lower() not in ("false", "0", "no")


def _parse_ttl(raw: str, fallback: int) -> int:
    try:
        return max(0, int(raw.strip()))
    except (ValueError, TypeError):
        logger.warning(
            "Invalid TTL value '%s' — using %ds", raw, fallback
        )
        return fallback


def _parse_positive_int(raw: str, default: int, name: str) -> int:
    try:
        value = int(raw.strip())
    except (ValueError, TypeError):
        value = 0
    if value < 1:
        logger.warning(
            "Invalid %s '%s' — using %d", name, raw, default
        )
        return default
    return value


_process_cache_enabled: bool = _parse_enabled(
    os.getenv("INSTANA_CACHE_ENABLED", "true")
)
_process_cache_ttl: int = _parse_ttl(
    os.getenv("INSTANA_CACHE_TTL", ""),
    DEFAULT_CATALOG_TTL,
) if os.getenv("INSTANA_CACHE_TTL", "").strip() else DEFAULT_CATALOG_TTL
_max_entries: int = _parse_positive_int(
    os.getenv("INSTANA_CACHE_MAX_ENTRIES", str(DEFAULT_MAX_ENTRIES)),
    DEFAULT_MAX_ENTRIES,
    "INSTANA_CACHE_MAX_ENTRIES",
)
_max_entries_per_tenant: int = _parse_positive_int(
    os.getenv("INSTANA_CACHE_MAX_ENTRIES_PER_TENANT", str(DEFAULT_MAX_ENTRIES_PER_TENANT)),
    DEFAULT_MAX_ENTRIES_PER_TENANT,
    "INSTANA_CACHE_MAX_ENTRIES_PER_TENANT",
)
_max_credentials_per_tenant: int = _parse_positive_int(
    os.getenv("INSTANA_CACHE_MAX_CREDENTIALS_PER_TENANT", str(DEFAULT_MAX_CREDENTIALS_PER_TENANT)),
    DEFAULT_MAX_CREDENTIALS_PER_TENANT,
    "INSTANA_CACHE_MAX_CREDENTIALS_PER_TENANT",
)
_max_tenants: int = _parse_positive_int(
    os.getenv("INSTANA_CACHE_MAX_TENANTS", str(DEFAULT_MAX_TENANTS)),
    DEFAULT_MAX_TENANTS,
    "INSTANA_CACHE_MAX_TENANTS",
)


def _env_seconds(name: str, default: int) -> int:
    """Non-negative integer seconds from env var *name*; *default* when unset or invalid."""
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = -1
    if value < 0:
        logger.warning("Invalid %s '%s' — using %d", name, raw, default)
        return default
    return value


_sweep_interval: int = _env_seconds("INSTANA_CACHE_SWEEP_INTERVAL", DEFAULT_SWEEP_INTERVAL)
# Seconds a validated credential may read cache entries; bounds the revocation window.
_process_auth_ttl: int = _env_seconds("INSTANA_CACHE_AUTH_TTL", DEFAULT_AUTH_TTL)

logger.debug(
    "Catalog cache process defaults: enabled=%s, ttl=%ds, auth_ttl=%ds, max_entries=%d, "
    "max_entries_per_tenant=%d, max_credentials_per_tenant=%d, max_tenants=%d, "
    "sweep_interval=%ds",
    _process_cache_enabled, _process_cache_ttl, _process_auth_ttl, _max_entries,
    _max_entries_per_tenant, _max_credentials_per_tenant, _max_tenants,
    _sweep_interval,
)


# ---------------------------------------------------------------------------
# Per-request header resolution (http mode only)
# ---------------------------------------------------------------------------

def _resolve_request_overrides() -> Tuple[bool, int]:
    """Read the ``instana-cache-enabled`` header from the current HTTP request, if any.

    Returns:
        (enabled, ttl) — ``enabled`` is the per-request value when the header is
        present in streamable-http mode, otherwise the process default.  ``ttl`` is
        always the process-level ``INSTANA_CACHE_TTL``; a request cannot change it.
    """
    try:
        from fastmcp.server.dependencies import get_http_headers
        headers = get_http_headers()
    except (ImportError, AttributeError, RuntimeError):
        # Not in an HTTP request context (stdio mode or called outside a request)
        return _process_cache_enabled, _process_cache_ttl

    enabled = _process_cache_enabled

    raw_enabled = headers.get("instana-cache-enabled", "").strip()
    if raw_enabled:
        enabled = _parse_enabled(raw_enabled)
        logger.debug(
            "Cache config: instana-cache-enabled header='%s' → enabled=%s",
            raw_enabled, enabled,
        )

    return enabled, _process_cache_ttl


def resolve_auth_ttl() -> int:
    """Seconds a credential stays authorised to read cache entries after Instana accepted it.

    Server configuration only (``INSTANA_CACHE_AUTH_TTL``, default 300 s); a request
    cannot change it.  Deliberately independent of the catalog TTL (default 1800 s)
    so the revocation window stays short by default.
    """
    return _process_auth_ttl


# ---------------------------------------------------------------------------
# Internal store
# ---------------------------------------------------------------------------

_CATALOG_CACHE: Dict[str, Tuple[float, Any]] = {}
# tenant -> { credential fingerprint -> expires_at (monotonic) }
_AUTHORISED: Dict[str, Dict[str, float]] = {}
_CACHE_MISS = object()  # sentinel — distinguishable from None / {} / []
# monotonic time of the last global sweep; None = never (the first store sweeps)
_SWEEP_STATE: Dict[str, Optional[float]] = {"last": None}


def _cache_get(key: str) -> Any:
    """Return the cached value for *key*, or ``_CACHE_MISS`` if absent/expired."""
    entry = _CATALOG_CACHE.get(key)
    if entry is None:
        return _CACHE_MISS
    expires_at, value = entry
    if time.monotonic() > expires_at:
        del _CATALOG_CACHE[key]
        return _CACHE_MISS
    return value


def _sweep_expired() -> None:
    """Drop every expired entry and expired authorisation, read or not.

    Global (all tenants) and unconditional; ``_maybe_sweep`` decides when to run it.
    Always DEBUG-logged, even when nothing was removed, with the time it took.
    """
    started = time.perf_counter()
    now = time.monotonic()
    expired_keys = [k for k, (expires_at, _) in _CATALOG_CACHE.items() if now > expires_at]
    for k in expired_keys:
        del _CATALOG_CACHE[k]
    expired_auth = 0
    for tenant in list(_AUTHORISED):
        credentials = _AUTHORISED[tenant]
        for cred in [c for c, expires_at in credentials.items() if now > expires_at]:
            del credentials[cred]
            expired_auth += 1
        if not credentials:
            del _AUTHORISED[tenant]
    logger.debug(
        "catalog_cache SWEEP  scope=global removed_entries=%d removed_authorisations=%d "
        "entries=%d tenants=%d took_us=%d",
        len(expired_keys), expired_auth, len(_CATALOG_CACHE), len(_AUTHORISED),
        int((time.perf_counter() - started) * 1_000_000),
    )


def _maybe_sweep() -> None:
    """Run the global sweep at most once per ``INSTANA_CACHE_SWEEP_INTERVAL`` seconds."""
    now = time.monotonic()
    last = _SWEEP_STATE["last"]
    if last is not None and now - last < _sweep_interval:
        return
    _SWEEP_STATE["last"] = now
    _sweep_expired()


def _evict_for(key: str) -> None:
    """Make room for *key*: enforce per-tenant and global entry caps."""
    if key in _CATALOG_CACHE:  # overwrite, no growth
        return
    tenant = key.split("|", 1)[0]
    own = [k for k in _CATALOG_CACHE if k.startswith(tenant + "|")]
    if len(own) >= _max_entries_per_tenant:
        victim = min(own, key=lambda k: _CATALOG_CACHE[k][0])
        del _CATALOG_CACHE[victim]
        logger.debug(
            "catalog_cache EVICT  key=%s reason=max_entries_per_tenant(%d) entries=%d",
            victim, _max_entries_per_tenant, len(_CATALOG_CACHE),
        )
    while len(_CATALOG_CACHE) >= _max_entries:
        victim = min(_CATALOG_CACHE, key=lambda k: _CATALOG_CACHE[k][0])
        del _CATALOG_CACHE[victim]
        logger.debug(
            "catalog_cache EVICT  key=%s reason=max_entries(%d) entries=%d",
            victim, _max_entries, len(_CATALOG_CACHE),
        )


def _cache_set(key: str, value: Any, ttl: int) -> None:
    """Store *value* under *key* with a TTL of *ttl* seconds.

    Runs the interval-gated sweep and enforces ``INSTANA_CACHE_MAX_ENTRIES`` first,
    so the cache cannot grow without bound.  The response is replaced with the
    fresh one, but a live entry's expiry is never shortened: a store with a shorter
    TTL cannot cut the lifetime of the tenant's shared entry.
    """
    _maybe_sweep()
    _evict_for(key)
    now = time.monotonic()
    expires_at = now + ttl
    existing = _CATALOG_CACHE.get(key)
    if existing is not None and existing[0] > expires_at:
        logger.debug(
            "catalog_cache KEEP   key=%s reason=longer_expiry_kept existing_left=%ds requested_ttl=%ds",
            key, int(existing[0] - now), ttl,
        )
        expires_at = existing[0]
    _CATALOG_CACHE[key] = (expires_at, value)


def clear_cache() -> None:
    """Remove all entries and authorisations from the catalog cache.

    Intended for use in tests to prevent cross-test cache pollution.
    """
    _CATALOG_CACHE.clear()
    _AUTHORISED.clear()
    _SWEEP_STATE["last"] = None


# ---------------------------------------------------------------------------
# Cache identity (tenant + credential)
# ---------------------------------------------------------------------------

# Random per-process key: fingerprints are only meaningful inside this process
# and cannot be used to confirm a guessed token from a logged cache key.
_FINGERPRINT_KEY: bytes = os.urandom(32)


def _fingerprint(mode: str, secret: str) -> str:
    """Short, non-reversible fingerprint of *secret* (never the raw secret)."""
    digest = hmac.new(
        _FINGERPRINT_KEY, f"{mode}\0{secret}".encode(), hashlib.sha256
    ).hexdigest()
    return f"{mode}:{digest[:16]}"


def _in_http_request_context() -> Optional[bool]:
    try:
        from fastmcp.server.dependencies import get_http_request
        get_http_request()
        return True
    except (ImportError, AttributeError, RuntimeError):
        return False
    except Exception:
        logger.exception("catalog_cache: cannot determine request context")
        return None


class CacheIdentity(NamedTuple):
    """Who a cache call is for.

    ``tenant`` keys the shared response.  ``credential`` is the fingerprint that
    must be in the tenant's authorised set to read it; ``None`` in stdio mode,
    where the single process-level credential needs no per-caller check.
    """
    tenant: str
    credential: Optional[str]


def cache_identity(fallback_base_url: str, is_http_mode: bool = False) -> Optional[CacheIdentity]:
    """Return the tenant and credential for a cache call, or ``None`` to skip caching.

    **stdio mode** (no HTTP request, server not in HTTP mode): the single process-level
    tenant is the identity (*fallback_base_url*) and there is no credential check.

    **HTTP mode**: ``self.base_url`` is empty (the server never hands its own
    credentials to clients) and the tenant and credential arrive per request in
    headers, so both are built from those instead: the normalised
    ``instana-base-url`` and ``<auth mode>:<credential fingerprint>``.
    Only ``instana-api-token`` authentication is cached.  The credential that
    authenticates the request is chosen with the same precedence as
    ``build_instana_api_headers`` (session, then JWT, then API token); when that
    is a session or JWT, caching is skipped for the request.

    Returns ``None`` when in HTTP mode but the tenant or every credential is missing,
    or when the request authenticates with a session or JWT.
    The caller must then bypass the cache (so ``@with_header_auth`` rejects a
    request without credentials, rather than sharing an anonymous entry).
    """
    ctx = _in_http_request_context()
    if ctx is None:
        return None

    if not (is_http_mode or ctx):
        return CacheIdentity(fallback_base_url, None)

    try:
        from fastmcp.server.dependencies import get_http_headers
        headers = get_http_headers()
    except Exception:
        return None

    base_url = (headers.get("instana-base-url") or "").strip().rstrip("/").lower()
    if not base_url:
        return None

    auth_token = headers.get("instana-auth-token")
    csrf_token = headers.get("instana-csrf-token")
    cookie_name = headers.get("instana-cookie-name")
    jwt_token = headers.get("instana-jwt-token")
    api_token = headers.get("instana-api-token")

    if (auth_token and csrf_token and cookie_name) or jwt_token:
        # Session / JWT auth: caching is not supported, always call the backend.
        return None
    if not api_token:
        return None

    return CacheIdentity(base_url, _fingerprint("api", api_token))


# ---------------------------------------------------------------------------
# Authorised-credential set (tenant : N credentials : 1 response)
# ---------------------------------------------------------------------------

def _authorisation_status(identity: CacheIdentity) -> str:
    """Why *identity* may or may not read the cache.

    Returns one of: ``"stdio"`` (single process credential, always allowed),
    ``"ok"`` (validated by Instana, not expired), ``"unknown_tenant"``,
    ``"unknown_credential"`` or ``"expired"`` (the last three mean not authorised).
    An expired authorisation is removed as a side effect.
    """
    if identity.credential is None:  # stdio: single process-level credential
        return "stdio"
    credentials = _AUTHORISED.get(identity.tenant)
    if not credentials:
        return "unknown_tenant"
    expires_at = credentials.get(identity.credential)
    if expires_at is None:
        return "unknown_credential"
    if time.monotonic() > expires_at:
        del credentials[identity.credential]
        if not credentials:
            del _AUTHORISED[identity.tenant]
        return "expired"
    return "ok"


def _authorise(identity: CacheIdentity, auth_ttl: int) -> None:
    """Record that Instana just accepted *identity*'s credential.

    Called only after a successful backend call, never on a cache hit, so the
    expiry cannot slide forward for a credential that has since been revoked.
    """
    if identity.credential is None:
        return
    if identity.tenant not in _AUTHORISED and len(_AUTHORISED) >= _max_tenants:
        victim_tenant = min(
            _AUTHORISED,
            key=lambda t: max(_AUTHORISED[t].values()) if _AUTHORISED[t] else 0,
        )
        del _AUTHORISED[victim_tenant]
        logger.debug(
            "catalog_cache EVICT_TENANT tenant=%s reason=max_tenants(%d) tenants=%d",
            victim_tenant, _max_tenants, len(_AUTHORISED),
        )
    creds = _AUTHORISED.setdefault(identity.tenant, {})
    if identity.credential not in creds and len(creds) >= _max_credentials_per_tenant:
        victim_cred = min(creds, key=lambda c: creds[c])
        del creds[victim_cred]
        logger.debug(
            "catalog_cache EVICT_CREDENTIAL tenant=%s cred=%s reason=max_credentials_per_tenant(%d) creds=%d",
            identity.tenant, victim_cred, _max_credentials_per_tenant, len(creds),
        )
    creds[identity.credential] = time.monotonic() + auth_ttl


# ---------------------------------------------------------------------------
# Debug logging
#
# Every cache decision is one DEBUG line starting with ``catalog_cache`` so a
# single ``grep catalog_cache`` shows the full story of a request:
#
#   catalog_cache MISS   key=... reason=<why> tenant=... cred=...
#   catalog_cache HIT    key=... tenant=... cred=... entry_ttl_left=Ns auth_left=Ns
#   catalog_cache STORE  key=... entry_ttl=Ns auth_ttl=Ns authorised_credentials=N ...
#   catalog_cache SKIP   key=... reason=error_result ...
#   catalog_cache BYPASS reason=... fn=...
# ---------------------------------------------------------------------------


def _who(identity: CacheIdentity) -> str:
    """``tenant=... cred=...`` for log lines (cred is a keyed hash, never the secret)."""
    return f"tenant={identity.tenant} cred={identity.credential or 'stdio'}"


def cache_lookup(identity: CacheIdentity, key: str) -> Any:
    """Return the shared entry for *key* if *identity* is authorised, else ``_CACHE_MISS``."""
    status = _authorisation_status(identity)
    if status not in ("ok", "stdio"):
        logger.debug(
            "catalog_cache MISS   key=%s reason=not_authorised(%s) %s",
            key, status, _who(identity),
        )
        return _CACHE_MISS

    present = key in _CATALOG_CACHE
    value = _cache_get(key)
    if value is _CACHE_MISS:
        logger.debug(
            "catalog_cache MISS   key=%s reason=%s %s",
            key, "entry_expired" if present else "no_entry", _who(identity),
        )
        return _CACHE_MISS

    now = time.monotonic()
    auth_expires = _AUTHORISED.get(identity.tenant, {}).get(identity.credential or "")
    logger.debug(
        "catalog_cache HIT    key=%s %s entry_ttl_left=%ds auth_left=%s",
        key, _who(identity), int(_CATALOG_CACHE[key][0] - now),
        f"{int(auth_expires - now)}s" if auth_expires is not None else "n/a",
    )
    # The entry is a JSON string: rebuild it so every caller gets its own objects.
    return json.loads(value)


def cache_store(identity: CacheIdentity, key: str, value: Any, ttl: int, auth_ttl: int) -> None:
    """Store the response once for the tenant and authorise the credential that fetched it.

    The value is kept as a JSON string, never as the caller's object, so nothing the
    caller does to *value* afterwards can reach the cache.  A value that cannot be
    serialised is not cached, and nobody is authorised for it.
    """
    try:
        snapshot = json.dumps(value)
    except (TypeError, ValueError) as exc:
        logger.debug(
            "catalog_cache SKIP   key=%s reason=not_serialisable(%s) %s",
            key, type(exc).__name__, _who(identity),
        )
        return
    _cache_set(key, snapshot, ttl)
    _authorise(identity, auth_ttl)
    logger.debug(
        "catalog_cache STORE  key=%s %s entry_ttl=%ds auth_ttl=%s authorised_credentials=%d entries=%d",
        key, _who(identity), ttl,
        f"{auth_ttl}s" if identity.credential is not None else "n/a",
        len(_AUTHORISED.get(identity.tenant, {})), len(_CATALOG_CACHE),
    )


def cache_key(identity: CacheIdentity, *parts: str) -> str:
    """Build the shared key: tenant first, so one entry serves all of its credentials."""
    return "|".join((str(identity.tenant), *parts))


# ---------------------------------------------------------------------------
# Public decorator
# ---------------------------------------------------------------------------

def ttl_cached(ttl: Optional[int] = None, key_args: Tuple[str, ...] = ()):
    """Cache the return value of a catalog method.

    Must be applied **inside** ``@with_header_auth`` so credentials are
    validated (header presence/format, fail-closed in HTTP mode) before any
    cache read, hit or miss.  Error responses (dicts containing an
    ``"error"`` key) and elicitation responses (``"elicitation_needed"``, returned
    before any Instana call) are never cached, and never authorise a credential,
    so a transient failure cannot poison the store and an unvalidated token
    cannot be authorised.

    On every call the decorator:
      1. Resolves the effective ``enabled`` and ``ttl`` for this call:
           - In **http mode**: checks the ``instana-cache-enabled`` request
             header; falls back to the process default.  The TTL always comes
             from ``INSTANA_CACHE_TTL``.
           - In **stdio mode**: uses the process-level env-var defaults directly.
      2. Logs at DEBUG the current cache state (enabled/disabled, effective TTL).
      3. Returns the cached value on a HIT, calls through on a MISS or BYPASS.
         A HIT needs both a live entry for the tenant and an unexpired
         authorisation for the calling credential; a credential not yet
         authorised is a MISS even when the entry exists.

    Args:
        ttl:      Seconds to keep the cached result.  ``None`` (default) defers
                  to the process-level ``INSTANA_CACHE_TTL`` (default 1800 s),
                  resolved at call time.  Pass an explicit value only when a
                  specific method needs a different TTL regardless of config.
        key_args: Names of parameters — beyond the tenant/credential
                  identity (see ``cache_identity``) — that make cache entries
                  distinct for the same method.  The call is bound to the
                  method signature, so positional and keyword arguments both
                  count and a default value equals passing it explicitly.
                  A name that is not a parameter raises ``TypeError`` when the
                  decorator is applied (unless the method takes ``**kwargs``).
                  Example: ``("beacon_type", "use_case")`` for tag-catalog calls.

    Example::

        @with_header_auth(InfrastructureCatalogApi)
        @ttl_cached(key_args=("plugin",))
        async def get_infrastructure_catalog_metrics(self, plugin, ...):
            ...
    """
    def decorator(fn: Callable) -> Callable:
        sig = inspect.signature(fn)
        has_var_kw = any(p.kind is p.VAR_KEYWORD for p in sig.parameters.values())
        unknown = [a for a in key_args if a not in sig.parameters]
        if unknown and not has_var_kw:
            raise TypeError(f"{fn.__name__}: key_args {unknown} are not parameters")

        @functools.wraps(fn)
        async def wrapper(self, *args, **kwargs):
            # Step 1 — resolve enabled + ttl for this call
            cache_enabled, effective_ttl = _resolve_request_overrides()

            # Explicit ttl= on the decorator always wins over dynamic config
            if ttl is not None:
                effective_ttl = ttl

            # Step 2 — debug log: current state for this call
            logger.debug(
                "ttl_cached [%s] caching=%s ttl=%ds",
                fn.__name__,
                "ENABLED" if cache_enabled else "DISABLED",
                effective_ttl,
            )

            # Step 3 — bypass entirely when caching is disabled or TTL <= 0
            if not cache_enabled or effective_ttl <= 0:
                logger.debug(
                    "catalog_cache BYPASS reason=%s fn=%s",
                    "caching_disabled" if not cache_enabled else "ttl_zero",
                    fn.__name__,
                )
                return await fn(self, *args, **kwargs)

            # Step 4 — build cache key from tenant + credential identity
            identity = cache_identity(
                getattr(self, "base_url", ""),
                is_http_mode=getattr(self, "is_http_mode", False) is True,
            )
            if identity is None:
                # HTTP request without tenant/credential headers: never share an
                # anonymous entry — let @with_header_auth reject the request.
                logger.debug(
                    "catalog_cache BYPASS reason=no_tenant_or_credential fn=%s",
                    fn.__name__,
                )
                return await fn(self, *args, **kwargs)

            try:
                bound = sig.bind_partial(self, *args, **kwargs)
            except TypeError:
                # Arguments the method itself would reject: let it raise its own error.
                return await fn(self, *args, **kwargs)
            bound.apply_defaults()
            values = dict(bound.arguments)
            for p in sig.parameters.values():  # flatten **kwargs into the lookup
                if p.kind is p.VAR_KEYWORD:
                    values.update(values.pop(p.name, {}))
            key = cache_key(
                identity, fn.__name__, *(str(values.get(a, "")) for a in key_args)
            )

            # Step 5 — check store (needs a live entry AND an authorised credential).
            # cache_lookup logs the HIT or MISS (with the reason) itself.
            cached = cache_lookup(identity, key)
            if cached is not _CACHE_MISS:
                return cached

            result = await fn(self, *args, **kwargs)

            # Never cache error or elicitation responses — transient failures must
            # not persist, and a response produced without a successful Instana
            # call (e.g. a missing-parameter prompt) must not authorise the
            # credential.
            if not (isinstance(result, dict) and ("error" in result or "elicitation_needed" in result)):
                cache_store(identity, key, result, effective_ttl, resolve_auth_ttl())
            else:
                logger.debug(
                    "catalog_cache SKIP   key=%s reason=error_or_elicitation_result "
                    "(not stored, credential not authorised) %s",
                    key, _who(identity),
                )

            return result
        return wrapper
    return decorator

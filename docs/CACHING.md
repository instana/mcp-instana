# Catalog Response Caching

The server caches Instana catalog API responses (metrics and tags) in memory to avoid repeated round-trips during analysis workflows. Catalog data is stable within a tenant and changes only when new integrations are deployed, so cached responses are safe to reuse until their TTL expires.

- **Default TTL:** 1800 seconds (30 minutes).
- **Isolation:** each combination of Instana base URL, operation, and operation parameters has its own cache entry, so different tenants (base URLs) never share cached data.
- **Errors are never cached:** a transient failure cannot poison the cache.
- **Scope:** the cache is in-process. It is not shared between server instances and is cleared when the server restarts.
- **Not cached:** the infrastructure plugin list (`get_infrastructure_catalog_plugins`) and all non-catalog calls (traces, events, metrics queries, and so on).

## Table of Contents

- [Cached Catalog Operations](#cached-catalog-operations)
- [Configuration Options](#configuration-options)
- [Stdio Mode](#stdio-mode)
- [Streamable HTTP Mode](#streamable-http-mode)
  - [Setting Cache Headers in the MCP Client Config](#setting-cache-headers-in-the-mcp-client-config)
  - [Disabling Caching for a Client](#disabling-caching-for-a-client)
- [Verifying Cache Behavior](#verifying-cache-behavior)

## Cached Catalog Operations

| Domain | Operation | Cache key parameters |
|---|---|---|
| Application | Get metric catalog | — |
| Application | Get tag catalog | `use_case`, `data_source` |
| Website | Get metrics catalog | — |
| Website | Get tag catalog | `beacon_type`, `use_case` |
| Mobile App | Get metric catalog | — |
| Mobile App | Get tag catalog | `beacon_type`, `use_case` |
| Synthetic | Get metrics catalog | — |
| Synthetic | Get tag catalog | `use_case` |
| Infrastructure | Get metrics catalog | `plugin`, `filter` |
| Infrastructure | Get tag catalog | `plugin` |

Two calls to the same operation share a cache entry only if the Instana base URL and all of their cache key parameters match.

## Configuration Options

| Setting | Environment variable | HTTP header (streamable HTTP only) | Default |
|---|---|---|---|
| Enable or disable caching | `INSTANA_CACHE_ENABLED` | `instana-cache-enabled` | enabled |
| Time-to-live in seconds | `INSTANA_CACHE_TTL` | | `1800` |

- Caching is **disabled** when the value is `false`, `0`, or `no` (case-insensitive). Any other value, including an empty one, keeps caching **enabled**.
- The TTL must be an integer number of seconds. An invalid value is logged as a warning and ignored: an invalid `INSTANA_CACHE_TTL` falls back to `1800`. Negative values are treated as `0`.
- Environment variables set the process-level defaults and are read once at startup.
- Headers apply per request and take precedence over the process-level defaults.
- The TTL is applied when an entry is written. Changing the TTL later does not shorten or extend entries that are already cached.
- Disabling caching (by environment variable or header) bypasses the cache for that call. It does not clear entries that are already stored.

## Stdio Mode

In stdio mode only the environment variables are used, because there are no HTTP requests to carry headers. Changes take effect when the server process restarts.

```bash
# Disable caching entirely
export INSTANA_CACHE_ENABLED=false

# Override the TTL to 5 minutes (default: 1800)
export INSTANA_CACHE_TTL=300

# Cap on cached responses (default: 200, must be an integer >= 1)
export INSTANA_CACHE_MAX_ENTRIES=200

# Per-tenant quota for cached responses (default: 50, integer >= 1)
export INSTANA_CACHE_MAX_ENTRIES_PER_TENANT=50

# Max authorised credentials tracked per tenant (default: 100, integer >= 1)
export INSTANA_CACHE_MAX_CREDENTIALS_PER_TENANT=100

# Max distinct tenants tracked in authorised store (default: 1000, integer >= 1)
export INSTANA_CACHE_MAX_TENANTS=1000

# Seconds between global sweeps of expired items (default: 60, 0 = sweep on every store)
export INSTANA_CACHE_SWEEP_INTERVAL=60

# Seconds a validated credential may read the cache (default: 300, integer >= 0)
export INSTANA_CACHE_AUTH_TTL=300
```

To set these persistently for a client such as Bob, add them to the `env` block of the server entry in the MCP config file (for example `.bob/mcp.json`). The client restarts the server when the configuration changes.

```json
{
  "mcpServers": {
    "Instana MCP Server": {
      "command": "mcp-instana",
      "args": ["--transport", "stdio"],
      "env": {
        "INSTANA_BASE_URL": "https://your-instana-instance.instana.io",
        "INSTANA_API_TOKEN": "your_instana_api_token",
        "INSTANA_CACHE_ENABLED": "true",
        "INSTANA_CACHE_TTL": "1800"
      }
    }
  }
}
```

## Streamable HTTP Mode

The environment variables above still set the server-wide defaults. In addition, each HTTP request can override them with headers, so caching can be turned on or off, or the TTL changed, without restarting the server.

```text
instana-cache-enabled: false
```

### Setting Cache Headers in the MCP Client Config

To apply cache settings to every request from a client, add the headers alongside the existing Instana headers. The key used for the server address (`url`, `httpURL`, and so on) depends on your MCP client; see the [client-specific guides](./mcp-clients/) for the correct format.

```json
{
  "mcpServers": {
    "Instana MCP Server": {
      "url": "http://localhost:8080/mcp/",
      "headers": {
        "instana-base-url": "https://your-instana-instance.example.com",
        "instana-api-token": "YOUR_API_TOKEN",
        "instana-cache-enabled": "true"
      }
    }
  }
}
```

### Disabling Caching for a Client

To bypass the cache for a specific client connection, add `instana-cache-enabled` with the value `false` :

```json
{
  "mcpServers": {
    "Instana MCP Server": {
      "url": "http://localhost:8080/mcp/",
      "headers": {
        "instana-base-url": "https://your-instana-instance.example.com",
        "instana-api-token": "YOUR_API_TOKEN",
        "instana-cache-enabled": "false"
      }
    }
  }
}
```

## Verifying Cache Behavior

Start the server with debug logging (`--debug` or `--log-level DEBUG`). On every cached catalog call the server then logs the effective cache state (enabled or disabled, and the TTL), followed by whether the call was a cache `HIT`, a `MISS`, or a `BYPASS` because caching is disabled. Example output:

```text
ttl_cached [get_application_tag_catalog] caching=ENABLED ttl=1800s
ttl_cached MISS key=https://your-instana-instance.instana.io|get_application_tag_catalog|...
```

Repeating the same call should log `HIT` until the TTL expires.

## Tenants, credentials and authentication (streamable-http mode)

Catalog responses are identical for every user of a tenant, so one response is stored per tenant (`instana-base-url`) and shared by all of its API tokens (`instana-api-token`). Requests that authenticate with a session or a JWT are never cached: they always call Instana. Access to the shared response is controlled separately:

- `@with_header_auth` runs **before** the cache on every catalog call. A request with missing or malformed credentials is rejected before any cache read.
- A credential may read cached entries only after Instana has accepted it on a real call. That authorisation lasts **300 seconds** by default and is **not extended by cache hits**, so a revoked or expired credential stops being served after at most that long, then goes back to Instana, which rejects it.
- The authorisation lifetime is set by the `INSTANA_CACHE_AUTH_TTL` env var (default 300 seconds) and cannot be changed per request. It is independent of the 30-minute catalog TTL.
- The server never stores raw credentials: they are kept as a keyed hash that is meaningless outside the process.
- In stdio mode there is a single process-level credential, so no per-credential check applies.

If the caller sends no tenant or no usable credential, the cache is bypassed and the request is rejected by authentication.

**Isolation.** An entry is kept as a JSON string and rebuilt on every hit, so a caller that edits
a returned list or dict cannot change what the next caller receives. A hit costs about 1 ms for a
~270 KB catalog. A response that is not JSON-serialisable is returned but not cached.

**Memory bound & Multi-tenant Quotas.** Each cached response is roughly 150-300 KB (the JSON string; a parsed copy would
take about three times that).
- **Sweep.** A store runs a global sweep of expired entries and authorisations, but at most once per `INSTANA_CACHE_SWEEP_INTERVAL` seconds. Reads always check expiry themselves, so a skipped sweep never serves stale data. It only frees memory.
- **Per-Tenant Quota & Cap.** When storing an entry, if the calling tenant has reached `INSTANA_CACHE_MAX_ENTRIES_PER_TENANT` (default: 50), that tenant's oldest entry is evicted first before global eviction occurs. If the cache still exceeds `INSTANA_CACHE_MAX_ENTRIES` (default: 200), entries closest to expiry across all tenants are evicted to make room.
- **Authorised Store Bounds.** The authorised credentials store is bounded by `INSTANA_CACHE_MAX_CREDENTIALS_PER_TENANT` (default: 100 credentials per tenant) and `INSTANA_CACHE_MAX_TENANTS` (default: 1000 tenants). When either limit is exceeded, the oldest entry is dropped immediately.
- These are process-level settings, with no per-request header.

## Cache TTLs

| | Default | Env var |
|---|---|---|
| **Entry TTL**: how long the shared response stays cached | 1800 s | `INSTANA_CACHE_TTL` |
| **Auth TTL**: how long a validated credential may read the cache | 300 s | `INSTANA_CACHE_AUTH_TTL` |

- Both TTLs are server configuration only. A request cannot override them, and neither value is clamped.
- An invalid value falls back to the default, with a warning.
- Storing a response over a live entry never shortens that entry's expiry. The credential's authorisation is not treated this way: it is always set from the validating call.
- The auth TTL bounds how long a revoked token can keep reading the cache. Raising `INSTANA_CACHE_AUTH_TTL` lengthens that window.
"""
Unit tests for src/core/catalog_cache.py

Covers:
  - _cache_get / _cache_set  : store, hit, miss, expiry, sentinel identity
  - clear_cache               : full store wipe
  - ttl_cached decorator      : cache hit, cache miss, error not cached,
                                key isolation by base_url / method / key_args,
                                functools.wraps preservation, no-key_args path,
                                zero-TTL immediate expiry
"""

import asyncio
import os
import sys
import time
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

# Import the real decorator at collection time: other test modules replace
# ``src.core.utils`` in sys.modules with a mock, which would turn a lazy import
# inside a test into a no-op decorator.
from src.core.catalog_cache import (
    _AUTHORISED,
    _CACHE_MISS,
    _CATALOG_CACHE,
    DEFAULT_AUTH_TTL,
    DEFAULT_CATALOG_TTL,
    DEFAULT_MAX_CREDENTIALS_PER_TENANT,
    DEFAULT_MAX_ENTRIES,
    DEFAULT_MAX_ENTRIES_PER_TENANT,
    DEFAULT_MAX_TENANTS,
    CacheIdentity,
    _authorise,
    _cache_get,
    _cache_set,
    _parse_positive_int,
    cache_identity,
    clear_cache,
    resolve_auth_ttl,
    ttl_cached,
)
from src.core.utils import with_header_auth

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_client(base_url: str = "https://tenant.instana.io"):
    """Return a minimal object that looks like a catalog client."""
    obj = MagicMock()
    obj.base_url = base_url
    return obj


async def _identity(self, *args, **kwargs):
    """Async function that returns whatever keyword arg 'result' is set to."""
    return kwargs.get("result", {"data": "fresh"})


# ---------------------------------------------------------------------------
# _cache_get / _cache_set
# ---------------------------------------------------------------------------

class TestCacheGetSet(unittest.TestCase):

    def setUp(self):
        clear_cache()

    # -- set then get --

    def test_set_and_get_returns_value(self):
        _cache_set("k1", {"metrics": ["cpu"]}, ttl=60)
        result = _cache_get("k1")
        self.assertEqual(result, {"metrics": ["cpu"]})

    def test_get_absent_key_returns_sentinel(self):
        result = _cache_get("does_not_exist")
        self.assertIs(result, _CACHE_MISS)

    def test_sentinel_is_not_none(self):
        """_CACHE_MISS must be distinguishable from None, {}, and []."""
        self.assertIsNot(_CACHE_MISS, None)
        self.assertIsNot(_CACHE_MISS, {})
        self.assertIsNot(_CACHE_MISS, [])

    # -- expiry --

    def test_expired_entry_returns_sentinel(self):
        _cache_set("k_exp", {"data": "old"}, ttl=0)
        # TTL=0 means expires_at = now; sleeping even 0.01 s guarantees expiry
        time.sleep(0.01)
        result = _cache_get("k_exp")
        self.assertIs(result, _CACHE_MISS)

    def test_expired_entry_is_deleted_from_store(self):
        _cache_set("k_del", {"data": "old"}, ttl=0)
        time.sleep(0.01)
        _cache_get("k_del")  # triggers deletion
        self.assertNotIn("k_del", _CATALOG_CACHE)

    def test_non_expired_entry_is_retained(self):
        _cache_set("k_live", {"data": "alive"}, ttl=60)
        _cache_get("k_live")
        self.assertIn("k_live", _CATALOG_CACHE)

    # -- overwrite --

    def test_set_overwrites_existing_entry(self):
        _cache_set("k_ow", "first", ttl=60)
        _cache_set("k_ow", "second", ttl=60)
        self.assertEqual(_cache_get("k_ow"), "second")

    # -- various value types --

    def test_caches_list(self):
        _cache_set("list_key", [1, 2, 3], ttl=60)
        self.assertEqual(_cache_get("list_key"), [1, 2, 3])

    def test_caches_none(self):
        _cache_set("none_key", None, ttl=60)
        result = _cache_get("none_key")
        # None is a valid cached value — should NOT return _CACHE_MISS
        self.assertIsNot(result, _CACHE_MISS)
        self.assertIsNone(result)

    def test_caches_empty_dict(self):
        _cache_set("empty_dict", {}, ttl=60)
        result = _cache_get("empty_dict")
        self.assertIsNot(result, _CACHE_MISS)
        self.assertEqual(result, {})


# ---------------------------------------------------------------------------
# clear_cache
# ---------------------------------------------------------------------------

class TestClearCache(unittest.TestCase):

    def setUp(self):
        clear_cache()

    def test_clear_removes_all_entries(self):
        _cache_set("a", 1, ttl=60)
        _cache_set("b", 2, ttl=60)
        clear_cache()
        self.assertEqual(len(_CATALOG_CACHE), 0)

    def test_clear_on_empty_store_is_safe(self):
        clear_cache()  # already empty
        clear_cache()  # must not raise
        self.assertEqual(len(_CATALOG_CACHE), 0)

    def test_get_after_clear_returns_sentinel(self):
        _cache_set("k", "v", ttl=60)
        clear_cache()
        self.assertIs(_cache_get("k"), _CACHE_MISS)


# ---------------------------------------------------------------------------
# ttl_cached decorator
# ---------------------------------------------------------------------------

class TestTtlCached(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        clear_cache()

    # -- basic miss → set → hit --

    async def test_first_call_is_a_miss_and_calls_fn(self):
        call_count = 0

        @ttl_cached(ttl=60)
        async def method(self, **kwargs):
            nonlocal call_count
            call_count += 1
            return {"data": "fresh"}

        client = _make_client()
        result = await method(client)
        self.assertEqual(result, {"data": "fresh"})
        self.assertEqual(call_count, 1)

    async def test_second_call_hits_cache_and_skips_fn(self):
        call_count = 0

        @ttl_cached(ttl=60)
        async def method(self, **kwargs):
            nonlocal call_count
            call_count += 1
            return {"data": "fresh"}

        client = _make_client()
        await method(client)
        result = await method(client)
        self.assertEqual(result, {"data": "fresh"})
        self.assertEqual(call_count, 1)  # fn called only once

    # -- error responses never cached --

    async def test_error_response_is_not_cached(self):
        call_count = 0

        @ttl_cached(ttl=60)
        async def method(self, **kwargs):
            nonlocal call_count
            call_count += 1
            return {"error": "something went wrong"}

        client = _make_client()
        await method(client)
        await method(client)
        self.assertEqual(call_count, 2)  # called both times — error not stored

    async def test_error_response_is_returned_to_caller(self):
        @ttl_cached(ttl=60)
        async def method(self, **kwargs):
            return {"error": "boom"}

        client = _make_client()
        result = await method(client)
        self.assertEqual(result, {"error": "boom"})

    async def test_non_error_dict_is_cached(self):
        """A dict without 'error' key must be cached normally."""
        call_count = 0

        @ttl_cached(ttl=60)
        async def method(self, **kwargs):
            nonlocal call_count
            call_count += 1
            return {"metrics": ["cpu"]}

        client = _make_client()
        await method(client)
        await method(client)
        self.assertEqual(call_count, 1)

    # -- key isolation by base_url --

    async def test_different_base_urls_get_independent_cache_entries(self):
        call_count = 0

        @ttl_cached(ttl=60)
        async def method(self, **kwargs):
            nonlocal call_count
            call_count += 1
            return {"data": self.base_url}

        client_a = _make_client("https://tenant-a.instana.io")
        client_b = _make_client("https://tenant-b.instana.io")

        result_a = await method(client_a)
        result_b = await method(client_b)

        self.assertEqual(result_a["data"], "https://tenant-a.instana.io")
        self.assertEqual(result_b["data"], "https://tenant-b.instana.io")
        self.assertEqual(call_count, 2)  # two separate API calls

    # -- key isolation by key_args --

    async def test_different_key_arg_values_get_independent_entries(self):
        call_count = 0

        @ttl_cached(ttl=60, key_args=("beacon_type", "use_case"))
        async def method(self, beacon_type="", use_case="", **kwargs):
            nonlocal call_count
            call_count += 1
            return {"bt": beacon_type, "uc": use_case}

        client = _make_client()
        r1 = await method(client, beacon_type="PAGELOAD", use_case="GROUPING")
        r2 = await method(client, beacon_type="ERROR",    use_case="GROUPING")
        r3 = await method(client, beacon_type="PAGELOAD", use_case="FILTERING")

        self.assertEqual(call_count, 3)
        self.assertEqual(r1, {"bt": "PAGELOAD", "uc": "GROUPING"})
        self.assertEqual(r2, {"bt": "ERROR",    "uc": "GROUPING"})
        self.assertEqual(r3, {"bt": "PAGELOAD", "uc": "FILTERING"})

    async def test_same_key_args_returns_cached_result(self):
        call_count = 0

        @ttl_cached(ttl=60, key_args=("plugin",))
        async def method(self, plugin="", **kwargs):
            nonlocal call_count
            call_count += 1
            return {"plugin": plugin}

        client = _make_client()
        await method(client, plugin="host")
        await method(client, plugin="host")
        self.assertEqual(call_count, 1)

    async def test_absent_key_arg_uses_empty_string(self):
        """If a key_arg is not in kwargs it should not raise; uses '' in key."""
        @ttl_cached(ttl=60, key_args=("missing_param",))
        async def method(self, **kwargs):
            return {"ok": True}

        client = _make_client()
        result = await method(client)
        self.assertEqual(result, {"ok": True})

    # -- key built from the bound signature (positional, defaults, import-time check) --

    async def test_positional_arguments_are_part_of_the_key(self):
        call_count = 0

        @ttl_cached(ttl=60, key_args=("plugin",))
        async def method(self, plugin, **kwargs):
            nonlocal call_count
            call_count += 1
            return {"plugin": plugin}

        client = _make_client()
        host = await method(client, "host")
        jvm = await method(client, "jvm")
        self.assertEqual((host, jvm), ({"plugin": "host"}, {"plugin": "jvm"}))
        self.assertEqual(call_count, 2)
        await method(client, "host")
        self.assertEqual(call_count, 2)  # second "host" is a hit

    async def test_positional_and_keyword_calls_share_one_entry(self):
        call_count = 0

        @ttl_cached(ttl=60, key_args=("plugin",))
        async def method(self, plugin, **kwargs):
            nonlocal call_count
            call_count += 1
            return {"plugin": plugin}

        client = _make_client()
        await method(client, "host")
        await method(client, plugin="host")
        self.assertEqual(call_count, 1)

    async def test_default_value_equals_passing_it_explicitly(self):
        call_count = 0

        @ttl_cached(ttl=60, key_args=("view",))
        async def method(self, view="planner", **kwargs):
            nonlocal call_count
            call_count += 1
            return {"view": view}

        client = _make_client()
        await method(client)
        await method(client, view="planner")
        self.assertEqual(call_count, 1)
        full = await method(client, view="full")
        self.assertEqual(full, {"view": "full"})
        self.assertEqual(call_count, 2)

    async def test_kwargs_swallowed_by_var_keyword_still_key(self):
        call_count = 0

        @ttl_cached(ttl=60, key_args=("use_case",))
        async def method(self, **kwargs):
            nonlocal call_count
            call_count += 1
            return kwargs

        client = _make_client()
        await method(client, use_case="A")
        await method(client, use_case="B")
        self.assertEqual(call_count, 2)

    def test_unknown_key_arg_fails_at_decoration_time(self):
        with self.assertRaises(TypeError) as ctx:
            @ttl_cached(ttl=60, key_args=("plugn",))
            async def method(self, plugin):
                return {}
        self.assertIn("plugn", str(ctx.exception))

    def test_unknown_key_arg_allowed_when_method_takes_var_keyword(self):
        @ttl_cached(ttl=60, key_args=("anything",))
        async def method(self, **kwargs):
            return {}

        self.assertTrue(callable(method))

    async def test_bad_call_signature_raises_the_methods_own_error(self):
        @ttl_cached(ttl=60, key_args=("plugin",))
        async def method(self, plugin):
            return {"plugin": plugin}

        with self.assertRaises(TypeError):
            await method(_make_client(), "a", "b")

    # -- TTL expiry via decorator --

    async def test_expired_cache_entry_triggers_fresh_call(self):
        call_count = 0

        @ttl_cached(ttl=0)  # expires immediately / bypasses cache
        async def method(self, **kwargs):
            nonlocal call_count
            call_count += 1
            return {"call": call_count}

        client = _make_client()
        await method(client)
        await method(client)
        self.assertEqual(call_count, 2)
        self.assertEqual(_CATALOG_CACHE, {})
        self.assertEqual(_AUTHORISED, {})

    async def test_ttl_zero_does_not_authorise_credential_or_store_entry(self):
        call_count = 0

        @ttl_cached(ttl=0)
        async def method(self, **kwargs):
            nonlocal call_count
            call_count += 1
            return {"call": call_count}

        client = _make_client(base_url="")
        client.is_http_mode = True
        hdrs = {"instana-base-url": "https://a.instana.io", "instana-api-token": "tok"}
        with _HttpRequest(**hdrs):
            await method(client)
        self.assertEqual(call_count, 1)
        self.assertEqual(_CATALOG_CACHE, {})
        self.assertEqual(_AUTHORISED, {})

    # -- no key_args (global per base_url) --

    async def test_no_key_args_shares_cache_across_param_variations(self):
        """With key_args=(), all calls for the same client share one cache slot."""
        call_count = 0

        @ttl_cached(ttl=60)  # key_args defaults to ()
        async def method(self, view="planner", **kwargs):
            nonlocal call_count
            call_count += 1
            return {"view": view}

        client = _make_client()
        await method(client, view="planner")
        await method(client, view="full")  # different param, same cache slot
        self.assertEqual(call_count, 1)

    # -- functools.wraps --

    async def test_decorator_preserves_function_name(self):
        @ttl_cached(ttl=60)
        async def my_catalog_method(self, **kwargs):
            """Original docstring."""
            return {}

        self.assertEqual(my_catalog_method.__name__, "my_catalog_method")

    async def test_decorator_preserves_docstring(self):
        @ttl_cached(ttl=60)
        async def my_catalog_method(self, **kwargs):
            """Original docstring."""
            return {}

        self.assertEqual(my_catalog_method.__doc__, "Original docstring.")

    # -- object without base_url --

    async def test_client_without_base_url_uses_empty_string(self):
        """getattr fallback to '' must not raise."""
        @ttl_cached(ttl=60)
        async def method(self, **kwargs):
            return {"ok": True}

        client = MagicMock(spec=[])  # no base_url attribute
        result = await method(client)
        self.assertEqual(result, {"ok": True})

    # -- callers never share the cache's object --

    async def test_cached_value_is_equal_but_not_the_same_object(self):
        payload = {"metrics": ["cpu", "mem"]}

        @ttl_cached(ttl=60)
        async def method(self, **kwargs):
            return payload

        client = _make_client()
        first  = await method(client)
        second = await method(client)
        self.assertEqual(first, second)
        self.assertIsNot(first, second)

    async def test_mutating_the_returned_value_does_not_leak_to_the_next_caller(self):
        @ttl_cached(ttl=60)
        async def method(self, **kwargs):
            return {"metrics": [{"metricId": "a"}, {"metricId": "b"}]}

        client = _make_client()
        first = await method(client)                      # the miss that filled the entry
        first["metrics"].append({"metricId": "INJECTED"})
        first["metrics"][0]["metricId"] = "CHANGED"
        second = await method(client)                     # a hit
        second["metrics"].clear()
        third = await method(client)                      # another hit
        self.assertEqual(
            third, {"metrics": [{"metricId": "a"}, {"metricId": "b"}]}
        )

    async def test_mutating_the_function_result_after_the_miss_does_not_leak(self):
        original = {"metrics": ["cpu"]}

        @ttl_cached(ttl=60)
        async def method(self, **kwargs):
            return original

        client = _make_client()
        await method(client)
        original["metrics"].append("mutated-by-the-source")
        self.assertEqual(await method(client), {"metrics": ["cpu"]})

    async def test_non_serialisable_result_is_returned_but_not_cached(self):
        calls = 0

        @ttl_cached(ttl=60)
        async def method(self, **kwargs):
            nonlocal calls
            calls += 1
            return {"when": object()}

        client = _make_client()
        first = await method(client)
        await method(client)
        self.assertIn("when", first)          # the caller still gets its result
        self.assertEqual(calls, 2)            # but it was never cached
        self.assertEqual(len(_CATALOG_CACHE), 0)

    async def test_non_serialisable_result_does_not_authorise_the_credential(self):
        @ttl_cached(ttl=60)
        async def method(self, **kwargs):
            return {"when": object()}

        with _HttpRequest(**{"instana-base-url": _T, "instana-api-token": "tok"}):
            await method(_make_client(""))
        self.assertEqual(len(_AUTHORISED), 0)

    async def test_falsy_values_survive_the_round_trip(self):
        for value in ({}, [], 0, "", False):
            clear_cache()

            @ttl_cached(ttl=60)
            async def method(self, _v=value, **kwargs):
                return _v

            client = _make_client()
            await method(client)
            self.assertEqual(await method(client), value)


# ---------------------------------------------------------------------------
# HTTP mode: tenant + credential identity
#
# In HTTP mode the server builds every client with base_url="" and the tenant
# and credential arrive per request in headers.  The cache key must therefore
# be built from the headers, otherwise all tenants share one entry and a caller
# with a bogus credential is served another tenant's data without Instana ever
# validating the token.
# ---------------------------------------------------------------------------

def _http_headers(**headers):
    """Patch the request context as an HTTP request carrying *headers*."""
    return patch.multiple(
        "src.core.catalog_cache",
        _in_http_request_context=MagicMock(return_value=True),
    ), patch("fastmcp.server.dependencies.get_http_headers", return_value=headers)


class _HttpRequest:
    """Context manager that simulates one HTTP request with the given headers."""

    def __init__(self, **headers):
        self._patches = _http_headers(**headers)

    def __enter__(self):
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in reversed(self._patches):
            p.stop()


class TestHttpModeCacheIdentity(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        clear_cache()
        self.calls = []

        @ttl_cached(ttl=60, key_args=("use_case",))
        async def method(self_, **kwargs):
            self.calls.append(1)
            return {"data": f"call-{len(self.calls)}"}

        self.method = method
        # HTTP mode: server hands clients an empty base_url
        self.client = _make_client(base_url="")
        self.client.is_http_mode = True

    async def test_different_tenants_do_not_share_entries(self):
        with _HttpRequest(**{"instana-base-url": "https://a.instana.io", "instana-api-token": "tok-a"}):
            a = await self.method(self.client, use_case="G")
        with _HttpRequest(**{"instana-base-url": "https://b.instana.io", "instana-api-token": "tok-b"}):
            b = await self.method(self.client, use_case="G")
        self.assertEqual(len(self.calls), 2)
        self.assertNotEqual(a, b)

    async def test_unvalidated_token_on_known_tenant_does_not_hit_cache(self):
        """A credential Instana has not accepted must not be served the shared entry."""
        good = {"instana-base-url": "https://a.instana.io", "instana-api-token": "real-token"}
        bogus = {"instana-base-url": "https://a.instana.io", "instana-api-token": "made-up"}
        with _HttpRequest(**good):
            await self.method(self.client, use_case="G")
        with _HttpRequest(**bogus):
            await self.method(self.client, use_case="G")
        self.assertEqual(len(self.calls), 2)  # second call went through to Instana/auth

    async def test_same_credential_hits_cache(self):
        hdrs = {"instana-base-url": "https://a.instana.io", "instana-api-token": "tok-a"}
        with _HttpRequest(**hdrs):
            first = await self.method(self.client, use_case="G")
        with _HttpRequest(**hdrs):
            second = await self.method(self.client, use_case="G")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(first, second)
        self.assertIsNot(first, second)

    async def test_base_url_is_normalised(self):
        """Trailing slash and case must not create separate entries."""
        with _HttpRequest(**{"instana-base-url": "https://A.instana.io/", "instana-api-token": "t"}):
            await self.method(self.client, use_case="G")
        with _HttpRequest(**{"instana-base-url": "https://a.instana.io", "instana-api-token": "t"}):
            await self.method(self.client, use_case="G")
        self.assertEqual(len(self.calls), 1)

    async def test_key_args_still_distinguish_entries(self):
        hdrs = {"instana-base-url": "https://a.instana.io", "instana-api-token": "t"}
        with _HttpRequest(**hdrs):
            await self.method(self.client, use_case="G")
            await self.method(self.client, use_case="F")
        self.assertEqual(len(self.calls), 2)

    async def test_jwt_auth_bypasses_cache(self):
        hdrs = {
            "instana-base-url": "https://a.instana.io",
            "instana-csrf-token": "c",
            "instana-jwt-token": "jwt-1",
        }
        with _HttpRequest(**hdrs):
            await self.method(self.client, use_case="G")
            await self.method(self.client, use_case="G")
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(_CATALOG_CACHE, {})

    async def test_session_auth_bypasses_cache(self):
        hdrs = {
            "instana-base-url": "https://a.instana.io",
            "instana-csrf-token": "c",
            "instana-cookie-name": "ck",
            "instana-auth-token": "sess-1",
        }
        with _HttpRequest(**hdrs):
            await self.method(self.client, use_case="G")
            await self.method(self.client, use_case="G")
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(_CATALOG_CACHE, {})

    async def test_session_or_jwt_not_served_from_api_token_entry(self):
        """An entry filled by an API-token caller is never served to JWT/session callers."""
        url = {"instana-base-url": "https://a.instana.io"}
        with _HttpRequest(**url, **{"instana-api-token": "tok"}):
            await self.method(self.client, use_case="G")
        with _HttpRequest(**url, **{"instana-csrf-token": "c", "instana-jwt-token": "tok"}):
            await self.method(self.client, use_case="G")
        self.assertEqual(len(self.calls), 2)

    async def test_session_wins_over_api_token_so_cache_is_bypassed(self):
        """Session beats JWT beats API token; when session wins, caching is skipped."""
        base = {
            "instana-base-url": "https://a.instana.io",
            "instana-csrf-token": "c",
            "instana-cookie-name": "ck",
            "instana-auth-token": "sess",
            "instana-api-token": "api-1",
        }
        with _HttpRequest(**base):
            await self.method(self.client, use_case="G")
            await self.method(self.client, use_case="G")
        self.assertEqual(len(self.calls), 2)

    async def test_missing_base_url_header_bypasses_cache(self):
        with _HttpRequest(**{"instana-api-token": "t"}):
            await self.method(self.client, use_case="G")
            await self.method(self.client, use_case="G")
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(_CATALOG_CACHE, {})

    async def test_missing_credential_headers_bypass_cache(self):
        with _HttpRequest(**{"instana-base-url": "https://a.instana.io"}):
            await self.method(self.client, use_case="G")
            await self.method(self.client, use_case="G")
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(_CATALOG_CACHE, {})

    async def test_server_in_http_mode_without_request_context_bypasses_cache(self):
        """is_http_mode=True but no request headers: never fall back to an empty key."""
        await self.method(self.client, use_case="G")
        await self.method(self.client, use_case="G")
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(_CATALOG_CACHE, {})

    async def test_raw_credential_never_appears_in_store(self):
        with _HttpRequest(**{"instana-base-url": "https://a.instana.io", "instana-api-token": "SUPER-SECRET"}):
            await self.method(self.client, use_case="G")
        for key in _CATALOG_CACHE:
            self.assertNotIn("SUPER-SECRET", key)
            self.assertTrue(key.startswith("https://a.instana.io|"))
        for tenant, credentials in _AUTHORISED.items():
            self.assertNotIn("SUPER-SECRET", tenant)
            for fingerprint in credentials:
                self.assertNotIn("SUPER-SECRET", fingerprint)
                self.assertTrue(fingerprint.startswith("api:"))

    async def test_stdio_mode_still_keyed_by_constructor_base_url(self):
        stdio_client = _make_client("https://tenant.instana.io")
        await self.method(stdio_client, use_case="G")
        self.assertTrue(any(k.startswith("https://tenant.instana.io|") for k in _CATALOG_CACHE))
        self.assertEqual(_AUTHORISED, {})  # stdio has a single principal: no per-credential set

    def test_context_detection_unexpected_exception_fails_closed(self):
        """When get_http_request raises an unexpected exception, fail closed (return None)."""
        with patch("fastmcp.server.dependencies.get_http_request", side_effect=ValueError("corrupted state")):
            identity = cache_identity("https://t.instana.io", is_http_mode=False)
            self.assertIsNone(identity)

    def test_context_detection_standard_no_request_errors_return_stdio_identity(self):
        """Expected 'no request' exceptions outside HTTP mode resolve to stdio identity."""
        for exc in (RuntimeError("No request"), ImportError("No fastmcp"), AttributeError("No dep")):
            with patch("fastmcp.server.dependencies.get_http_request", side_effect=exc):
                identity = cache_identity("https://t.instana.io", is_http_mode=False)
                self.assertIsNotNone(identity)
                self.assertEqual(identity.tenant, "https://t.instana.io")
                self.assertIsNone(identity.credential)


# ---------------------------------------------------------------------------
# HTTP mode: one tenant : N credentials : 1 response, with a non-sliding auth TTL
# ---------------------------------------------------------------------------

_T = "https://a.instana.io"


def _api(token):
    return {"instana-base-url": _T, "instana-api-token": token}


class TestSharedTenantEntry(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        clear_cache()
        self.calls = []

        @ttl_cached(ttl=60, key_args=("use_case",))
        async def method(self_, **kwargs):
            self.calls.append(1)
            return {"data": f"call-{len(self.calls)}"}

        self.method = method
        self.client = _make_client(base_url="")
        self.client.is_http_mode = True

    async def _call(self, token, use_case="G"):
        with _HttpRequest(**_api(token)):
            return await self.method(self.client, use_case=use_case)

    async def test_many_credentials_store_one_response(self):
        for token in ("t1", "t2", "t3", "t4"):
            await self._call(token)
        self.assertEqual(len(_CATALOG_CACHE), 1)
        self.assertEqual(len(_AUTHORISED[_T.lower()]), 4)

    async def test_second_credential_validated_once_then_served_from_cache(self):
        first = await self._call("t1")
        await self._call("t2")                # not yet authorised -> backend call
        self.assertEqual(len(self.calls), 2)
        again = await self._call("t2")        # now authorised -> hit
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(again, {"data": "call-2"})
        self.assertEqual(first, {"data": "call-1"})

    async def test_rejected_credential_never_gets_warm_entry(self):
        """A credential Instana rejects is never served the entry another credential warmed."""
        backend_calls = []

        @ttl_cached(ttl=60)
        async def backend(self_, **kwargs):
            backend_calls.append(1)
            token = kwargs["token"]
            return {"error": "HTTP 401"} if token == "revoked" else {"data": "catalog"}

        async def call(token):
            with _HttpRequest(**_api(token)):
                return await backend(self.client, token=token)

        await call("good")                    # warms the shared entry
        for _ in range(3):
            result = await call("revoked")    # every attempt reaches the backend and fails
            self.assertEqual(result, {"error": "HTTP 401"})
        self.assertEqual(len(backend_calls), 4)
        self.assertEqual(len(_AUTHORISED[_T.lower()]), 1)  # only "good" is authorised

    async def test_failed_call_does_not_authorise_credential(self):
        outcomes = [{"error": "HTTP 401"}, {"data": "ok"}]

        @ttl_cached(ttl=60)
        async def flaky(self_, **kwargs):
            return outcomes.pop(0) if outcomes else {"data": "ok"}

        with _HttpRequest(**_api("t1")):
            await flaky(self.client)
        self.assertEqual(_AUTHORISED, {})
        self.assertEqual(_CATALOG_CACHE, {})

    async def test_elicitation_result_does_not_authorise_credential(self):
        """A prompt returned before any Instana call must not authorise a token."""
        backend_calls = []

        @ttl_cached(ttl=60, key_args=("plugin",))
        async def tag_catalog(self_, plugin="", **kwargs):
            if not plugin:
                return {"elicitation_needed": True, "message": "plugin required"}
            backend_calls.append(1)
            return {"data": "catalog"}

        async def call(token, plugin):
            with _HttpRequest(**_api(token)):
                return await tag_catalog(self.client, plugin=plugin)

        await call("good", "host")
        result = await call("bogus", "")
        self.assertIn("elicitation_needed", result)
        self.assertEqual(len(_AUTHORISED[_T.lower()]), 1)
        await call("bogus", "host")           # not authorised -> must reach the backend
        self.assertEqual(len(backend_calls), 2)

    async def test_authorisation_expires_and_credential_must_revalidate(self):
        await self._call("t1")
        await self._call("t1")                # hit within the auth TTL
        self.assertEqual(len(self.calls), 1)
        _AUTHORISED[_T.lower()] = {fp: 0.0 for fp in _AUTHORISED[_T.lower()]}  # force expiry
        await self._call("t1")                # must go back to Instana
        self.assertEqual(len(self.calls), 2)

    async def test_hits_do_not_extend_authorisation(self):
        await self._call("t1")
        before = dict(_AUTHORISED[_T.lower()])
        for _ in range(3):
            await self._call("t1")            # hits
        self.assertEqual(dict(_AUTHORISED[_T.lower()]), before)

    async def test_revoked_credential_stops_being_served_after_auth_ttl(self):
        """Hits are served only within the auth TTL; afterwards the backend decides."""
        await self._call("t1")
        _AUTHORISED[_T.lower()] = {fp: 0.0 for fp in _AUTHORISED[_T.lower()]}
        self.calls.clear()
        await self._call("t1")
        self.assertEqual(len(self.calls), 1)  # revalidated against the backend, no stale hit

    async def test_authorisation_is_per_tenant(self):
        await self._call("t1")
        with _HttpRequest(**{"instana-base-url": "https://b.instana.io", "instana-api-token": "t1"}):
            await self.method(self.client, use_case="G")
        self.assertEqual(len(self.calls), 2)  # same token string, other tenant: no sharing

    async def test_key_args_entries_share_one_authorisation(self):
        await self._call("t1", use_case="G")
        await self._call("t1", use_case="F")  # new entry, backend call
        await self._call("t1", use_case="G")  # hit
        await self._call("t1", use_case="F")  # hit
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(len(_CATALOG_CACHE), 2)


class TestResolveAuthTtl(unittest.TestCase):

    def test_defaults_to_300_without_request(self):
        self.assertEqual(DEFAULT_AUTH_TTL, 300)
        self.assertEqual(resolve_auth_ttl(), 300)

    def test_defaults_to_300_inside_request(self):
        with _HttpRequest(**_api("t")):
            self.assertEqual(resolve_auth_ttl(), 300)

    def test_uses_configured_process_value(self):
        with patch("src.core.catalog_cache._process_auth_ttl", 60):
            self.assertEqual(resolve_auth_ttl(), 60)

    def test_auth_ttl_is_independent_of_catalog_ttl(self):
        self.assertNotEqual(DEFAULT_AUTH_TTL, DEFAULT_CATALOG_TTL)


# ---------------------------------------------------------------------------
# Decorator order: @with_header_auth must run before the cache (D2 / D4)
# ---------------------------------------------------------------------------

class TestAuthRunsBeforeCache(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        clear_cache()

    def test_catalog_methods_have_auth_outermost(self):
        """Every @ttl_cached catalog method sits inside @with_header_auth."""
        import pathlib
        pairs = 0
        for path in pathlib.Path("src").rglob("*_catalog.py"):
            lines = path.read_text().splitlines()
            for i, line in enumerate(lines):
                if line.strip().startswith("@ttl_cached"):
                    self.assertTrue(
                        lines[i - 1].strip().startswith("@with_header_auth"),
                        f"{path}:{i + 1} @ttl_cached must be directly below @with_header_auth",
                    )
                    pairs += 1
        self.assertEqual(pairs, 10)

    async def test_missing_headers_rejected_before_cache_read(self):
        """With the real decorator, a warm entry is not served to a request with no credentials."""
        class _Api:
            def __init__(self, api_client=None):
                self.api_client = api_client

        calls = []

        class Client:
            base_url = ""
            is_http_mode = True

            @with_header_auth(_Api)
            @ttl_cached(ttl=60)
            async def method(self, ctx=None, api_client=None):
                calls.append(1)
                return {"data": "catalog"}

        client = Client()
        good = {"instana-base-url": _T, "instana-api-token": "t1"}
        with patch("src.core.auth_helper._is_http_request_context", return_value=True), \
                patch("src.core.auth_helper.get_http_headers", return_value=good), \
                _HttpRequest(**good):
            warm = await client.method()
        self.assertEqual(warm, {"data": "catalog"})

        no_creds = {"instana-base-url": _T}
        with patch("src.core.auth_helper._is_http_request_context", return_value=True), \
                patch("src.core.auth_helper.get_http_headers", return_value=no_creds), \
                _HttpRequest(**no_creds):
            rejected = await client.method()
        self.assertIn("error", rejected)       # rejected by with_header_auth, not served from cache
        self.assertEqual(len(calls), 1)        # and the function was not called again


# ---------------------------------------------------------------------------
# Debug log lines: every cache decision is traceable from the log alone
# ---------------------------------------------------------------------------

_LOGGER = "src.core.catalog_cache"


class TestCacheLogging(unittest.IsolatedAsyncioTestCase):
    """Each scenario must log the key and a HIT / MISS / STORE / SKIP / BYPASS decision."""

    def setUp(self):
        clear_cache()
        self.calls = []

        @ttl_cached(ttl=60, key_args=("use_case",))
        async def method(self_, **kwargs):
            self.calls.append(1)
            if kwargs.get("fail"):
                return {"error": "HTTP 401"}
            return {"data": "x" * 500, "n": len(self.calls)}

        self.method = method
        self.client = _make_client(base_url="")
        self.client.is_http_mode = True

    async def _call(self, token="t1", use_case="G", fail=False, tenant=_T):
        with _HttpRequest(**{"instana-base-url": tenant, "instana-api-token": token}):
            return await self.method(self.client, use_case=use_case, fail=fail)

    def _lines(self, cm):
        return [r.getMessage() for r in cm.records if r.getMessage().startswith("catalog_cache")]

    def _of(self, lines, kind):
        return [ln for ln in lines if ln.startswith(f"catalog_cache {kind}")]

    # -- scenarios ----------------------------------------------------------

    async def test_cold_call_logs_miss_no_entry_then_store(self):
        with self.assertLogs(_LOGGER, level="DEBUG") as cm:
            await self._call()
        lines = self._lines(cm)
        miss = self._of(lines, "MISS")[0]
        self.assertIn("reason=not_authorised(unknown_tenant)", miss)
        self.assertIn(f"key={_T}|method|G", miss)
        store = self._of(lines, "STORE")[0]
        self.assertIn(f"key={_T}|method|G", store)
        self.assertIn("entry_ttl=60s", store)
        self.assertIn("auth_ttl=300s", store)
        self.assertIn("authorised_credentials=1", store)
        self.assertIn("entries=1", store)

    async def test_second_call_same_credential_logs_hit(self):
        await self._call()
        with self.assertLogs(_LOGGER, level="DEBUG") as cm:
            await self._call()
        lines = self._lines(cm)
        hit = self._of(lines, "HIT")[0]
        self.assertIn(f"key={_T}|method|G", hit)
        self.assertIn("entry_ttl_left=", hit)
        self.assertIn("auth_left=", hit)
        self.assertEqual(self._of(lines, "MISS"), [])
        self.assertEqual(self._of(lines, "STORE"), [])

    async def test_new_credential_on_warm_tenant_logs_miss_unknown_credential(self):
        await self._call("t1")
        with self.assertLogs(_LOGGER, level="DEBUG") as cm:
            await self._call("t2")
        lines = self._lines(cm)
        self.assertIn("reason=not_authorised(unknown_credential)", self._of(lines, "MISS")[0])
        self.assertIn("authorised_credentials=2", self._of(lines, "STORE")[0])
        self.assertIn("entries=1", self._of(lines, "STORE")[0])   # still one shared entry

    async def test_other_tenant_logs_miss_with_its_own_key(self):
        await self._call("t1")
        with self.assertLogs(_LOGGER, level="DEBUG") as cm:
            await self._call("t1", tenant="https://b.instana.io")
        lines = self._lines(cm)
        self.assertIn("key=https://b.instana.io|method|G", self._of(lines, "MISS")[0])
        self.assertIn("reason=not_authorised(unknown_tenant)", self._of(lines, "MISS")[0])
        self.assertIn("entries=2", self._of(lines, "STORE")[0])

    async def test_different_key_arg_logs_a_different_key(self):
        await self._call(use_case="G")
        with self.assertLogs(_LOGGER, level="DEBUG") as cm:
            await self._call(use_case="F")
        lines = self._lines(cm)
        miss = self._of(lines, "MISS")[0]
        self.assertIn("reason=no_entry", miss)                    # credential ok, entry absent
        self.assertIn(f"key={_T}|method|F", miss)

    async def test_expired_authorisation_logs_miss_expired(self):
        await self._call()
        _AUTHORISED[_T.lower()] = {fp: 0.0 for fp in _AUTHORISED[_T.lower()]}
        with self.assertLogs(_LOGGER, level="DEBUG") as cm:
            await self._call()
        self.assertIn("reason=not_authorised(expired)", self._of(self._lines(cm), "MISS")[0])

    async def test_expired_entry_logs_miss_entry_expired(self):
        await self._call()
        for key in list(_CATALOG_CACHE):
            _CATALOG_CACHE[key] = (0.0, _CATALOG_CACHE[key][1])
        with self.assertLogs(_LOGGER, level="DEBUG") as cm:
            await self._call()
        self.assertIn("reason=entry_expired", self._of(self._lines(cm), "MISS")[0])

    async def test_error_result_logs_skip_and_no_store(self):
        with self.assertLogs(_LOGGER, level="DEBUG") as cm:
            await self._call(fail=True)
        lines = self._lines(cm)
        self.assertIn("reason=error_or_elicitation_result", self._of(lines, "SKIP")[0])
        self.assertEqual(self._of(lines, "STORE"), [])

    async def test_missing_credential_logs_bypass(self):
        with _HttpRequest(**{"instana-base-url": _T}), \
                self.assertLogs(_LOGGER, level="DEBUG") as cm:
            await self.method(self.client, use_case="G")
        self.assertIn("reason=no_tenant_or_credential", self._of(self._lines(cm), "BYPASS")[0])

    async def test_caching_disabled_logs_bypass(self):
        with _HttpRequest(**{**_api("t1"), "instana-cache-enabled": "false"}), \
                self.assertLogs(_LOGGER, level="DEBUG") as cm:
            await self.method(self.client, use_case="G")
        self.assertIn("reason=caching_disabled", self._of(self._lines(cm), "BYPASS")[0])

    async def test_stdio_mode_logs_stdio_credential(self):
        stdio = _make_client("https://tenant.instana.io")
        with self.assertLogs(_LOGGER, level="DEBUG") as cm:
            await self.method(stdio, use_case="G")
            await self.method(stdio, use_case="G")
        lines = self._lines(cm)
        self.assertIn("cred=stdio", self._of(lines, "MISS")[0])
        self.assertIn("reason=no_entry", self._of(lines, "MISS")[0])
        self.assertIn("auth_ttl=n/a", self._of(lines, "STORE")[0])
        self.assertIn("auth_left=n/a", self._of(lines, "HIT")[0])

    async def test_cached_value_is_never_logged(self):
        with self.assertLogs(_LOGGER, level="DEBUG") as cm:
            await self._call()
            await self._call()
        self.assertEqual(self._of(self._lines(cm), "VALUE"), [])

    async def test_raw_credential_never_logged(self):
        with self.assertLogs(_LOGGER, level="DEBUG") as cm:
            with _HttpRequest(**{"instana-base-url": _T, "instana-api-token": "SUPER-SECRET"}):
                await self.method(self.client, use_case="G")
                await self.method(self.client, use_case="G")
        self.assertNotIn("SUPER-SECRET", "\n".join(r.getMessage() for r in cm.records))


# ---------------------------------------------------------------------------
# Memory bound: interval-gated sweep and INSTANA_CACHE_MAX_ENTRIES cap
# ---------------------------------------------------------------------------

class TestMemoryBound(unittest.TestCase):

    def setUp(self):
        clear_cache()

    def tearDown(self):
        clear_cache()

    def test_first_store_sweeps_expired_entries_that_were_never_read(self):
        _CATALOG_CACHE["old1"] = (time.monotonic() - 1, "v")
        _CATALOG_CACHE["old2"] = (time.monotonic() - 1, "v")
        _CATALOG_CACHE["live"] = (time.monotonic() + 60, "v")
        _cache_set("new", "v", 60)
        self.assertEqual(set(_CATALOG_CACHE), {"live", "new"})

    def test_first_store_sweeps_expired_authorisations(self):
        _AUTHORISED["t1"] = {"c1": time.monotonic() - 1, "c2": time.monotonic() + 60}
        _AUTHORISED["t2"] = {"c3": time.monotonic() - 1}
        _cache_set("k", "v", 60)
        self.assertEqual(set(_AUTHORISED), {"t1"})
        self.assertEqual(set(_AUTHORISED["t1"]), {"c2"})

    def test_sweep_skipped_within_interval(self):
        _cache_set("a", "v", 60)  # first store sweeps and starts the interval
        _CATALOG_CACHE["stale"] = (time.monotonic() - 1, "v")
        _cache_set("b", "v", 60)  # still inside the interval
        self.assertIn("stale", _CATALOG_CACHE)

    def test_sweep_runs_again_once_interval_has_passed(self):
        from src.core import catalog_cache
        _cache_set("a", "v", 60)
        _CATALOG_CACHE["stale"] = (time.monotonic() - 1, "v")
        catalog_cache._SWEEP_STATE["last"] = time.monotonic() - 61
        _cache_set("b", "v", 60)
        self.assertNotIn("stale", _CATALOG_CACHE)

    def test_interval_zero_sweeps_on_every_store(self):
        with patch("src.core.catalog_cache._sweep_interval", 0):
            _cache_set("a", "v", 60)
            _CATALOG_CACHE["stale"] = (time.monotonic() - 1, "v")
            _cache_set("b", "v", 60)
        self.assertNotIn("stale", _CATALOG_CACHE)

    def test_skipped_sweep_does_not_affect_read_correctness(self):
        _cache_set("a", "v", 60)
        _CATALOG_CACHE["stale"] = (time.monotonic() - 1, "old")
        _cache_set("b", "v", 60)  # sweep skipped, stale still present
        self.assertIs(_cache_get("stale"), _CACHE_MISS)  # but never served

    def test_sweep_is_logged_even_when_nothing_removed(self):
        with self.assertLogs(_LOGGER, level="DEBUG") as cm:
            _cache_set("a", "v", 60)
        line = next(r.getMessage() for r in cm.records if "catalog_cache SWEEP" in r.getMessage())
        self.assertIn("scope=global", line)
        self.assertIn("removed_entries=0 removed_authorisations=0", line)
        self.assertRegex(line, r"took_us=\d+")

    def test_skipped_sweep_is_not_logged(self):
        _cache_set("a", "v", 60)
        with self.assertNoLogs(_LOGGER, level="DEBUG"):
            _cache_set("b", "v", 60)

    def test_cap_evicts_entry_closest_to_expiry(self):
        with patch("src.core.catalog_cache._max_entries", 3):
            _cache_set("a", "v", 100)
            _cache_set("b", "v", 10)   # soonest to expire
            _cache_set("c", "v", 200)
            _cache_set("d", "v", 300)
        self.assertEqual(set(_CATALOG_CACHE), {"a", "c", "d"})

    def test_cap_is_never_exceeded(self):
        with patch("src.core.catalog_cache._max_entries", 5):
            for i in range(50):
                _cache_set(f"k{i}", "v", 1000 + i)
                self.assertLessEqual(len(_CATALOG_CACHE), 5)
        self.assertEqual(len(_CATALOG_CACHE), 5)

    def test_overwriting_existing_key_does_not_evict(self):
        with patch("src.core.catalog_cache._max_entries", 2):
            _cache_set("a", "v1", 100)
            _cache_set("b", "v", 200)
            _cache_set("a", "v2", 100)
        self.assertEqual(set(_CATALOG_CACHE), {"a", "b"})
        self.assertEqual(_cache_get("a"), "v2")

    def test_cap_of_one(self):
        with patch("src.core.catalog_cache._max_entries", 1):
            _cache_set("a", "v", 100)
            _cache_set("b", "v", 100)
        self.assertEqual(set(_CATALOG_CACHE), {"b"})

    def test_evict_is_logged(self):
        with patch("src.core.catalog_cache._max_entries", 1):
            _cache_set("a", "v", 100)
            with self.assertLogs(_LOGGER, level="DEBUG") as cm:
                _cache_set("b", "v", 100)
        text = "\n".join(r.getMessage() for r in cm.records)
        self.assertIn("catalog_cache EVICT  key=a reason=max_entries(1)", text)

    def test_per_tenant_quota_evicts_within_offending_tenant_first(self):
        """When tenant A exceeds max_entries_per_tenant, evict A's oldest entry, not tenant B's."""
        with patch("src.core.catalog_cache._max_entries_per_tenant", 2), patch("src.core.catalog_cache._max_entries", 10):
            _cache_set("tenant-a|method1", "v", 100)  # expires soonest for A
            _cache_set("tenant-a|method2", "v", 200)
            _cache_set("tenant-b|method1", "v", 50)   # expires even sooner, but belongs to B
            # Tenant A stores a 3rd entry -> triggers per-tenant eviction on A
            _cache_set("tenant-a|method3", "v", 300)

        self.assertNotIn("tenant-a|method1", _CATALOG_CACHE)
        self.assertIn("tenant-a|method2", _CATALOG_CACHE)
        self.assertIn("tenant-a|method3", _CATALOG_CACHE)
        self.assertIn("tenant-b|method1", _CATALOG_CACHE)

    def test_per_tenant_credential_cap_evicts_oldest_credential(self):
        """When tenant reaches max_credentials_per_tenant, drop the oldest credential."""
        with patch("src.core.catalog_cache._max_credentials_per_tenant", 2):
            ident1 = CacheIdentity("https://t.instana.io", "api:c1")
            ident2 = CacheIdentity("https://t.instana.io", "api:c2")
            ident3 = CacheIdentity("https://t.instana.io", "api:c3")

            _authorise(ident1, auth_ttl=10)   # expires soonest
            _authorise(ident2, auth_ttl=200)
            _authorise(ident3, auth_ttl=300)  # triggers credential cap eviction

        creds = _AUTHORISED["https://t.instana.io"]
        self.assertEqual(len(creds), 2)
        self.assertNotIn("api:c1", creds)
        self.assertIn("api:c2", creds)
        self.assertIn("api:c3", creds)

    def test_max_tenants_cap_evicts_tenant_with_oldest_auth(self):
        """When total tenants reach max_tenants, drop the tenant with earliest expiring auth."""
        with patch("src.core.catalog_cache._max_tenants", 2):
            ident_a = CacheIdentity("https://tenant-a.instana.io", "api:ca")
            ident_b = CacheIdentity("https://tenant-b.instana.io", "api:cb")
            ident_c = CacheIdentity("https://tenant-c.instana.io", "api:cc")

            _authorise(ident_a, auth_ttl=10)   # earliest expiry
            _authorise(ident_b, auth_ttl=200)
            _authorise(ident_c, auth_ttl=300)  # triggers tenant eviction

        self.assertEqual(len(_AUTHORISED), 2)
        self.assertNotIn("https://tenant-a.instana.io", _AUTHORISED)
        self.assertIn("https://tenant-b.instana.io", _AUTHORISED)
        self.assertIn("https://tenant-c.instana.io", _AUTHORISED)


class TestKeepLongerExpiry(unittest.TestCase):

    def setUp(self):
        clear_cache()

    def tearDown(self):
        clear_cache()

    def _left(self, key):
        return _CATALOG_CACHE[key][0] - time.monotonic()

    def test_shorter_ttl_does_not_shorten_live_entry(self):
        _cache_set("k", "v1", 1000)
        _cache_set("k", "v2", 10)
        self.assertGreater(self._left("k"), 900)

    def test_value_is_still_replaced_when_expiry_is_kept(self):
        _cache_set("k", "v1", 1000)
        _cache_set("k", "v2", 10)
        self.assertEqual(_cache_get("k"), "v2")

    def test_longer_ttl_extends_live_entry(self):
        _cache_set("k", "v1", 10)
        _cache_set("k", "v2", 1000)
        self.assertGreater(self._left("k"), 900)

    def test_expired_entry_is_replaced_by_the_new_ttl(self):
        _CATALOG_CACHE["k"] = (time.monotonic() - 1, "old")
        _cache_set("k", "new", 10)
        self.assertLess(self._left("k"), 11)

    def test_keep_is_logged(self):
        _cache_set("k", "v1", 1000)
        with self.assertLogs(_LOGGER, level="DEBUG") as cm:
            _cache_set("k", "v2", 10)
        self.assertTrue(any("catalog_cache KEEP" in r.getMessage() for r in cm.records))

    def test_authorisation_is_never_extended_or_kept(self):
        """The keep-longer rule is for entries only: auth expiry comes from the validating call."""
        from src.core.catalog_cache import CacheIdentity, cache_store
        ident = CacheIdentity("https://t", "api:abc")
        cache_store(ident, "https://t|m", {"d": 1}, 1000, 300)
        cache_store(ident, "https://t|m", {"d": 1}, 1000, 30)
        left = _AUTHORISED["https://t"]["api:abc"] - time.monotonic()
        self.assertLess(left, 31)


class TestTtlIsServerConfigOnly(unittest.TestCase):
    """Entry and auth TTLs come from server config; request headers cannot change them."""

    def test_defaults(self):
        from src.core import catalog_cache as cc
        self.assertEqual(cc.DEFAULT_AUTH_TTL, 300)
        self.assertEqual(cc.DEFAULT_SWEEP_INTERVAL, 60)

    def test_removed_clamp_config_is_gone(self):
        from src.core import catalog_cache as cc
        for name in ("DEFAULT_TTL_MIN", "DEFAULT_TTL_MAX", "DEFAULT_AUTH_TTL_MIN",
                     "DEFAULT_AUTH_TTL_MAX", "_ttl_min", "_ttl_max", "_auth_ttl_min",
                     "_auth_ttl_max", "_header_ttl", "_env_bounds"):
            self.assertFalse(hasattr(cc, name), name)

    def test_cache_ttl_header_is_ignored_for_entry_ttl(self):
        from src.core.catalog_cache import _resolve_request_overrides
        with patch("src.core.catalog_cache._process_cache_ttl", 7200):
            for raw in ("5", "999999", "abc", "0", "-5"):
                with _HttpRequest(**_api("t"), **{"instana-cache-ttl": raw}):
                    self.assertEqual(_resolve_request_overrides()[1], 7200)

    def test_cache_ttl_header_is_ignored_for_auth_ttl(self):
        with patch("src.core.catalog_cache._process_auth_ttl", 120):
            for raw in ("5", "999999", "abc"):
                with _HttpRequest(**_api("t"), **{"instana-cache-ttl": raw}):
                    self.assertEqual(resolve_auth_ttl(), 120)

    def test_env_ttl_is_used_unclamped(self):
        from src.core.catalog_cache import _resolve_request_overrides
        for ttl in (10, 7200):
            with patch("src.core.catalog_cache._process_cache_ttl", ttl):
                with _HttpRequest(**_api("t")):
                    self.assertEqual(_resolve_request_overrides()[1], ttl)

    def test_auth_ttl_env_var_is_read(self):
        from src.core.catalog_cache import _env_seconds
        with patch.dict(os.environ, {"INSTANA_CACHE_AUTH_TTL": "45"}):
            self.assertEqual(_env_seconds("INSTANA_CACHE_AUTH_TTL", DEFAULT_AUTH_TTL), 45)
        with patch.dict(os.environ, {"INSTANA_CACHE_AUTH_TTL": "bad"}):
            self.assertEqual(_env_seconds("INSTANA_CACHE_AUTH_TTL", DEFAULT_AUTH_TTL), 300)


class TestEnvSettings(unittest.TestCase):

    def test_env_seconds(self):
        from src.core.catalog_cache import _env_seconds
        with patch.dict(os.environ, {"X_SECS": "15"}):
            self.assertEqual(_env_seconds("X_SECS", 9), 15)
        with patch.dict(os.environ, {"X_SECS": "0"}):
            self.assertEqual(_env_seconds("X_SECS", 9), 0)
        for bad in ("abc", "-1", ""):
            with patch.dict(os.environ, {"X_SECS": bad}):
                self.assertEqual(_env_seconds("X_SECS", 9), 9)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("X_SECS", None)
            self.assertEqual(_env_seconds("X_SECS", 9), 9)

class TestParseMaxEntries(unittest.TestCase):

    def test_valid_and_invalid_values(self):
        from src.core.catalog_cache import DEFAULT_MAX_ENTRIES, _parse_positive_int
        self.assertEqual(_parse_positive_int("50", DEFAULT_MAX_ENTRIES, "TEST"), 50)
        self.assertEqual(_parse_positive_int(" 7 ", DEFAULT_MAX_ENTRIES, "TEST"), 7)
        for bad in ("0", "-3", "abc", ""):
            self.assertEqual(_parse_positive_int(bad, DEFAULT_MAX_ENTRIES, "TEST"), DEFAULT_MAX_ENTRIES)

    def test_defaults(self):
        self.assertEqual(DEFAULT_MAX_ENTRIES, 200)
        self.assertEqual(DEFAULT_MAX_ENTRIES_PER_TENANT, 50)
        self.assertEqual(DEFAULT_MAX_CREDENTIALS_PER_TENANT, 100)
        self.assertEqual(DEFAULT_MAX_TENANTS, 1000)


class TestCatalogMethodsKeyOnEveryResultParameter(unittest.TestCase):
    """Static check on the real catalog sources (no imports, so immune to sys.modules mocks).

    A cached method whose result depends on ``view`` must list it in ``key_args``,
    otherwise a ``planner`` call and a later ``full`` call share one cache entry.
    """

    _FILES = (
        "src/website/website_catalog.py",
        "src/mobile_app/mobile_app_catalog.py",
        "src/synthetic/synthetic_catalog.py",
        "src/application/application_catalog.py",
        "src/infrastructure/infrastructure_catalog.py",
    )

    def _cached_methods(self):
        import ast
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
        for rel in self._FILES:
            with open(os.path.join(root, rel), encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            for node in ast.walk(tree):
                if not isinstance(node, ast.AsyncFunctionDef):
                    continue
                for dec in node.decorator_list:
                    if (isinstance(dec, ast.Call) and getattr(dec.func, "id", "") == "ttl_cached"):
                        key_args = ()
                        for kw in dec.keywords:
                            if kw.arg == "key_args":
                                key_args = tuple(e.value for e in kw.value.elts)
                        params = [a.arg for a in node.args.args + node.args.kwonlyargs]
                        yield rel, node.name, params, key_args

    def test_finds_the_ten_cached_methods(self):
        self.assertEqual(len(list(self._cached_methods())), 10)

    def test_view_parameter_is_always_part_of_the_key(self):
        checked = []
        for rel, name, params, key_args in self._cached_methods():
            if "view" in params:
                checked.append(name)
                self.assertIn("view", key_args, f"{rel}:{name} caches without keying on view")
        self.assertEqual(
            sorted(checked),
            ["get_mobile_app_metric_catalog", "get_synthetic_catalog_metrics",
             "get_website_catalog_metrics"],
        )

    def test_every_key_arg_is_a_real_parameter(self):
        for rel, name, params, key_args in self._cached_methods():
            for arg in key_args:
                self.assertIn(arg, params, f"{rel}:{name} keys on unknown parameter {arg}")


if __name__ == "__main__":
    unittest.main()

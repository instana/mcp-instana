"""
Unit tests for ReleasesSmartRouterMCPTool
"""

import asyncio
import logging
import os
import sys
import unittest
from functools import wraps
from unittest.mock import AsyncMock, MagicMock, patch

from src.core.timestamp_utils import utc_now_ms


# Create a null handler that will discard all log messages
class NullHandler(logging.Handler):
    def emit(self, record):
        pass


# Configure root logger to use ERROR level
logging.basicConfig(level=logging.ERROR)

# Get the router logger and replace its handlers
router_logger = logging.getLogger('src.router.releases_smart_router_tool')
router_logger.handlers = []
router_logger.addHandler(NullHandler())
router_logger.propagate = False

# Add src to path before any imports
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../../..')))

# Create a mock for the with_header_auth decorator
def mock_with_header_auth(api_class, allow_mock=False):
    def decorator(func):
        @wraps(func)
        async def wrapper(self, *args, **kwargs):
            return await func(self, *args, **kwargs)
        return wrapper
    return decorator


# Patch the with_header_auth decorator and the client imports
with patch('src.core.utils.with_header_auth', mock_with_header_auth):
    # Mock the client class at its import location
    with patch('src.releases.releases_tools.ReleasesMCPTools') as MockReleases:

        # Import the router class
        from src.router.releases_smart_router_tool import ReleasesSmartRouterMCPTool


class TestReleasesSmartRouterMCPTool(unittest.TestCase):
    """Test class for ReleasesSmartRouterMCPTool"""

    def setUp(self):
        """Set up test fixtures"""
        # Create mock instance for releases client
        self.mock_releases = MagicMock()

        # Patch the client class at import time
        with patch('src.releases.releases_tools.ReleasesMCPTools', return_value=self.mock_releases):

            # Create router instance
            self.router = ReleasesSmartRouterMCPTool(
                read_token="test_token",
                base_url="https://test.instana.com"
            )

            # Manually set the client on the router
            self.router.releases_client = self.mock_releases

    def test_init(self):
        """Test router initialization"""
        self.assertEqual(self.router.read_token, "test_token")
        self.assertEqual(self.router.base_url, "https://test.instana.com")
        self.assertIsNotNone(self.router.releases_client)

    def test_invalid_operation(self):
        """Test handling of invalid operation"""
        result = asyncio.run(self.router.manage_releases(
            operation="invalid_op"
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("invalid_op", (result.get("error") or result.get("message", "")).lower())

    def test_get_all_releases(self):
        """Test get_all_releases operation"""
        async def mock_get_all(*args, **kwargs):
            return {"releases": []}

        self.mock_releases.get_all_releases = mock_get_all

        result = asyncio.run(self.router.manage_releases(
            operation="get_all_releases"
        ))

        self.assertIn("results", result)
        self.assertEqual(result["operation"], "get_all_releases")

    def test_get_all_releases_with_filters(self):
        """Test get_all_releases with filters"""
        async def mock_get_all(*args, **kwargs):
            return {"releases": []}

        self.mock_releases.get_all_releases = mock_get_all

        # Use valid timestamps (after Jan 1, 2020)
        result = asyncio.run(self.router.manage_releases(
            operation="get_all_releases",
            params={
                "from_time": 1700000000000,  # Nov 2023
                "to_time": 1700100000000,
                "name_filter": "frontend",
                "page_number": 1,
                "page_size": 50
            }
        ))

        self.assertIn("results", result)

    def test_get_release(self):
        """Test get_release operation"""
        async def mock_get(*args, **kwargs):
            return {"id": "release-123", "name": "frontend/release-2000"}

        self.mock_releases.get_release = mock_get

        result = asyncio.run(self.router.manage_releases(
            operation="get_release",
            params={"release_id": "release-123"}
        ))

        self.assertIn("results", result)
        self.assertEqual(result["operation"], "get_release")

    def test_get_release_missing_id(self):
        """Test get_release without release_id"""
        result = asyncio.run(self.router.manage_releases(
            operation="get_release"
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("release_id", (result.get("error") or result.get("message", "")).lower())

    def test_create_release(self):
        """Test create_release operation"""
        async def mock_create(*args, **kwargs):
            return {"id": "new-release", "name": "frontend/release-2000"}

        self.mock_releases.create_release = mock_create

        result = asyncio.run(self.router.manage_releases(
            operation="create_release",
            params={
                "name": "frontend/release-2000",
                "start": 1742349976000,
                "applications": [{"name": "My App"}]
            }
        ))

        self.assertIn("results", result)

    def test_create_release_missing_name(self):
        """Test create_release without name"""
        result = asyncio.run(self.router.manage_releases(
            operation="create_release",
            params={"start": 1742349976000}
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("name", (result.get("error") or result.get("message", "")).lower())

    def test_create_release_missing_start(self):
        """Test create_release without start"""
        result = asyncio.run(self.router.manage_releases(
            operation="create_release",
            params={"name": "frontend/release-2000"}
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("start", (result.get("error") or result.get("message", "")).lower())

    def test_update_release(self):
        """Test update_release operation"""
        async def mock_update(*args, **kwargs):
            return {"id": "release-123", "name": "frontend/release-2001"}

        self.mock_releases.update_release = mock_update

        result = asyncio.run(self.router.manage_releases(
            operation="update_release",
            params={
                "release_id": "release-123",
                "name": "frontend/release-2001",
                "start": 1742349976000
            }
        ))

        self.assertIn("results", result)

    def test_update_release_missing_id(self):
        """Test update_release without release_id"""
        result = asyncio.run(self.router.manage_releases(
            operation="update_release",
            params={"name": "frontend/release-2001", "start": 1742349976000}
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("release_id", (result.get("error") or result.get("message", "")).lower())

    def test_delete_release(self):
        """Test delete_release operation"""
        async def mock_delete(*args, **kwargs):
            return {"success": True}

        self.mock_releases.delete_release = mock_delete

        result = asyncio.run(self.router.manage_releases(
            operation="delete_release",
            params={"release_id": "release-123"}
        ))

        self.assertIn("results", result)

    def test_delete_release_missing_id(self):
        """Test delete_release without release_id"""
        result = asyncio.run(self.router.manage_releases(
            operation="delete_release"
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("release_id", (result.get("error") or result.get("message", "")).lower())

    def test_exception_handling(self):
        """Test exception handling in router"""
        async def mock_error(*args, **kwargs):
            raise Exception("Test error")

        self.mock_releases.get_all_releases = mock_error

        result = asyncio.run(self.router.manage_releases(
            operation="get_all_releases"
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("Test error", str((result.get("error") or result.get("message", ""))))

    def test_params_none_handling(self):
        """Test handling when params is None"""
        async def mock_get_all(*args, **kwargs):
            return {"releases": []}

        self.mock_releases.get_all_releases = mock_get_all

        result = asyncio.run(self.router.manage_releases(
            operation="get_all_releases",
            params=None
        ))

        self.assertIn("results", result)


class TestReleasesTimeHandling(unittest.TestCase):
    """Time handling for get_all_releases (from_time/to_time) and create/update_release (start)."""

    def setUp(self):
        TestReleasesSmartRouterMCPTool.setUp(self)
        self.captured = {}

        async def capture(*args, **kwargs):
            self.captured.update(kwargs)
            return {}

        self.mock_releases.get_all_releases = capture
        self.mock_releases.create_release = capture
        self.mock_releases.update_release = capture

    def _list(self, **params):
        return asyncio.run(self.router.manage_releases(operation="get_all_releases", params=params))

    def _start(self, operation, start):
        params = {"name": "frontend/release-1", "start": start}
        if operation == "update_release":
            params["release_id"] = "rel-1"
        return asyncio.run(self.router.manage_releases(operation=operation, params=params))

    # ----- get_all_releases -----
    def test_list_without_times_forwards_none(self):
        self._list()
        self.assertIsNone(self.captured["from_time"])
        self.assertIsNone(self.captured["to_time"])

    def test_list_zero_times_are_rejected(self):
        for field in ("from_time", "to_time"):
            with self.subTest(field=field):
                self.captured.clear()
                result = self._list(**{field: 0})
                self.assertEqual(result["reason"], "invalid_time_params")
                self.assertNotIn("from_time", self.captured)

    def test_list_relative_range(self):
        self._list(from_time="7 days ago", to_time="now")
        self.assertLess(abs(self.captured["from_time"] - (utc_now_ms() - 7 * 86_400_000)), 10_000)
        self.assertLess(abs(self.captured["to_time"] - utc_now_ms()), 10_000)

    def test_list_yesterday(self):
        self._list(from_time="yesterday")
        self.assertLess(abs(self.captured["from_time"] - (utc_now_ms() - 86_400_000)), 10_000)

    def test_list_allows_future_end_time(self):
        """Releases can be scheduled slightly ahead, so a to_time in the future is valid."""
        self._list(from_time="now", to_time="in 6 minutes")
        self.assertLess(abs(self.captured["to_time"] - (utc_now_ms() + 360_000)), 10_000)
        self.captured.clear()
        self._list(from_time="now", to_time=utc_now_ms() + 3_600_000)
        self.assertGreater(self.captured["to_time"], utc_now_ms())

    def test_list_zoned_and_iso_range(self):
        self._list(from_time="2026-03-10 13:00:00|IST", to_time="10 March 2026, 2:00 PM IST")
        self.assertEqual(self.captured["from_time"], 1773131400000 - 3_600_000)
        self.assertEqual(self.captured["to_time"], 1773131400000)
        for value in ("2026-03-10T08:30:00Z", "2026-03-10T08:30:00.000Z", "2026-03-10T14:00:00+05:30"):
            with self.subTest(value=value):
                self._list(to_time=value)
                self.assertEqual(self.captured["to_time"], 1773131400000)

    def test_list_millisecond_epoch_passes_through(self):
        self._list(from_time=1773127800000, to_time=1773131400000)
        self.assertEqual(self.captured["from_time"], 1773127800000)
        self.assertEqual(self.captured["to_time"], 1773131400000)

    def test_list_rejects_seconds_negative_and_garbage(self):
        for field in ("from_time", "to_time"):
            for bad in (1773131400, -5, "not a date", "99999999999 days ago"):
                with self.subTest(field=field, bad=bad):
                    self.captured.clear()
                    result = self._list(**{field: bad})
                    self.assertEqual(result["reason"], "invalid_time_params")
                    self.assertEqual(result["api_error"][0]["field"], "from_time/to_time")
                    self.assertNotIn("from_time", self.captured)

    # ----- create_release / update_release: start -----
    def test_start_now_and_relative_resolve(self):
        for operation in ("create_release", "update_release"):
            for value, offset in (("now", 0), ("2 hours ago", 7_200_000), ("yesterday", 86_400_000)):
                with self.subTest(operation=operation, value=value):
                    self._start(operation, value)
                    self.assertLess(abs(self.captured["start"] - (utc_now_ms() - offset)), 10_000)

    def test_start_zone_and_iso_forms(self):
        for operation in ("create_release", "update_release"):
            for value in ("10 March 2026, 2:00 PM IST", "2026-03-10 14:00:00|IST", "2026-03-10T08:30:00Z",
                          "2026-03-10T08:30:00.000Z", "2026-03-10T14:00:00+05:30"):
                with self.subTest(operation=operation, value=value):
                    self._start(operation, value)
                    self.assertEqual(self.captured["start"], 1773131400000)

    def test_start_millisecond_epoch_passes_through(self):
        for operation in ("create_release", "update_release"):
            with self.subTest(operation=operation):
                self._start(operation, 1773131400000)
                self.assertEqual(self.captured["start"], 1773131400000)

    def test_start_zero_is_treated_as_missing_not_1970(self):
        for operation in ("create_release", "update_release"):
            with self.subTest(operation=operation):
                self.captured.clear()
                result = self._start(operation, 0)
                self.assertEqual(result["reason"], "missing_required_params")
                self.assertNotIn("start", self.captured)

    def test_start_rejects_seconds_negative_and_garbage(self):
        for operation in ("create_release", "update_release"):
            for bad in (1773131400, -5, "not a date", "99999999999 days ago"):
                with self.subTest(operation=operation, bad=bad):
                    self.captured.clear()
                    result = self._start(operation, bad)
                    self.assertEqual(result["reason"], "invalid_time_params")
                    self.assertEqual(result["api_error"][0]["field"], "start")
                    self.assertNotIn("start", self.captured)


if __name__ == '__main__':
    unittest.main()


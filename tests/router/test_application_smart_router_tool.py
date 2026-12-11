"""
Unit tests for ApplicationSmartRouterMCPTool
"""

import asyncio
import logging
import os
import sys
import unittest
from functools import wraps
from types import ModuleType
from unittest.mock import AsyncMock, MagicMock, patch

from src.core.timestamp_utils import utc_now_ms


# Create a null handler that will discard all log messages
class NullHandler(logging.Handler):
    def emit(self, record):
        pass


# Configure root logger to use ERROR level
logging.basicConfig(level=logging.ERROR)

# Get the router logger and replace its handlers
router_logger = logging.getLogger('src.router.application_smart_router_tool')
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


def _build_mock_module(class_name: str) -> ModuleType:
    module = ModuleType(class_name)
    setattr(module, class_name, MagicMock())
    return module


mocked_application_modules = {
    "src.application.application_call_group": _build_mock_module("ApplicationCallGroupMCPTools"),
    "src.application.application_alert_config": _build_mock_module("ApplicationAlertMCPTools"),
    "src.application.application_global_alert_config": _build_mock_module("ApplicationGlobalAlertMCPTools"),
    "src.application.application_resources": _build_mock_module("ApplicationResourcesMCPTools"),
    "src.application.application_settings": _build_mock_module("ApplicationSettingsMCPTools"),
    "src.application.application_catalog": _build_mock_module("ApplicationCatalogMCPTools"),
    "src.application.application_analyze": _build_mock_module("ApplicationAnalyzeMCPTools"),
}


# Patch the with_header_auth decorator and client imports
with patch.dict(sys.modules, mocked_application_modules):
    with patch('src.core.utils.with_header_auth', mock_with_header_auth):
        from src.router.application_smart_router_tool import (
            ApplicationSmartRouterMCPTool,
        )


class TestApplicationSmartRouterMCPTool(unittest.TestCase):
    """Test class for ApplicationSmartRouterMCPTool"""

    def setUp(self):
        """Set up test fixtures"""
        # Create mock instances for all clients
        self.mock_call_group = MagicMock()
        self.mock_alert = MagicMock()
        self.mock_global_alert = MagicMock()
        self.mock_resources = MagicMock()
        self.mock_settings = MagicMock()
        self.mock_catalog = MagicMock()
        self.mock_analyze = MagicMock()

        with patch.dict(sys.modules, mocked_application_modules):
            # Create router instance
            self.router = ApplicationSmartRouterMCPTool(
                read_token="test_token",
                base_url="https://test.instana.com"
            )

        # Manually set the clients on the router
        self.router.app_call_group_client = self.mock_call_group
        self.router.app_alert_config_client = self.mock_alert
        self.router.app_global_alert_config_client = self.mock_global_alert
        self.router.app_resources_client = self.mock_resources
        self.router.app_settings_client = self.mock_settings
        self.router.app_catalog_client = self.mock_catalog
        self.router.app_analyze_client = self.mock_analyze

    def test_init(self):
        """Test router initialization"""
        self.assertEqual(self.router.read_token, "test_token")
        self.assertEqual(self.router.base_url, "https://test.instana.com")
        self.assertIsNotNone(self.router.app_call_group_client)

    def test_invalid_resource_type(self):
        """Test handling of invalid resource type"""
        result = asyncio.run(self.router.manage_applications(
            resource_type="invalid_type",
            operation="test"
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("invalid_type", (result.get("error") or result.get("message", "")).lower())

    def test_metrics_routing_success(self):
        """Test successful metrics routing"""
        # Mock the get_grouped_calls_metrics method
        async def mock_get_metrics(*args, **kwargs):
            return {"data": "test_metrics"}

        self.mock_call_group.get_grouped_calls_metrics = mock_get_metrics

        result = asyncio.run(self.router.manage_applications(
            resource_type="metrics",
            operation="application",
            params={
                "metrics": [{"metric": "calls.count"}],
                "time_frame": {"to": 1234567890000, "windowSize": 3600000}
            }
        ))

        self.assertIn("results", result)
        self.assertEqual(result["resource_type"], "metrics")

    def test_invalid_metrics_operation(self):
        """Test invalid operation for metrics"""
        result = asyncio.run(self.router.manage_applications(
            resource_type="metrics",
            operation="invalid_op"
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))

    def test_alert_config_routing(self):
        """Test alert config routing"""
        async def mock_execute(*args, **kwargs):
            return {"alerts": []}

        self.mock_alert.execute_alert_config_operation = mock_execute

        result = asyncio.run(self.router.manage_applications(
            resource_type="alert_config",
            operation="find_active",
            params={"application_id": "app-123"}
        ))

        self.assertIn("results", result)
        self.assertEqual(result["resource_type"], "alert_config")

    def test_global_alert_config_routing(self):
        """Test global alert config routing"""
        async def mock_execute(*args, **kwargs):
            return {"alerts": []}

        self.mock_global_alert.execute_alert_config_operation = mock_execute

        result = asyncio.run(self.router.manage_applications(
            resource_type="global_alert_config",
            operation="find_active",
            params={"application_id": "app-123"}
        ))

        self.assertIn("results", result)
        self.assertEqual(result["resource_type"], "global_alert_config")

    def test_settings_routing(self):
        """Test settings routing"""
        async def mock_execute(*args, **kwargs):
            return [{"id": "app-1", "label": "App 1"}]

        self.mock_settings.execute_settings_operation = mock_execute

        result = asyncio.run(self.router.manage_applications(
            resource_type="settings",
            operation="get_all",
            params={"resource_subtype": "application"}
        ))

        self.assertIn("results", result)
        self.assertEqual(result["resource_type"], "settings")

    def test_settings_invalid_subtype(self):
        """Test settings with invalid resource_subtype returns elicitation_needed"""
        result = asyncio.run(self.router.manage_applications(
            resource_type="settings",
            operation="get_all",
            params={"resource_subtype": "invalid"}
        ))

        self.assertTrue(result.get("elicitation_needed"))
        self.assertIn("api_error", result)
        self.assertTrue(any("resource_subtype" in e for e in result["api_error"]))

    def test_catalog_get_tag_catalog(self):
        """Test catalog get_tag_catalog operation"""
        async def mock_get_tags(*args, **kwargs):
            return {"tags": []}

        self.mock_catalog.get_application_tag_catalog = mock_get_tags

        result = asyncio.run(self.router.manage_applications(
            resource_type="catalog",
            operation="get_tag_catalog",
            params={"use_case": "GROUPING", "data_source": "CALLS"}
        ))

        self.assertIn("results", result)
        self.assertEqual(result["resource_type"], "catalog")

    def test_catalog_get_metric_catalog(self):
        """Test catalog get_metric_catalog operation"""
        async def mock_get_metrics(*args, **kwargs):
            return {"metrics": []}

        self.mock_catalog.get_application_metric_catalog = mock_get_metrics

        result = asyncio.run(self.router.manage_applications(
            resource_type="catalog",
            operation="get_metric_catalog"
        ))

        self.assertIn("results", result)

    def test_metrics_datetime_conversion_error(self):
        """Invalid datetime string for time_frame.to returns elicitation_needed."""
        result = asyncio.run(self.router.manage_applications(
            resource_type="metrics",
            operation="get_grouped_calls_metrics",
            params={"time_frame": {"to": "bad-date", "windowSize": 3600000}}
        ))

        self.assertTrue(result.get("elicitation_needed"))
        self.assertEqual(result.get("reason"), "invalid_time_params")

    def test_metrics_invalid_operation_direct_handler(self):
        async def mock_get_metrics(*args, **kwargs):
            return {"items": []}

        self.mock_call_group.get_grouped_calls_metrics = mock_get_metrics
        result = asyncio.run(self.router._handle_metrics("wrong", {}, None))

        self.assertIn("results", result)
        self.assertEqual(result["resource_type"], "metrics")
        self.assertEqual(result["operation"], "wrong")

    def test_metrics_handler_wraps_client_result(self):
        async def mock_get_metrics(*args, **kwargs):
            return {"items": [1, 2, 3]}

        self.mock_call_group.get_grouped_calls_metrics = mock_get_metrics

        result = asyncio.run(self.router.manage_applications(
            resource_type="metrics",
            operation="application",
            params={"metrics": [{"metric": "calls.count"}], "time_frame": {"to": 1234567890000, "windowSize": 3600000}}
        ))

        self.assertEqual(result["resource_type"], "metrics")
        self.assertIn("results", result)
        self.assertEqual(result["results"], {"items": [1, 2, 3]})

    def test_catalog_invalid_operation(self):
        """Invalid catalog operation returns elicitation_needed"""
        result = asyncio.run(self.router.manage_applications(
            resource_type="catalog",
            operation="invalid_catalog_op",
            params={}
        ))
        self.assertTrue(result.get("elicitation_needed"), msg=f"Expected elicitation_needed, got: {result}")
        self.assertIn("api_error", result)
        self.assertTrue(any("invalid_catalog_op" in e for e in result["api_error"]))

    def test_resources_get_applications(self):
        async def mock_get_apps(*args, **kwargs):
            return {"items": []}

        # Router now delegates to execute_resources_operation dispatcher
        self.mock_resources.execute_resources_operation = mock_get_apps

        result = asyncio.run(self.router.manage_applications(
            resource_type="resources",
            operation="get_applications",
            params={}
        ))

        self.assertIn("results", result)
        self.assertEqual(result["resource_type"], "resources")
        self.assertEqual(result["operation"], "get_applications")

    def test_resources_invalid_operation(self):
        result = asyncio.run(self.router.manage_applications(
            resource_type="resources",
            operation="invalid_operation",
            params={}
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))

    def test_settings_missing_resource_subtype(self):
        """Missing resource_subtype returns elicitation_needed"""
        result = asyncio.run(self.router.manage_applications(
            resource_type="settings",
            operation="get_all",
            params={}
        ))
        self.assertTrue(result.get("elicitation_needed"), msg=f"Expected elicitation_needed, got: {result}")
        self.assertIn("api_error", result)

    def test_exception_handling(self):
        """Test exception handling in router"""
        async def mock_error(*args, **kwargs):
            raise Exception("Test error")

        self.mock_call_group.get_grouped_calls_metrics = mock_error

        result = asyncio.run(self.router.manage_applications(
            resource_type="metrics",
            operation="application",
            params={"time_frame": {"to": 1234567890000, "windowSize": 3600000}}
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("Test error", str((result.get("error") or result.get("message", ""))))

    def test_alert_config_resolves_application_name(self):
        """Test alert_config resolves application_name to application_id"""
        async def mock_resolve(application_name, ctx):
            return {"application_id": "resolved-app", "application_name": application_name}

        async def mock_execute(*args, **kwargs):
            return {"alerts": []}

        self.router._get_application_id_by_name = mock_resolve
        self.mock_alert.execute_alert_config_operation = mock_execute

        result = asyncio.run(self.router.manage_applications(
            resource_type="alert_config",
            operation="find",
            params={"application_name": "MyApp"}
        ))

        self.assertEqual(result["application_id"], "resolved-app")
        self.assertEqual(result["resource_type"], "alert_config")
        self.assertIn("results", result)

    def test_alert_config_valid_on_date_string_converted(self):
        """valid_on date strings are converted to ms epoch for both alert_config and global_alert_config"""
        for resource_type, client in (("alert_config", self.mock_alert), ("global_alert_config", self.mock_global_alert)):
            captured = {}

            async def mock_execute(captured=captured, **kwargs):
                captured.update(kwargs)
                return {"id": "x"}

            client.execute_alert_config_operation = mock_execute

            asyncio.run(self.router.manage_applications(
                resource_type=resource_type,
                operation="find",
                params={"application_id": "app-1", "id": "x", "valid_on": "1 Dec 2025, 3:00 PM|IST"}
            ))

            self.assertEqual(captured["valid_on"], 1764581400000, resource_type)

    def test_alert_config_valid_on_invalid_returns_elicitation(self):
        """An unparseable valid_on is rejected before reaching the client"""
        for resource_type in ("alert_config", "global_alert_config"):
            result = asyncio.run(self.router.manage_applications(
                resource_type=resource_type,
                operation="find",
                params={"application_id": "app-1", "id": "x", "valid_on": "garbage"}
            ))

            self.assertTrue(result.get("elicitation_needed"), resource_type)
            self.assertEqual(result["reason"], "invalid_time_params")
            self.assertEqual(result["api_error"][0]["field"], "valid_on")

    def test_settings_resolve_application_name_not_found(self):
        """Test settings resolution failure when application name is missing"""
        async def mock_get_all(*args, **kwargs):
            return [{"id": "app-1", "label": "OtherApp"}]

        self.mock_settings.execute_settings_operation = mock_get_all

        result = asyncio.run(self.router.manage_applications(
            resource_type="settings",
            operation="get",
            params={"resource_subtype": "application", "application_name": "MyApp"}
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("No application perspective found with name 'MyApp'", (result.get("error") or result.get("message", "")))


    def test_settings_resolve_application_name_success(self):
        """Test settings resolution success when application name is found"""
        async def mock_get_all(*args, **kwargs):
            return [
                {"id": "app-1", "label": "MyApp"},
                {"id": "app-2", "label": "OtherApp"}
            ]

        async def mock_get(*args, **kwargs):
            return {"id": "app-1", "label": "MyApp", "scope": "INCLUDE_ALL_DOWNSTREAM"}

        self.mock_settings.execute_settings_operation = mock_get_all

        result = asyncio.run(self.router.manage_applications(
            resource_type="settings",
            operation="get",
            params={"resource_subtype": "application", "application_name": "MyApp"}
        ))

        self.assertIn("results", result)
        self.assertEqual(result["resolved_id"], "app-1")

    def test_settings_resolve_application_name_case_insensitive(self):
        """Test settings resolution is case-insensitive"""
        async def mock_get_all(*args, **kwargs):
            return [{"id": "app-1", "label": "MyApp"}]

        self.mock_settings.execute_settings_operation = mock_get_all

        result = asyncio.run(self.router.manage_applications(
            resource_type="settings",
            operation="get",
            params={"resource_subtype": "application", "application_name": "myapp"}
        ))

        self.assertIn("results", result)
        self.assertEqual(result["resolved_id"], "app-1")

    def test_settings_resolve_application_name_non_list_response(self):
        """Test settings resolution when get_all returns non-list"""
        async def mock_get_all(*args, **kwargs):
            return {"error": "Failed to fetch"}

        self.mock_settings.execute_settings_operation = mock_get_all

        result = asyncio.run(self.router.manage_applications(
            resource_type="settings",
            operation="get",
            params={"resource_subtype": "application", "application_name": "MyApp"}
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("Failed to retrieve application perspectives for name resolution", (result.get("error") or result.get("message", "")))

    def test_alert_config_resolve_application_name_error(self):
        """Test alert_config when application name resolution fails"""
        async def mock_resolve(application_name, ctx):
            return {"error": "Application not found"}

        async def mock_execute(*args, **kwargs):
            return {"alerts": []}

        self.router._get_application_id_by_name = mock_resolve
        self.mock_alert.execute_alert_config_operation = mock_execute

        result = asyncio.run(self.router.manage_applications(
            resource_type="alert_config",
            operation="find",
            params={"application_name": "NonExistentApp"}
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("Failed to resolve application name", (result.get("error") or result.get("message", "")))

    def test_global_alert_config_resolve_application_name_success(self):
        """Test global_alert_config resolves application_name to application_id"""
        async def mock_resolve(application_name, ctx):
            return {"application_id": "resolved-app", "application_name": application_name}

        async def mock_execute(*args, **kwargs):
            return {"alerts": []}

        self.router._get_application_id_by_name = mock_resolve
        self.mock_global_alert.execute_alert_config_operation = mock_execute

        result = asyncio.run(self.router.manage_applications(
            resource_type="global_alert_config",
            operation="find",
            params={"application_name": "MyApp"}
        ))

        self.assertEqual(result["application_id"], "resolved-app")
        self.assertEqual(result["resource_type"], "global_alert_config")

    def test_global_alert_config_resolve_application_name_error(self):
        """Test global_alert_config when application name resolution fails"""
        async def mock_resolve(application_name, ctx):
            return {"error": "Application not found"}

        self.router._get_application_id_by_name = mock_resolve

        result = asyncio.run(self.router.manage_applications(
            resource_type="global_alert_config",
            operation="find",
            params={"application_name": "NonExistentApp"}
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("Failed to resolve application name", (result.get("error") or result.get("message", "")))

    def test_alert_config_invalid_operation(self):
        """Test alert_config with invalid operation"""
        result = asyncio.run(self.router.manage_applications(
            resource_type="alert_config",
            operation="invalid_operation",
            params={"application_id": "app-123"}
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("Invalid operation", (result.get("error") or result.get("message", "")))

    def test_global_alert_config_invalid_operation(self):
        """Test global_alert_config with invalid operation"""
        result = asyncio.run(self.router.manage_applications(
            resource_type="global_alert_config",
            operation="invalid_operation",
            params={"application_id": "app-123"}
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("Invalid operation", (result.get("error") or result.get("message", "")))

    def test_settings_invalid_operation(self):
        """Test settings with invalid operation"""
        result = asyncio.run(self.router.manage_applications(
            resource_type="settings",
            operation="invalid_operation",
            params={"resource_subtype": "application"}
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("Invalid operation", (result.get("error") or result.get("message", "")))

    def test_get_application_id_by_name_success(self):
        """Test _get_application_id_by_name with successful resolution"""
        async def run_test():
            async def mock_get_apps(*args, **kwargs):
                return {
                    "items": [
                        {"id": "app-1", "label": "MyApp"},
                        {"id": "app-2", "label": "OtherApp"}
                    ]
                }

            self.mock_resources._get_applications_internal = mock_get_apps

            result = await self.router._get_application_id_by_name("MyApp", None)

            self.assertIn("application_id", result)
            self.assertEqual(result["application_id"], "app-1")
            self.assertEqual(result["application_name"], "MyApp")

        asyncio.run(run_test())

    def test_get_application_id_by_name_case_insensitive(self):
        """Test _get_application_id_by_name is case-insensitive"""
        async def run_test():
            async def mock_get_apps(*args, **kwargs):
                return {
                    "items": [{"id": "app-1", "label": "MyApp"}]
                }

            self.mock_resources._get_applications_internal = mock_get_apps

            result = await self.router._get_application_id_by_name("myapp", None)

            self.assertEqual(result["application_id"], "app-1")

        asyncio.run(run_test())

    def test_get_application_id_by_name_no_exact_match(self):
        """Test _get_application_id_by_name returns first result when no exact match"""
        async def run_test():
            async def mock_get_apps(*args, **kwargs):
                return {
                    "items": [
                        {"id": "app-1", "label": "SimilarApp"},
                        {"id": "app-2", "label": "OtherApp"}
                    ]
                }

            self.mock_resources._get_applications_internal = mock_get_apps

            result = await self.router._get_application_id_by_name("MyApp", None)

            self.assertEqual(result["application_id"], "app-1")
            self.assertEqual(result["application_name"], "SimilarApp")

        asyncio.run(run_test())

    def test_get_application_id_by_name_no_items(self):
        """Test _get_application_id_by_name when no applications found"""
        async def run_test():
            async def mock_get_apps(*args, **kwargs):
                return {"items": []}

            self.mock_resources._get_applications_internal = mock_get_apps

            result = await self.router._get_application_id_by_name("MyApp", None)

            self.assertTrue("error" in result or result.get("elicitation_needed"))
            self.assertIn("No application found", (result.get("error") or result.get("message", "")))

        asyncio.run(run_test())

    def test_get_application_id_by_name_non_dict_result(self):
        """Test _get_application_id_by_name when API returns non-dict"""
        async def run_test():
            async def mock_get_apps(*args, **kwargs):
                return []

            self.mock_resources._get_applications_internal = mock_get_apps

            result = await self.router._get_application_id_by_name("MyApp", None)

            self.assertTrue("error" in result or result.get("elicitation_needed"))

        asyncio.run(run_test())

    def test_get_application_id_by_name_exception(self):
        """Test _get_application_id_by_name exception handling"""
        async def run_test():
            async def mock_get_apps(*args, **kwargs):
                raise Exception("API error")

            self.mock_resources._get_applications_internal = mock_get_apps

            result = await self.router._get_application_id_by_name("MyApp", None)

            self.assertTrue("error" in result or result.get("elicitation_needed"))
            self.assertIn("Failed to fetch application ID", (result.get("error") or result.get("message", "")))

        asyncio.run(run_test())

    def test_get_application_id_by_name_item_without_id(self):
        """Test _get_application_id_by_name when item has no ID"""
        async def run_test():
            async def mock_get_apps(*args, **kwargs):
                return {
                    "items": [{"label": "MyApp"}]  # Missing id
                }

            self.mock_resources._get_applications_internal = mock_get_apps

            result = await self.router._get_application_id_by_name("MyApp", None)

            self.assertTrue("error" in result or result.get("elicitation_needed"))

        asyncio.run(run_test())

    def test_metrics_datetime_conversion_success(self):
        """Valid datetime string for time_frame.to is converted to int and proceeds."""
        captured = {}

        async def mock_get_metrics(*args, **kwargs):
            captured["time_frame"] = kwargs.get("time_frame")
            return {"items": [1, 2, 3]}

        self.mock_call_group.get_grouped_calls_metrics = mock_get_metrics

        result = asyncio.run(self.router.manage_applications(
            resource_type="metrics",
            operation="get_grouped_calls_metrics",
            params={"time_frame": {"to": "2021-01-01 00:00:00", "windowSize": 3600000}}
        ))

        self.assertFalse(result.get("elicitation_needed", False))
        self.assertEqual(result["resource_type"], "metrics")
        self.assertIn("results", result)

    def test_metrics_valid_datetime_string_gets_converted(self):
        """A valid human-readable datetime string is converted to an integer timestamp."""
        captured = {}

        async def mock_get_metrics(*args, **kwargs):
            captured["time_frame"] = kwargs.get("time_frame")
            return {"items": []}

        self.mock_call_group.get_grouped_calls_metrics = mock_get_metrics

        result = asyncio.run(self.router.manage_applications(
            resource_type="metrics",
            operation="get_grouped_calls_metrics",
            params={"time_frame": {"to": "19 March 2026, 2:47 PM|IST", "windowSize": 3600000}}
        ))

        self.assertFalse(result.get("elicitation_needed", False))
        self.assertEqual(result["resource_type"], "metrics")
        # time_frame.to must have been converted from string to integer
        if captured.get("time_frame"):
            self.assertIsInstance(captured["time_frame"].get("to"), int)

    def test_metrics_with_all_optional_params(self):
        """Test metrics with all optional parameters"""
        async def mock_get_metrics(*args, **kwargs):
            return {"items": []}

        self.mock_call_group.get_grouped_calls_metrics = mock_get_metrics

        result = asyncio.run(self.router.manage_applications(
            resource_type="metrics",
            operation="application",
            params={
                "query": "test query",
                "metrics": [{"metric": "calls.count"}],
                "time_frame": {"to": 1234567890000, "windowSize": 3600000},
                "tag_filter_expression": {"type": "TAG_FILTER"},
                "group": {"groupbyTag": "service.name"},
                "order": {"by": "calls.count", "direction": "DESC"},
                "pagination": {"page": 1, "pageSize": 50},
                "include_internal": True,
                "include_synthetic": False
            }
        ))

        self.assertEqual(result["resource_type"], "metrics")
        self.assertIn("results", result)

    def test_manage_applications_with_none_params(self):
        """Test manage_applications initializes params when None"""
        result = asyncio.run(self.router.manage_applications(
            resource_type="invalid_type",
            operation="test",
            params=None
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))

    def test_analyze_invalid_operation(self):
        result = asyncio.run(self.router.manage_applications(
            resource_type="analyze",
            operation="invalid_operation",
            params={}
        ))
        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("Invalid operation", (result.get("error") or result.get("message", "")))

    def test_analyze_timeframe_conversion_error(self):
        result = asyncio.run(self.router.manage_applications(
            resource_type="analyze",
            operation="get_all_traces",
            params={"payload": {"timeFrame": {"to": "not-a-date", "windowSize": 3600000}}}
        ))
        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertEqual(result["resource_type"], "analyze")

    def test_analyze_ingestion_time_conversion_error(self):
        result = asyncio.run(self.router.manage_applications(
            resource_type="analyze",
            operation="get_trace_details",
            params={"id": "trace-1", "ingestionTime": "bad-date-time"}
        ))
        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertEqual(result["resource_type"], "analyze")

    def test_analyze_routes_get_trace_groups(self):
        async def mock_execute(*args, **kwargs):
            return {"items": [{"group": "service-a"}], "itemCount": 1}

        self.mock_analyze.execute_analyze_operation = mock_execute

        result = asyncio.run(self.router.manage_applications(
            resource_type="analyze",
            operation="get_trace_groups",
            params={"payload": {"timeFrame": {"to": 1710658800000, "windowSize": 3600000}}}
        ))

        self.assertEqual(result["resource_type"], "analyze")
        self.assertEqual(result["operation"], "get_trace_groups")
        self.assertIn("results", result)

    def test_analyze_converts_ingestion_time_datetime_and_routes(self):
        captured = {}

        async def mock_execute(*args, **kwargs):
            captured.update(kwargs.get("params", {}))
            return {"items": []}

        self.mock_analyze.execute_analyze_operation = mock_execute

        result = asyncio.run(self.router.manage_applications(
            resource_type="analyze",
            operation="get_trace_details",
            params={"id": "trace-1", "ingestionTime": "19 March 2026, 2:47 PM|IST"}
        ))

        self.assertEqual(result["resource_type"], "analyze")
        self.assertIn("results", result)
        self.assertIsInstance(captured.get("ingestionTime"), int)
        # ingestionTime is in seconds: 19 March 2026, 2:47 PM IST = 09:17 UTC
        self.assertEqual(captured["ingestionTime"], 1773911820)

    def _run_get_trace_details(self, ingestion_time):
        captured = {}

        async def mock_execute(*args, **kwargs):
            captured.update(kwargs.get("params", {}))
            return {"items": []}

        self.mock_analyze.execute_analyze_operation = mock_execute
        result = asyncio.run(self.router.manage_applications(
            resource_type="analyze",
            operation="get_trace_details",
            params={"id": "trace-1", "ingestionTime": ingestion_time}
        ))
        return result, captured

    def test_analyze_ingestion_time_seconds_epoch_passes_through(self):
        result, captured = self._run_get_trace_details(1773911820)
        self.assertIn("results", result)
        self.assertEqual(captured["ingestionTime"], 1773911820)

    def test_analyze_ingestion_time_rejects_millisecond_epoch(self):
        """A millisecond value would be a date in year 58000 when read as seconds."""
        result, captured = self._run_get_trace_details(1773911820000)
        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("milliseconds", result.get("error") or result.get("message", ""))
        self.assertEqual(captured, {})

    def test_analyze_ingestion_time_rejects_zero_and_implausible_values(self):
        for value in (0, 5, -1):
            with self.subTest(value=value):
                result, captured = self._run_get_trace_details(value)
                self.assertTrue("error" in result or result.get("elicitation_needed"))
                self.assertEqual(captured, {})

    def test_analyze_ingestion_time_relative_resolves_in_seconds(self):
        result, captured = self._run_get_trace_details("2 hours ago")
        self.assertIn("results", result)
        self.assertLess(abs(captured["ingestionTime"] - (utc_now_ms() // 1000 - 7200)), 10)

    def test_analyze_time_frame_to_zero_is_dropped_not_forwarded(self):
        captured = {}

        async def mock_execute(*args, **kwargs):
            captured.update(kwargs.get("params", {}))
            return {"items": []}

        self.mock_analyze.execute_analyze_operation = mock_execute
        result = asyncio.run(self.router.manage_applications(
            resource_type="analyze",
            operation="get_all_traces",
            params={"payload": {"timeFrame": {"to": 0, "windowSize": 3600000}}}
        ))
        self.assertIn("results", result)
        self.assertNotIn("to", captured["payload"]["timeFrame"])

    def test_analyze_time_frame_to_relative_and_inline_zone(self):
        for value, check in (("2 days ago", lambda v: v < utc_now_ms()),
                             ("now", lambda v: abs(v - utc_now_ms()) < 10_000),
                             ("2026-03-10T14:00:00.000Z", lambda v: v == 1773151200000),
                             ("10 March 2026, 2:00 PM IST", lambda v: v == 1773131400000)):
            with self.subTest(value=value):
                captured = {}

                async def mock_execute(*args, _c=captured, **kwargs):
                    _c.update(kwargs.get("params", {}))
                    return {"items": []}

                self.mock_analyze.execute_analyze_operation = mock_execute
                asyncio.run(self.router.manage_applications(
                    resource_type="analyze", operation="get_all_traces",
                    params={"payload": {"timeFrame": {"to": value, "windowSize": 3600000}}}
                ))
                self.assertTrue(check(captured["payload"]["timeFrame"]["to"]))

    def test_analyze_time_frame_to_seconds_epoch_is_rejected(self):
        result = asyncio.run(self.router.manage_applications(
            resource_type="analyze", operation="get_all_traces",
            params={"payload": {"timeFrame": {"to": 1773151200, "windowSize": 3600000}}}
        ))
        self.assertTrue("error" in result or result.get("elicitation_needed"))

    def test_get_error_messages_by_application_name_success(self):
        """Test get_error_messages_by_application_name with exact application name match"""
        async def mock_get_apps_internal(*args, **kwargs):
            return {
                "items": [
                    {"id": "app_12345", "label": "TestApp"}
                ]
            }

        async def mock_query_call_groups(*args, **kwargs):
            return {
                "items": [
                    {
                        "name": "GET /api/checkout",
                        "metrics": {
                            "erroneousCalls.sum": [[1700000000000, 25]]
                        }
                    },
                    {
                        "name": "POST /api/login",
                        "metrics": {
                            "erroneousCalls.sum": [[1700000000000, 10]]
                        }
                    }
                ],
                "totalHits": 2,
                "canLoadMore": False
            }

        self.mock_resources._get_applications_internal = mock_get_apps_internal
        self.mock_call_group.query_call_groups = mock_query_call_groups

        result = asyncio.run(self.router.manage_applications(
            resource_type="resources",
            operation="get_error_messages_by_application_name",
            params={"application_name": "TestApp", "time_range": "last 5 minutes"}
        ))

        self.assertEqual(result["resource_type"], "resources")
        self.assertEqual(result["operation"], "get_error_messages_by_application_name")
        self.assertEqual(result["application_name"], "TestApp")
        self.assertIn("results", result)
        self.assertEqual(len(result["results"]["items"]), 2)
        self.assertEqual(result["results"]["items"][0]["endpoint"], "GET /api/checkout")
        self.assertEqual(result["results"]["items"][0]["erroneous_calls"], 25)
        self.assertIn("display_markdown", result)
        self.assertIn("GET /api/checkout — 25 erroneous calls", result["display_markdown"])

    def test_get_error_messages_by_application_name_by_id(self):
        """Test get_error_messages_by_application_name with application_id"""
        async def mock_settings(*args, **kwargs):
            return {"id": "1234567890123456", "label": "MyResolvedApp"}

        async def mock_query_call_groups(*args, **kwargs):
            return {
                "items": [
                    {
                        "name": "GET /orders",
                        "metrics": {"erroneousCalls.sum": [[1700000000000, 5]]}
                    }
                ],
                "totalHits": 1
            }

        self.mock_settings.execute_settings_operation = mock_settings
        self.mock_call_group.query_call_groups = mock_query_call_groups

        result = asyncio.run(self.router.manage_applications(
            resource_type="resources",
            operation="get_error_messages_by_application_name",
            params={"application_id": "1234567890123456"}
        ))

        self.assertEqual(result["operation"], "get_error_messages_by_application_name")
        self.assertEqual(result["application_name"], "MyResolvedApp")
        self.assertEqual(len(result["results"]["items"]), 1)

    def test_get_error_messages_by_application_name_missing_params(self):
        """Test get_error_messages_by_application_name without application_name or application_id"""
        result = asyncio.run(self.router.manage_applications(
            resource_type="resources",
            operation="get_error_messages_by_application_name",
            params={}
        ))

        self.assertIn("error", result)
        self.assertIn("requires 'application_name' or 'application_id'", result["error"])

    def test_get_error_messages_by_application_name_not_found(self):
        """Test get_error_messages_by_application_name when application is not found"""
        async def mock_get_apps_internal(*args, **kwargs):
            return {"items": []}

        self.mock_resources._get_applications_internal = mock_get_apps_internal

        result = asyncio.run(self.router.manage_applications(
            resource_type="resources",
            operation="get_error_messages_by_application_name",
            params={"application_name": "NonExistentApp"}
        ))

        self.assertIn("error", result)
        self.assertIn("No application found with name 'NonExistentApp'", result["error"])

    def test_get_error_messages_by_application_name_ambiguous_elicitation(self):
        """Test get_error_messages_by_application_name when application name is ambiguous"""
        async def mock_get_apps_internal(*args, **kwargs):
            # In strict mode, substring matches return candidates
            return {
                "items": [
                    {"id": "app_1", "label": "AppOne"},
                    {"id": "app_2", "label": "AppTwo"}
                ]
            }

        self.mock_resources._get_applications_internal = mock_get_apps_internal

        result = asyncio.run(self.router.manage_applications(
            resource_type="resources",
            operation="get_error_messages_by_application_name",
            params={"application_name": "App"}
        ))

        self.assertTrue(result.get("elicitation_needed"))
        self.assertEqual(result.get("reason"), "ambiguous_application_name")
        self.assertIn("candidates", result)
        self.assertEqual(len(result["candidates"]), 2)

    def test_get_error_messages_by_application_name_invalid_time_range(self):
        """Test get_error_messages_by_application_name with invalid time range"""
        result = asyncio.run(self.router.manage_applications(
            resource_type="resources",
            operation="get_error_messages_by_application_name",
            params={"application_name": "TestApp", "time_range": "invalid_range_123"}
        ))

        self.assertIn("error", result)
        self.assertIn("Unsupported time_range", result["error"])

    def test_get_error_messages_by_application_name_invalid_timezone(self):
        """Test get_error_messages_by_application_name with invalid timezone"""
        result = asyncio.run(self.router.manage_applications(
            resource_type="resources",
            operation="get_error_messages_by_application_name",
            params={"application_name": "TestApp", "timezone": "Invalid/Timezone"}
        ))

        self.assertIn("error", result)
        self.assertIn("Invalid timezone 'Invalid/Timezone'", result["error"])

    def test_get_error_messages_by_application_name_call_groups_error(self):
        """Test get_error_messages_by_application_name when query_call_groups returns an error"""
        async def mock_get_apps_internal(*args, **kwargs):
            return {"items": [{"id": "app_1", "label": "TestApp"}]}

        async def mock_query_call_groups(*args, **kwargs):
            return {"error": "Failed to retrieve call groups"}

        self.mock_resources._get_applications_internal = mock_get_apps_internal
        self.mock_call_group.query_call_groups = mock_query_call_groups

        result = asyncio.run(self.router.manage_applications(
            resource_type="resources",
            operation="get_error_messages_by_application_name",
            params={"application_name": "TestApp"}
        ))

        self.assertIn("error", result)
        self.assertEqual(result["error"], "Failed to retrieve call groups")

    def test_get_error_messages_by_application_name_page_navigation(self):
        """Test navigation operation like error_page_2:TestApp|last 5 minutes@1700000000000"""
        async def mock_get_apps_internal(*args, **kwargs):
            return {"items": [{"id": "app_1", "label": "TestApp"}]}

        async def mock_query_call_groups(*args, **kwargs):
            return {
                "items": [
                    {"name": f"endpoint-{i}", "metrics": {"erroneousCalls.sum": [[1700000000000, 10 - i]]}}
                    for i in range(25)
                ],
                "totalHits": 25
            }

        self.mock_resources._get_applications_internal = mock_get_apps_internal
        self.mock_call_group.query_call_groups = mock_query_call_groups

        result = asyncio.run(self.router.manage_applications(
            resource_type="resources",
            operation="error_page_2:TestApp|last 5 minutes@1700000000000",
            params={"page_size": 10}
        ))

        self.assertEqual(result["operation"], "get_error_messages_by_application_name")
        self.assertEqual(result["pagination"]["page"], 2)
        self.assertEqual(len(result["results"]["items"]), 10)
        self.assertEqual(result["results"]["items"][0]["endpoint"], "endpoint-10")


class TestApplicationCatalogRouterVarFrom(unittest.TestCase):
    """Router-level var_from handling for catalog get_tag_catalog / get_metric_catalog."""

    def setUp(self):
        TestApplicationSmartRouterMCPTool.setUp(self)
        self.captured = {}

        async def capture(*args, **kwargs):
            self.captured["var_from"] = kwargs["var_from"]
            return {"tags": []}

        self.mock_catalog.get_application_tag_catalog = capture

    def _call(self, **extra):
        params = {"use_case": "GROUPING", "data_source": "CALLS", **extra}
        return asyncio.run(self.router.manage_applications(
            resource_type="catalog", operation="get_tag_catalog", params=params))

    def test_omitted_none_zero_and_empty_are_all_forwarded_as_none(self):
        self._call()
        self.assertIsNone(self.captured["var_from"])
        for empty in (None, 0, ""):
            with self.subTest(empty=empty):
                self.captured.clear()
                result = self._call(var_from=empty)
                self.assertNotIn("elicitation_needed", result)
                self.assertIsNone(self.captured["var_from"])

    def test_now_and_relative_values_resolve(self):
        for value, offset in (("now", 0), ("2 days ago", 172_800_000), ("yesterday", 86_400_000)):
            with self.subTest(value=value):
                self._call(var_from=value)
                self.assertLess(abs(self.captured["var_from"] - (utc_now_ms() - offset)), 10_000)

    def test_zone_and_iso_forms_resolve_to_the_same_instant(self):
        for value in ("10 March 2026, 2:00 PM IST", "2026-03-10 14:00:00|IST", "2026-03-10T08:30:00Z",
                      "2026-03-10T08:30:00.000Z", "2026-03-10T14:00:00+05:30"):
            with self.subTest(value=value):
                self._call(var_from=value)
                self.assertEqual(self.captured["var_from"], 1773131400000)

    def test_millisecond_epoch_passes_through(self):
        self._call(var_from=1773131400000)
        self.assertEqual(self.captured["var_from"], 1773131400000)

    def test_seconds_negative_and_garbage_are_rejected(self):
        for bad in (1773131400, -5, "not a date", "99999999999 days ago"):
            with self.subTest(bad=bad):
                self.captured.clear()
                result = self._call(var_from=bad)
                self.assertEqual(result["reason"], "invalid_time_params")
                self.assertEqual(result["api_error"][0]["field"], "var_from")
                self.assertNotIn("var_from", self.captured)

    def test_metric_catalog_ignores_var_from_but_still_validates_it(self):
        async def metrics(*args, **kwargs):
            return {"metrics": []}
        self.mock_catalog.get_application_metric_catalog = metrics
        ok = asyncio.run(self.router.manage_applications(
            resource_type="catalog", operation="get_metric_catalog", params={"var_from": "now"}))
        self.assertIn("results", ok)
        bad = asyncio.run(self.router.manage_applications(
            resource_type="catalog", operation="get_metric_catalog", params={"var_from": 1773131400}))
        self.assertEqual(bad["reason"], "invalid_time_params")


if __name__ == '__main__':
    unittest.main()


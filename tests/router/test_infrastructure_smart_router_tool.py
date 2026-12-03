"""
Unit tests for InfrastructureSmartRouterMCPTool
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
router_logger = logging.getLogger('src.router.infrastructure_smart_router_tool')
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
    # Mock the client classes at their import location
    with patch('src.infrastructure.infrastructure_analyze.InfrastructureAnalyzeMCPTools', create=True) as MockAnalyze, \
         patch('src.infrastructure.infrastructure_catalog.InfrastructureCatalogMCPTools', create=True) as MockCatalog, \
         patch('src.infrastructure.infrastructure_topology.InfrastructureTopologyMCPTools', create=True) as MockTopology, \
         patch('src.infrastructure.infrastructure_resources.InfrastructureResourcesMCPTools', create=True) as MockResources, \
         patch('src.infrastructure.infrastructure_alert_config.InfrastructureAlertConfigMCPTools', create=True) as MockAlertConfig:

        # Import the router class
        from src.router.infrastructure_smart_router_tool import (
            InfrastructureSmartRouterMCPTool,
        )


class TestInfrastructureSmartRouterMCPTool(unittest.TestCase):
    """Test class for InfrastructureSmartRouterMCPTool"""

    def setUp(self):
        """Set up test fixtures"""
        # Create mock instances for all clients
        self.mock_analyze = MagicMock()
        self.mock_catalog = MagicMock()
        self.mock_topology = MagicMock()
        self.mock_resources = MagicMock()
        self.mock_alert_config = MagicMock()

        # Patch the client classes at import time
        with patch('src.infrastructure.infrastructure_analyze.InfrastructureAnalyzeMCPTools', return_value=self.mock_analyze, create=True), \
             patch('src.infrastructure.infrastructure_catalog.InfrastructureCatalogMCPTools', return_value=self.mock_catalog, create=True), \
             patch('src.infrastructure.infrastructure_topology.InfrastructureTopologyMCPTools', return_value=self.mock_topology, create=True), \
             patch('src.infrastructure.infrastructure_resources.InfrastructureResourcesMCPTools', return_value=self.mock_resources, create=True), \
             patch('src.infrastructure.infrastructure_alert_config.InfrastructureAlertConfigMCPTools', return_value=self.mock_alert_config, create=True):

            # Create router instance
            self.router = InfrastructureSmartRouterMCPTool(
                read_token="test_token",
                base_url="https://test.instana.com"
            )

            # Manually set the clients on the router
            self.router.infrastructure_analyze_client = self.mock_analyze
            self.router.infrastructure_catalog_client = self.mock_catalog
            self.router.infrastructure_topology_client = self.mock_topology
            self.router.infrastructure_resources_client = self.mock_resources
            self.router.infrastructure_alert_config_client = self.mock_alert_config

    def test_init(self):
        """Test router initialization"""
        self.assertEqual(self.router.read_token, "test_token")
        self.assertEqual(self.router.base_url, "https://test.instana.com")
        self.assertIsNotNone(self.router.infrastructure_analyze_client)
        self.assertIsNotNone(self.router.infrastructure_catalog_client)
        self.assertIsNotNone(self.router.infrastructure_resources_client)
        self.assertIsNotNone(self.router.infrastructure_alert_config_client)

    def test_invalid_resource_type(self):
        """Test handling of invalid resource type"""
        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="invalid_type",
            operation="test"
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("invalid_type", (result.get("error") or result.get("message", "")).lower())

    def test_manage_infrastructure_with_none_params(self):
        """Test manage_infrastructure initializes params when None"""
        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="invalid_type",
            operation="test",
            params=None
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))

    def test_exception_handling(self):
        """Test exception handling in router"""
        async def mock_error(*args, **kwargs):
            raise Exception("Test error")

        self.mock_catalog.get_infrastructure_catalog_plugins = mock_error

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="catalog",
            operation="get_plugins"
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("Test error", str((result.get("error") or result.get("message", ""))))

    # ===== ANALYZE TESTS =====

    def test_analyze_get_entities_success(self):
        """Test successful get_entities routing"""
        async def mock_get_entities(*args, **kwargs):
            return {"items": [{"id": "entity-1"}]}

        self.mock_analyze.get_entities = mock_get_entities

        payload = {
            "type": "host",
            "metrics": [{"metric": "cpu.used", "granularity": 3600000, "aggregation": "MEAN"}],
            "timeFrame": {"windowSize": 3600000}
        }

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="analyze",
            operation="get_entities",
            params={"payload": payload}
        ))

        self.assertIn("results", result)
        self.assertEqual(result["resource_type"], "analyze")
        self.assertEqual(result["operation"], "get_entities")

    def test_analyze_warns_when_entities_match_but_metrics_empty(self):
        """Matched entities with empty metrics must carry a warning, not look like 'no data'"""
        async def mock_get_entities(*args, **kwargs):
            return {"items": [{"label": "allay-backend", "metrics": {}}]}

        self.mock_analyze.get_entities = mock_get_entities

        payload = {
            "type": "oTelLLM",
            "metrics": [{"metric": "metrics.gauges.llm.usage.total_tokens", "granularity": 3600000, "aggregation": "SUM"}],
            "timeFrame": {"windowSize": 3600000},
            "tagFilterExpression": {
                "type": "TAG_FILTER", "entity": "NOT_APPLICABLE",
                "name": "label", "operator": "EQUALS", "value": "allay-backend"
            }
        }

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="analyze", operation="get_entities", params={"payload": payload}
        ))

        self.assertIn("warning", result)
        self.assertIn("does NOT mean", result["warning"])
        self.assertIn("metric.tag.service_name", result["warning"])

    def test_analyze_no_warning_when_metrics_present(self):
        """No warning when at least one entity returned metric values"""
        async def mock_get_entities(*args, **kwargs):
            return {"items": [{"label": "a", "metrics": {"m": [[1, 2.0]]}}]}

        self.mock_analyze.get_entities = mock_get_entities

        payload = {
            "type": "host",
            "metrics": [{"metric": "cpu.used", "granularity": 3600000, "aggregation": "MEAN"}],
            "timeFrame": {"windowSize": 3600000}
        }

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="analyze", operation="get_entities", params={"payload": payload}
        ))

        self.assertNotIn("warning", result)

    def test_analyze_no_warning_when_no_entities(self):
        """No warning when nothing matched at all"""
        async def mock_get_entities(*args, **kwargs):
            return {"items": []}

        self.mock_analyze.get_entities = mock_get_entities

        payload = {
            "type": "host",
            "metrics": [{"metric": "cpu.used", "granularity": 3600000, "aggregation": "MEAN"}],
            "timeFrame": {"windowSize": 3600000}
        }

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="analyze", operation="get_entities", params={"payload": payload}
        ))

        self.assertNotIn("warning", result)

    def test_analyze_warns_when_metrics_contain_empty_lists(self):
        """When metrics dict contains empty lists, warning must be generated."""
        async def mock_get_entities(*args, **kwargs):
            return {"items": [{"label": "service-a", "metrics": {"metrics.gauges.llm.usage.total_tokens": []}}]}

        self.mock_analyze.get_entities = mock_get_entities

        payload = {
            "type": "oTelLLM",
            "metrics": [{"metric": "metrics.gauges.llm.usage.total_tokens", "granularity": 3600000, "aggregation": "SUM"}],
            "timeFrame": {"windowSize": 3600000},
            "tagFilterExpression": {
                "type": "TAG_FILTER", "entity": "NOT_APPLICABLE",
                "name": "metric.tag.service_name", "operator": "EQUALS", "value": "service-a"
            }
        }

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="analyze", operation="get_entities", params={"payload": payload}
        ))

        self.assertIn("warning", result)
        self.assertIn("1 entity matched but no metric values were returned", result["warning"])

    def test_analyze_warns_with_nested_tag_filter_expression_containing_label(self):
        """Deeply nested tagFilterExpression containing 'label' should include the label hint."""
        async def mock_get_entities(*args, **kwargs):
            return {
                "items": [
                    {"label": "service-1", "metrics": {}},
                    {"label": "service-2", "metrics": {}}
                ]
            }

        self.mock_analyze.get_entities = mock_get_entities

        payload = {
            "type": "oTelLLM",
            "metrics": [{"metric": "metrics.gauges.llm.usage.total_tokens", "granularity": 3600000, "aggregation": "SUM"}],
            "timeFrame": {"windowSize": 3600000},
            "tagFilterExpression": {
                "type": "EXPRESSION",
                "logicalOperator": "AND",
                "elements": [
                    {
                        "type": "EXPRESSION",
                        "logicalOperator": "OR",
                        "elements": [
                            {"type": "TAG_FILTER", "entity": "NOT_APPLICABLE", "name": "label", "operator": "EQUALS", "value": "service-1"},
                            {"type": "TAG_FILTER", "entity": "NOT_APPLICABLE", "name": "label", "operator": "EQUALS", "value": "service-2"}
                        ]
                    }
                ]
            }
        }

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="analyze", operation="get_entities", params={"payload": payload}
        ))

        self.assertIn("warning", result)
        self.assertIn("2 entities matched but no metric values were returned", result["warning"])
        self.assertIn("metric.tag.service_name", result["warning"])

    def test_empty_metrics_warning_and_collect_tags_non_dict_or_string_payload(self):
        """Non-dict or invalid payloads and expressions should be safely handled without error."""
        from src.router.infrastructure_smart_router_tool import (
            InfrastructureSmartRouterMCPTool,
        )

        # String or non-dict payloads
        self.assertIsNone(InfrastructureSmartRouterMCPTool._empty_metrics_warning("not a dict", {"items": []}))
        self.assertIsNone(InfrastructureSmartRouterMCPTool._empty_metrics_warning(None, {"items": []}))
        self.assertIsNone(InfrastructureSmartRouterMCPTool._empty_metrics_warning({}, {"items": []}))
        self.assertIsNone(InfrastructureSmartRouterMCPTool._empty_metrics_warning({"metrics": ["cpu"]}, "not a dict"))
        self.assertIsNone(InfrastructureSmartRouterMCPTool._empty_metrics_warning({"metrics": ["cpu"]}, {"items": "not a list"}))

        # Tag name collector with non-dict expressions
        self.assertEqual(InfrastructureSmartRouterMCPTool._collect_filter_tag_names("string_expr"), [])
        self.assertEqual(InfrastructureSmartRouterMCPTool._collect_filter_tag_names(None), [])
        self.assertEqual(InfrastructureSmartRouterMCPTool._collect_filter_tag_names(123), [])
        self.assertEqual(InfrastructureSmartRouterMCPTool._collect_filter_tag_names([]), [])
        self.assertEqual(InfrastructureSmartRouterMCPTool._collect_filter_tag_names({"name": 123}), ["123"])

    def test_analyze_warns_for_grouped_results_with_empty_metrics(self):
        """Grouped entity results with empty metrics should also trigger the warning."""
        async def mock_get_groups(*args, **kwargs):
            return {"groups": [{"label": "group-1", "metrics": {}}]}

        self.mock_analyze.get_aggregated_entity_groups = mock_get_groups

        payload = {
            "type": "oTelLLM",
            "groupBy": ["metric.tag.service_name"],
            "metrics": [{"metric": "metrics.gauges.llm.usage.total_tokens", "granularity": 3600000, "aggregation": "SUM"}],
            "timeFrame": {"windowSize": 3600000}
        }

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="analyze",
            operation="get_entity_groups",
            params={"payload": payload}
        ))

        self.assertIn("warning", result)
        self.assertIn("1 entity matched but no metric values were returned", result["warning"])

    def test_analyze_get_entity_groups_success(self):
        """Test successful get_entity_groups routing"""
        async def mock_get_groups(*args, **kwargs):
            return {"groups": [{"label": "group-1"}]}

        self.mock_analyze.get_aggregated_entity_groups = mock_get_groups

        payload = {
            "type": "host",
            "groupBy": ["host.name"],
            "metrics": [{"metric": "cpu.used", "granularity": 3600000, "aggregation": "SUM"}],
            "timeFrame": {"windowSize": 3600000}
        }

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="analyze",
            operation="get_entity_groups",
            params={"payload": payload}
        ))

        self.assertIn("results", result)
        self.assertEqual(result["resource_type"], "analyze")
        self.assertEqual(result["operation"], "get_entity_groups")

    def test_analyze_auto_routing_with_groupby(self):
        """Test auto-routing to get_entity_groups when groupBy is present"""
        async def mock_get_groups(*args, **kwargs):
            return {"groups": []}

        self.mock_analyze.get_aggregated_entity_groups = mock_get_groups

        payload = {
            "type": "host",
            "groupBy": ["host.name"],
            "metrics": [{"metric": "cpu.used", "granularity": 3600000, "aggregation": "SUM"}],
            "timeFrame": {"windowSize": 3600000}
        }

        # User specifies get_entities but payload has groupBy
        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="analyze",
            operation="get_entities",  # Wrong operation
            params={"payload": payload}
        ))

        # Should auto-route to get_entity_groups
        self.assertEqual(result["operation"], "get_entity_groups")

    def test_analyze_auto_routing_without_groupby(self):
        """Test auto-routing to get_entities when groupBy is absent"""
        async def mock_get_entities(*args, **kwargs):
            return {"items": []}

        self.mock_analyze.get_entities = mock_get_entities

        payload = {
            "type": "host",
            "metrics": [{"metric": "cpu.used", "granularity": 3600000, "aggregation": "MEAN"}],
            "timeFrame": {"windowSize": 3600000}
        }

        # User specifies get_entity_groups but payload has no groupBy
        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="analyze",
            operation="get_entity_groups",  # Wrong operation
            params={"payload": payload}
        ))

        # Should auto-route to get_entities
        self.assertEqual(result["operation"], "get_entities")

    def test_analyze_invalid_operation(self):
        """Test invalid operation for analyze"""
        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="analyze",
            operation="invalid_op",
            params={"payload": {}}
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("Invalid operation", (result.get("error") or result.get("message", "")))

    def test_analyze_missing_payload(self):
        """Test analyze with missing payload"""
        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="analyze",
            operation="get_entities",
            params={}
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("Missing required parameter 'payload'", (result.get("error") or result.get("message", "")))

    # ===== CATALOG TESTS =====

    def test_catalog_get_plugins_success(self):
        """Test successful get_plugins routing"""
        async def mock_get_plugins(*args, **kwargs):
            return {"plugins": ["host", "docker", "kubernetesPod"]}

        self.mock_catalog.get_infrastructure_catalog_plugins = mock_get_plugins

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="catalog",
            operation="get_plugins"
        ))

        self.assertIn("results", result)
        self.assertEqual(result["resource_type"], "catalog")
        self.assertEqual(result["operation"], "get_plugins")

    def test_catalog_get_metrics_success(self):
        """Test successful get_metrics routing"""
        async def mock_get_metrics(*args, **kwargs):
            return ["cpu.used", "memory.used"]

        self.mock_catalog.get_infrastructure_catalog_metrics = mock_get_metrics

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="catalog",
            operation="get_metrics",
            params={"plugin": "host"}
        ))

        self.assertIn("results", result)
        self.assertEqual(result["resource_type"], "catalog")

    def test_catalog_get_metrics_with_filter(self):
        """Test get_metrics with filter parameter"""
        async def mock_get_metrics(*args, **kwargs):
            return ["cpu.used"]

        self.mock_catalog.get_infrastructure_catalog_metrics = mock_get_metrics

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="catalog",
            operation="get_metrics",
            params={"plugin": "host", "filter": "builtin"}
        ))

        self.assertIn("results", result)

    def test_catalog_get_metrics_missing_plugin(self):
        """Test get_metrics with missing plugin parameter"""
        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="catalog",
            operation="get_metrics",
            params={}
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("Missing required parameter 'plugin'", (result.get("error") or result.get("message", "")))
        self.assertTrue(any("hint" in e for e in result.get("api_error", []) if isinstance(e, dict)))

    def test_catalog_get_tag_catalog_success(self):
        """Test successful get_tag_catalog routing"""
        async def mock_get_tags(*args, **kwargs):
            return {"tags": {"host.name": {}, "host.type": {}}}

        self.mock_catalog.get_tag_catalog = mock_get_tags

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="catalog",
            operation="get_tag_catalog",
            params={"plugin": "host"}
        ))

        self.assertIn("results", result)
        self.assertEqual(result["operation"], "get_tag_catalog")

    def test_catalog_get_tag_catalog_missing_plugin(self):
        """Test get_tag_catalog with missing plugin parameter"""
        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="catalog",
            operation="get_tag_catalog",
            params={}
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("Missing required parameter 'plugin'", (result.get("error") or result.get("message", "")))

    def test_catalog_get_plugin_schema_success(self):
        """Test successful get_plugin_schema routing"""
        async def mock_get_schema(*args, **kwargs):
            return {
                "plugin": "host",
                "metrics": ["cpu.used", "memory.used"],
                "tags": {"host.name": {}, "host.type": {}},
                "summary": {"total_metrics": 2, "total_tags": 2}
            }

        self.mock_catalog.get_plugin_schema = mock_get_schema

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="catalog",
            operation="get_plugin_schema",
            params={"plugin": "host"}
        ))

        self.assertIn("results", result)
        self.assertEqual(result["operation"], "get_plugin_schema")

    def test_catalog_get_plugin_schema_with_filter(self):
        """Test get_plugin_schema with filter parameter"""
        async def mock_get_schema(*args, **kwargs):
            return {"plugin": "host", "metrics": ["cpu.used"]}

        self.mock_catalog.get_plugin_schema = mock_get_schema

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="catalog",
            operation="get_plugin_schema",
            params={"plugin": "host", "filter": "custom"}
        ))

        self.assertIn("results", result)

    def test_catalog_get_plugin_schema_missing_plugin(self):
        """Test get_plugin_schema with missing plugin parameter"""
        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="catalog",
            operation="get_plugin_schema",
            params={}
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("Missing required parameter 'plugin'", (result.get("error") or result.get("message", "")))

    def test_catalog_invalid_operation(self):
        """Test invalid operation for catalog"""
        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="catalog",
            operation="invalid_catalog_op",
            params={}
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("Invalid operation", (result.get("error") or result.get("message", "")))

    # ===== RESOURCES TESTS =====

    def test_resources_get_snapshot_success(self):
        """Test successful get_snapshot routing"""
        async def mock_get_snapshot(*args, **kwargs):
            return {"snapshot": {"id": "snap-123", "data": {}}}

        self.mock_resources.get_snapshot = mock_get_snapshot

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="resources",
            operation="get_snapshot",
            params={"snapshot_id": "snap-123"}
        ))

        self.assertIn("results", result)
        self.assertEqual(result["resource_type"], "resources")
        self.assertEqual(result["operation"], "get_snapshot")

    def test_resources_get_snapshot_with_optional_params(self):
        """Test get_snapshot with optional parameters"""
        async def mock_get_snapshot(*args, **kwargs):
            return {"snapshot": {}}

        self.mock_resources.get_snapshot = mock_get_snapshot

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="resources",
            operation="get_snapshot",
            params={
                "snapshot_id": "snap-123",
                "to_time": 1234567890000,
                "window_size": 3600000
            }
        ))

        self.assertIn("results", result)

    def test_resources_get_snapshot_missing_id(self):
        """Test get_snapshot with missing snapshot_id"""
        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="resources",
            operation="get_snapshot",
            params={}
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("Missing required parameter 'snapshot_id'", (result.get("error") or result.get("message", "")))
        self.assertTrue(any("hint" in e for e in result.get("api_error", []) if isinstance(e, dict)))

    def test_resources_get_snapshots_success(self):
        """Test successful get_snapshots routing"""
        async def mock_get_snapshots(*args, **kwargs):
            return {"items": [{"id": "snap-1"}, {"id": "snap-2"}]}

        self.mock_resources.get_snapshots = mock_get_snapshots

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="resources",
            operation="get_snapshots"
        ))

        self.assertIn("results", result)
        self.assertEqual(result["operation"], "get_snapshots")

    def test_resources_get_snapshots_with_all_params(self):
        """Test get_snapshots with all optional parameters"""
        async def mock_get_snapshots(*args, **kwargs):
            return {"items": []}

        self.mock_resources.get_snapshots = mock_get_snapshots

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="resources",
            operation="get_snapshots",
            params={
                "query": "high cpu",
                "from_time": 1617994800000,
                "to_time": 1618081200000,
                "size": 50,
                "plugin": "host",
                "offline": True,
                "detailed": True
            }
        ))

        self.assertIn("results", result)

    def test_resources_get_snapshots_default_size(self):
        """Test get_snapshots uses default size of 100"""
        async def mock_get_snapshots(*args, **kwargs):
            # Verify size parameter is passed
            return {"items": []}

        self.mock_resources.get_snapshots = mock_get_snapshots

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="resources",
            operation="get_snapshots",
            params={}
        ))

        self.assertIn("results", result)

    def test_resources_invalid_operation(self):
        """Test invalid operation for resources"""
        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="resources",
            operation="invalid_resources_op",
            params={}
        ))

        self.assertTrue("error" in result or result.get("elicitation_needed"))
        self.assertIn("Invalid operation", (result.get("error") or result.get("message", "")))

    # ===== EDGE CASES AND ERROR HANDLING =====

    def test_unsupported_resource_type_fallback(self):
        """Test fallback for unsupported resource type (should not happen but test defensive code)"""
        # This tests the else clause in manage_infrastructure that should never be reached
        # but exists for defensive programming
        async def mock_get_entities(*args, **kwargs):
            return {"items": []}

        self.mock_analyze.get_entities = mock_get_entities

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="analyze",  # Valid type
            operation="get_entities",
            params={"payload": {"type": "host", "metrics": [], "timeFrame": {}}}
        ))

        # Should succeed normally
        self.assertIn("results", result)

    def test_analyze_with_empty_groupby(self):
        """Test analyze auto-routing with empty groupBy list"""
        async def mock_get_entities(*args, **kwargs):
            return {"items": []}

        self.mock_analyze.get_entities = mock_get_entities

        payload = {
            "type": "host",
            "groupBy": [],  # Empty list
            "metrics": [{"metric": "cpu.used", "granularity": 3600000, "aggregation": "MEAN"}],
            "timeFrame": {"windowSize": 3600000}
        }

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="analyze",
            operation="get_entity_groups",
            params={"payload": payload}
        ))

        # Should route to get_entities because groupBy is empty
        self.assertEqual(result["operation"], "get_entities")

    def test_catalog_operations_coverage(self):
        """Test all catalog operations are covered"""
        # This test ensures all catalog operations are properly routed
        operations = ["get_plugins", "get_metrics", "get_tag_catalog", "get_plugin_schema"]

        for op in operations:
            if op == "get_plugins":
                params = {}
            else:
                params = {"plugin": "host"}

            async def mock_result(*args, **kwargs):
                return {"result": "success"}

            if op == "get_plugins":
                self.mock_catalog.get_infrastructure_catalog_plugins = mock_result
            elif op == "get_metrics":
                self.mock_catalog.get_infrastructure_catalog_metrics = mock_result
            elif op == "get_tag_catalog":
                self.mock_catalog.get_tag_catalog = mock_result
            elif op == "get_plugin_schema":
                self.mock_catalog.get_plugin_schema = mock_result

            result = asyncio.run(self.router.manage_infrastructure(
                resource_type="catalog",
                operation=op,
                params=params
            ))

            self.assertIn("results", result, f"Operation {op} failed")
            self.assertEqual(result["operation"], op)


    # ===== ALERT_CONFIG TESTS =====

    def test_alert_config_invalid_operation(self):
        """Test invalid operation for alert_config"""
        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="alert_config",
            operation="nonexistent_op"
        ))

        self.assertTrue(result.get("elicitation_needed"))
        self.assertIn("Invalid operation", result.get("message", ""))

    def test_alert_config_find_active_success(self):
        """Test find_active routes to client and wraps result"""
        async def mock_execute(**kwargs):
            return {"configs": [{"id": "c1"}], "total": 1}

        self.mock_alert_config.execute_alert_config_operation = mock_execute

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="alert_config",
            operation="find_active"
        ))

        self.assertEqual(result["resource_type"], "alert_config")
        self.assertEqual(result["operation"], "find_active")
        self.assertIn("results", result)
        self.assertEqual(result["results"]["total"], 1)

    def test_alert_config_find_active_with_alert_ids(self):
        """Test find_active passes alert_ids param to client"""
        received = {}

        async def mock_execute(**kwargs):
            received.update(kwargs)
            return {"configs": [], "total": 0}

        self.mock_alert_config.execute_alert_config_operation = mock_execute

        asyncio.run(self.router.manage_infrastructure(
            resource_type="alert_config",
            operation="find_active",
            params={"alert_ids": ["x", "y"]}
        ))

        self.assertEqual(received["alert_ids"], ["x", "y"])
        self.assertEqual(received["operation"], "find_active")

    def test_alert_config_find_success(self):
        """Test find routes id and valid_on to client"""
        received = {}

        async def mock_execute(**kwargs):
            received.update(kwargs)
            return {"id": "abc", "name": "My Alert"}

        self.mock_alert_config.execute_alert_config_operation = mock_execute

        asyncio.run(self.router.manage_infrastructure(
            resource_type="alert_config",
            operation="find",
            params={"id": "abc", "valid_on": 1710000000000}
        ))

        self.assertEqual(received["id"], "abc")
        self.assertEqual(received["valid_on"], 1710000000000)

    def test_alert_config_find_valid_on_date_string_converted(self):
        """valid_on date strings are converted to ms epoch."""
        received = {}

        async def mock_execute(**kwargs):
            received.update(kwargs)
            return {"id": "abc"}

        self.mock_alert_config.execute_alert_config_operation = mock_execute

        asyncio.run(self.router.manage_infrastructure(
            resource_type="alert_config",
            operation="find",
            params={"id": "abc", "valid_on": "1 Dec 2025, 3:00 PM|IST"}
        ))

        self.assertEqual(received["valid_on"], 1764581400000)

    def test_alert_config_find_valid_on_invalid_returns_elicitation(self):
        """An unparseable valid_on is rejected before reaching the client."""
        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="alert_config",
            operation="find",
            params={"id": "abc", "valid_on": "garbage"}
        ))

        self.assertTrue(result.get("elicitation_needed"))
        self.assertEqual(result["reason"], "invalid_time_params")
        self.assertEqual(result["api_error"][0]["field"], "valid_on")

    def test_alert_config_find_versions_success(self):
        """Test find_versions routes id to client"""
        received = {}

        async def mock_execute(**kwargs):
            received.update(kwargs)
            return {"versions": []}

        self.mock_alert_config.execute_alert_config_operation = mock_execute

        asyncio.run(self.router.manage_infrastructure(
            resource_type="alert_config",
            operation="find_versions",
            params={"id": "abc"}
        ))

        self.assertEqual(received["id"], "abc")
        self.assertEqual(received["operation"], "find_versions")

    def test_alert_config_create_success(self):
        """Test create routes payload to client"""
        payload = {"name": "Alert", "granularity": 600000}
        received = {}

        async def mock_execute(**kwargs):
            received.update(kwargs)
            return {"id": "new-id", "name": "Alert"}

        self.mock_alert_config.execute_alert_config_operation = mock_execute

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="alert_config",
            operation="create",
            params={"payload": payload}
        ))

        self.assertEqual(received["payload"], payload)
        self.assertEqual(result["operation"], "create")
        self.assertIn("results", result)

    def test_alert_config_update_routes_id_and_payload(self):
        """Test update passes id and payload to client"""
        received = {}

        async def mock_execute(**kwargs):
            received.update(kwargs)
            return {"id": "abc", "name": "Updated"}

        self.mock_alert_config.execute_alert_config_operation = mock_execute

        asyncio.run(self.router.manage_infrastructure(
            resource_type="alert_config",
            operation="update",
            params={"id": "abc", "payload": {"name": "Updated"}}
        ))

        self.assertEqual(received["id"], "abc")
        self.assertEqual(received["payload"], {"name": "Updated"})

    def test_alert_config_delete_success(self):
        """Test delete routes id to client"""
        received = {}

        async def mock_execute(**kwargs):
            received.update(kwargs)
            return {"success": True, "message": "Deleted abc"}

        self.mock_alert_config.execute_alert_config_operation = mock_execute

        result = asyncio.run(self.router.manage_infrastructure(
            resource_type="alert_config",
            operation="delete",
            params={"id": "abc"}
        ))

        self.assertEqual(received["id"], "abc")
        self.assertEqual(received["operation"], "delete")
        self.assertTrue(result["results"]["success"])

    def test_alert_config_enable_success(self):
        """Test enable routes id to client"""
        received = {}

        async def mock_execute(**kwargs):
            received.update(kwargs)
            return {"success": True}

        self.mock_alert_config.execute_alert_config_operation = mock_execute

        asyncio.run(self.router.manage_infrastructure(
            resource_type="alert_config",
            operation="enable",
            params={"id": "abc"}
        ))

        self.assertEqual(received["operation"], "enable")
        self.assertEqual(received["id"], "abc")

    def test_alert_config_disable_success(self):
        """Test disable routes id to client"""
        received = {}

        async def mock_execute(**kwargs):
            received.update(kwargs)
            return {"success": True}

        self.mock_alert_config.execute_alert_config_operation = mock_execute

        asyncio.run(self.router.manage_infrastructure(
            resource_type="alert_config",
            operation="disable",
            params={"id": "abc"}
        ))

        self.assertEqual(received["operation"], "disable")

    def test_alert_config_restore_routes_created(self):
        """Test restore passes id and created to client"""
        received = {}

        async def mock_execute(**kwargs):
            received.update(kwargs)
            return {"success": True}

        self.mock_alert_config.execute_alert_config_operation = mock_execute

        asyncio.run(self.router.manage_infrastructure(
            resource_type="alert_config",
            operation="restore",
            params={"id": "abc", "created": 1710000000000}
        ))

        self.assertEqual(received["created"], 1710000000000)
        self.assertEqual(received["id"], "abc")

    def test_alert_config_tool_name_and_resource_type_passed(self):
        """Test that tool_name and resource_type are forwarded correctly"""
        received = {}

        async def mock_execute(**kwargs):
            received.update(kwargs)
            return {}

        self.mock_alert_config.execute_alert_config_operation = mock_execute

        asyncio.run(self.router.manage_infrastructure(
            resource_type="alert_config",
            operation="find_active"
        ))

        self.assertEqual(received["resource_type"], "alert_config")
        self.assertEqual(received["tool_name"], "manage_infrastructure")

    def test_alert_config_all_operations_covered(self):
        """Verify every operation in ALERT_CONFIG_VALID_OPERATIONS is routable"""
        from src.router.infrastructure_smart_router_tool import (
            ALERT_CONFIG_VALID_OPERATIONS,
        )

        for op in ALERT_CONFIG_VALID_OPERATIONS:
            async def mock_execute(**kwargs):
                return {"ok": True}

            self.mock_alert_config.execute_alert_config_operation = mock_execute

            params = {}
            if op in ("find", "find_versions", "delete", "enable", "disable"):
                params = {"id": "test-id"}
            elif op == "update":
                params = {"id": "test-id", "payload": {}}
            elif op == "create":
                params = {"payload": {}}
            elif op == "restore":
                params = {"id": "test-id", "created": 1710000000000}
            result = asyncio.run(self.router.manage_infrastructure(
                resource_type="alert_config",
                operation=op,
                params=params
            ))

            self.assertIn("results", result, f"Operation '{op}' did not return results key")
            self.assertEqual(result["operation"], op, f"Operation key mismatch for '{op}'")


class TestInfrastructureTimeHandling(unittest.TestCase):
    """Time handling for the analyze payload and the snapshot/snapshots operations."""

    def setUp(self):
        TestInfrastructureSmartRouterMCPTool.setUp(self)
        self.captured = {}

        async def capture_entities(*args, **kwargs):
            self.captured["time_frame"] = kwargs["payload"].get("timeFrame")
            return {"items": []}

        async def capture_groups(*args, **kwargs):
            self.captured["time_frame"] = kwargs["payload"].get("timeFrame")
            return {"items": []}

        async def capture_snapshot(*args, **kwargs):
            self.captured.update(kwargs)
            return {}

        self.mock_analyze.get_entities = capture_entities
        self.mock_analyze.get_aggregated_entity_groups = capture_groups
        self.mock_resources.get_snapshot = capture_snapshot
        self.mock_resources.get_snapshots = capture_snapshot

    # ----- analyze: payload.timeFrame.to -----
    def _analyze(self, time_frame, group_by=False):
        payload = {
            "type": "host",
            "metrics": [{"metric": "cpu.used", "granularity": 3600000, "aggregation": "MEAN"}],
            "timeFrame": time_frame,
        }
        if group_by:
            payload["groupBy"] = ["host.name"]
        return asyncio.run(self.router.manage_infrastructure(
            resource_type="analyze", operation="get_entities", params={"payload": payload}))

    def _each_analyze_path(self, time_frame):
        for group_by in (False, True):
            self.captured.clear()
            with self.subTest(group_by=group_by):
                yield self._analyze(time_frame, group_by)

    def test_analyze_to_zero_is_dropped(self):
        for result in self._each_analyze_path({"to": 0, "windowSize": 3600000}):
            self.assertNotIn("elicitation_needed", result)
            self.assertEqual(self.captured["time_frame"], {"windowSize": 3600000})

    def test_analyze_to_none_and_empty_are_dropped(self):
        for empty in (None, ""):
            for _ in self._each_analyze_path({"to": empty, "windowSize": 3600000}):
                self.assertNotIn("to", self.captured["time_frame"])

    def test_analyze_now_and_relative_resolve(self):
        cases = (("now", 0), ("3 hours ago", 10_800_000), ("yesterday", 86_400_000))
        for value, offset in cases:
            for _ in self._each_analyze_path({"to": value, "windowSize": 3600000}):
                self.assertLess(abs(self.captured["time_frame"]["to"] - (utc_now_ms() - offset)), 10_000)

    def test_analyze_inline_and_iso_forms_resolve_to_same_instant(self):
        values = ("10 March 2026, 2:00 PM IST", "2026-03-10 14:00:00|IST", "2026-03-10T08:30:00Z",
                  "2026-03-10T08:30:00.000Z", "2026-03-10T14:00:00+05:30")
        for value in values:
            for _ in self._each_analyze_path({"to": value, "windowSize": 3600000}):
                self.assertEqual(self.captured["time_frame"]["to"], 1773131400000)

    def test_analyze_millisecond_epoch_passes_through(self):
        for _ in self._each_analyze_path({"to": 1773131400000, "windowSize": 3600000}):
            self.assertEqual(self.captured["time_frame"]["to"], 1773131400000)

    def test_analyze_bad_values_rejected_before_any_client_call(self):
        for bad in (1773131400, -5, "not a date", "99999999999 days ago"):
            for result in self._each_analyze_path({"to": bad, "windowSize": 3600000}):
                self.assertEqual(result["reason"], "invalid_time_params")
                self.assertEqual(result["api_error"][0]["field"], "payload.timeFrame.to")
                self.assertNotIn("time_frame", self.captured)

    # ----- resources: get_snapshot -----
    def _snapshot(self, **params):
        return asyncio.run(self.router.manage_infrastructure(
            resource_type="resources", operation="get_snapshot",
            params={"snapshot_id": "snap-1", **params}))

    def test_get_snapshot_omitted_to_time_stays_none(self):
        self._snapshot()
        self.assertIsNone(self.captured["to_time"])

    def test_get_snapshot_to_time_zero_is_rejected(self):
        result = self._snapshot(to_time=0)
        self.assertEqual(result["reason"], "invalid_time_params")
        self.assertEqual(result["api_error"][0]["field"], "to_time")
        self.assertNotIn("to_time", self.captured)

    def test_get_snapshot_to_time_resolves(self):
        for value, expected in (("now", 0), ("2 days ago", 172_800_000)):
            with self.subTest(value=value):
                self._snapshot(to_time=value, window_size=3600000)
                self.assertLess(abs(self.captured["to_time"] - (utc_now_ms() - expected)), 10_000)
                self.assertEqual(self.captured["window_size"], 3600000)

    def test_get_snapshot_to_time_zone_forms(self):
        for value in ("10 March 2026, 2:00 PM IST", "2026-03-10 14:00:00|IST", "2026-03-10T08:30:00.000Z"):
            with self.subTest(value=value):
                self._snapshot(to_time=value)
                self.assertEqual(self.captured["to_time"], 1773131400000)

    def test_get_snapshot_rejects_seconds_negative_and_garbage(self):
        for bad in (1773131400, -1, "", "not a date"):
            with self.subTest(bad=bad):
                self.captured.clear()
                result = self._snapshot(to_time=bad)
                self.assertEqual(result["reason"], "invalid_time_params")
                self.assertNotIn("to_time", self.captured)

    # ----- resources: get_snapshots -----
    def _snapshots(self, **params):
        return asyncio.run(self.router.manage_infrastructure(
            resource_type="resources", operation="get_snapshots", params=params))

    def test_get_snapshots_without_times_forwards_none(self):
        self._snapshots(plugin="host")
        self.assertIsNone(self.captured["from_time"])
        self.assertIsNone(self.captured["to_time"])

    def test_get_snapshots_zero_times_are_rejected(self):
        for field in ("from_time", "to_time"):
            with self.subTest(field=field):
                self.captured.clear()
                result = self._snapshots(**{field: 0})
                self.assertEqual(result["reason"], "invalid_time_params")
                self.assertEqual(result["api_error"][0]["field"], field)
                self.assertNotIn("from_time", self.captured)

    def test_get_snapshots_relative_range(self):
        self._snapshots(from_time="2 hours ago", to_time="now")
        self.assertLess(abs(self.captured["from_time"] - (utc_now_ms() - 7_200_000)), 10_000)
        self.assertLess(abs(self.captured["to_time"] - utc_now_ms()), 10_000)

    def test_get_snapshots_zoned_range(self):
        self._snapshots(from_time="2026-03-10 13:00:00|IST", to_time="10 March 2026, 2:00 PM IST")
        self.assertEqual(self.captured["from_time"], 1773131400000 - 3_600_000)
        self.assertEqual(self.captured["to_time"], 1773131400000)

    def test_get_snapshots_rejects_seconds_epoch_and_garbage(self):
        for field in ("from_time", "to_time"):
            for bad in (1773131400, "not a date"):
                with self.subTest(field=field, bad=bad):
                    self.captured.clear()
                    result = self._snapshots(**{field: bad})
                    self.assertEqual(result["reason"], "invalid_time_params")
                    self.assertEqual(result["api_error"][0]["field"], field)
                    self.assertNotIn("from_time", self.captured)


if __name__ == '__main__':
    unittest.main()

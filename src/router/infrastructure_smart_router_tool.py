"""
Smart Router Tool for Infrastructure Monitoring

This module provides a unified MCP tool that routes infrastructure monitoring queries
to the appropriate specialized tools, following the same pattern as website/application/mobile apps.

RECOMMENDED WORKFLOW:
1. get_plugins - Discover available entity types (e.g., 'host')
2. get_plugin_schema - Get BOTH metrics AND tags for a specific plugin in ONE call
   (combines get_metrics + get_tag_catalog to reduce API calls)
3. analyze operations - Query entities using the discovered types, metrics, and tags

IMPORTANT: Always call get_plugins FIRST to get valid plugin IDs. Using invalid plugin names
in get_plugin_schema will result in HTTP 400 errors with no diagnostic information.
"""

import logging
from typing import Any, Dict, List, Optional

from fastmcp import Context
from mcp.types import ToolAnnotations

from src.core.timestamp_utils import (
    check_time_order,
    convert_datetime_param,
    convert_nested_datetime_param,
)
from src.core.utils import BaseInstanaClient, register_as_tool

logger = logging.getLogger(__name__)

# Define valid operations for each resource type
ANALYZE_VALID_OPERATIONS = ["get_entities", "get_entity_groups"]
CATALOG_VALID_OPERATIONS = ["get_plugins", "get_metrics", "get_tag_catalog", "get_plugin_schema"]
RESOURCES_VALID_OPERATIONS = ["get_snapshot", "get_snapshots"]
ALERT_CONFIG_VALID_OPERATIONS = [
    "find_active", "find", "find_versions",
    "create", "update", "delete",
    "enable", "disable", "restore",
]

# Define parameter key constants
PARAM_PAYLOAD = "payload"
PARAM_PLUGIN = "plugin"
PARAM_FILTER = "filter"
PARAM_SNAPSHOT_ID = "snapshot_id"
PARAM_INCLUDE_DATA = "include_data"
PARAM_TO_TIME = "to_time"
PARAM_WINDOW_SIZE = "window_size"
PARAM_QUERY = "query"
PARAM_FROM_TIME = "from_time"
PARAM_SIZE = "size"
PARAM_OFFLINE = "offline"
PARAM_DETAILED = "detailed"

# Error message constants
HINT_GET_PLUGINS_FIRST = "First call get_plugins to discover available entity types, then use one as the plugin parameter"


class InfrastructureSmartRouterMCPTool(BaseInstanaClient):
    """
    Smart router for infrastructure monitoring operations.
    Routes queries to Infrastructure Analyze and Catalog tools.
    """

    def __init__(self, read_token: str, base_url: str):
        """Initialize the Smart Router Infrastructure MCP tool."""
        super().__init__(read_token=read_token, base_url=base_url)

        # Lazy import to avoid circular dependencies
        from src.infrastructure.infrastructure_alert_config import (
            InfrastructureAlertConfigMCPTools,
        )
        from src.infrastructure.infrastructure_analyze import (
            InfrastructureAnalyzeMCPTools,
        )
        from src.infrastructure.infrastructure_catalog import (
            InfrastructureCatalogMCPTools,
        )
        from src.infrastructure.infrastructure_resources import (
            InfrastructureResourcesMCPTools,
        )

        # Initialize the infrastructure clients
        self.infrastructure_analyze_client = InfrastructureAnalyzeMCPTools(read_token, base_url)
        self.infrastructure_catalog_client = InfrastructureCatalogMCPTools(read_token, base_url)
        self.infrastructure_resources_client = InfrastructureResourcesMCPTools(read_token, base_url)
        self.infrastructure_alert_config_client = InfrastructureAlertConfigMCPTools(read_token, base_url)

        logger.info("Smart Router Infrastructure initialized with Analyze, Catalog, Resources, and Alert Config tools")

    @register_as_tool(
        title="Manage Instana Infrastructure Resources",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False),
        description="""Unified Instana infrastructure resource manager for comprehensive infrastructure monitoring.

Also the home for gen AI service(s) and aggregated LLM/GenAI entity metrics: LLM call count,
input/output token usage, cost by model, throughput, and GenAI app/service listings. LLM calls
are oTelLLM entity metrics, not application `calls`. Percentile latency (P95/P99) and
trace/span data → manage_applications.
Use plugin="oTelLLM" for catalog/resources and type="oTelLLM" in analyze payloads.
Agent names vary. A filter on the `label` tag can match the entity but return NO metric
values (empty `metrics`); that is not zero usage. Match by `label` in the results of an
unfiltered query, or filter by a metric tag such as `metric.tag.service_name` (oTelLLM).

Resource Types:
    - "analyze": Query infrastructure entity data with grouping or filtering
    - "catalog": Get available plugins, metrics, and tags for infrastructure monitoring
    - "resources": Get snapshot details and monitoring state
    - "alert_config": Manage Instana Infrastructure Smart Alert configurations (CRUD)

RECOMMENDED WORKFLOW FOR ANALYZE:
    1. FIRST: Call get_plugins to discover available entity types
       - Returns list of plugins with their IDs - these IDs are required for subsequent calls
       - Example: [{"id": "plugin_name1", ...}, {"id": "plugin_name2", ...}]

    2. SECOND: Call get_plugin_schema with a VALID plugin ID from step 1
       - Combines get_metrics + get_tag_catalog into ONE efficient call
       - IMPORTANT: Plugin ID must be from get_plugins - invalid IDs return HTTP 400
       - Returns: {"metrics": ["memory.usage", ...], "tags": ["tag.name", ...]}
       - tagFilterExpression is REQUIRED by the Instana API — omitting it causes HTTP 422. Always provide one; use an empty EXPRESSION to match all entities

    3. THIRD: Use the discovered entity types, metrics, and tags in analyze operations
       - Build queries with proper type, metrics, and tagFilterExpression
       - The router auto-normalizes tagFilterExpression format to prevent HTTP 422 errors

ANALYZE (resource_type="analyze"):
    operations: get_entities, get_entity_groups
    params: {payload}

    IMPORTANT AUTO-ROUTING: The router automatically detects the correct endpoint based on payload:
    - If payload contains "groupBy" → automatically routes to get_entity_groups endpoint
    - If payload does NOT contain "groupBy" → automatically routes to get_entities endpoint
    You can specify either operation, but the router will auto-correct based on payload content.

    Aggregations: MAX, MEAN, MIN, SUM
    Operators: EQUALS, NOT_EQUAL, CONTAINS, NOT_CONTAIN, STARTS_WITH, ENDS_WITH, GREATER_THAN, GREATER_OR_EQUAL_THAN, LESS_THAN, LESS_OR_EQUAL_THAN

    payload (required): Complete request payload as dictionary
        - type (required): Entity type from get_plugins
        - metrics (required): Array of metric objects
            - metric (required): Metric name from get_metrics
            - granularity (required): Time granularity in milliseconds (e.g., 3600000 for 1 hour)
            - aggregation (required): Aggregation type (MAX, MEAN, MIN, SUM)
        - timeFrame (required): Time range for query
            - windowSize (required): Duration in milliseconds (e.g., 3600000 for 1 hour)
            - to (optional): End timestamp — milliseconds OR datetime string — see "Time parameters" section below for format rules. (default: now)
        - tagFilterExpression (REQUIRED): Filter expression for entities — API returns HTTP 422 if omitted. Use {"type": "EXPRESSION", "logicalOperator": "AND", "elements": []} to match all entities
            - type: "TAG_FILTER" for single filter, "EXPRESSION" for multiple
            - entity: "NOT_APPLICABLE" (required for TAG_FILTER)
            - name: Tag name from get_tag_catalog
            - operator: Filter operator (EQUALS, CONTAINS, etc.)
            - value: Filter value
            - logicalOperator: "AND" or "OR" (for EXPRESSION type)
            - elements: Array of TAG_FILTER objects (for EXPRESSION type)
        - pagination: Pagination settings
            - retrievalSize: Number of items to retrieve (default: 200 for entities, 20 for groups)
        - groupBy (optional, for get_entity_groups only): Array of plain tag-name strings from get_tag_catalog,
            e.g. ["host.name"]. This is a list of strings, unlike the Application/Log alert-config groupBy,
            which takes [{"tagName": "<tag>"}] objects.
        - order (optional, for get_entity_groups only): Ordering settings
            - by: Field to order by (e.g., "label")
            - direction: "ASC" or "DESC"

    get_entities - Get individual infrastructure entities with metrics
    get_entity_groups - Get grouped infrastructure entities with aggregated metrics (requires groupBy parameter)

CATALOG (resource_type="catalog"):
    operations: get_plugins, get_plugin_schema, get_metrics, get_tag_catalog
    params: {plugin, filter}

    get_plugins - Get all available entity types (plugins) in your Instana installation
        Returns: List of plugin IDs that can be used as entity types
        This is the FIRST step - discover what entity types are available in your environment

    get_plugin_schema - Get complete schema (metrics + tags) for a plugin in ONE call (RECOMMENDED)
        - plugin (required): Plugin ID from get_plugins (e.g., "host", "jvmRuntimePlatform", "oTelLLM")
        - filter (optional): "builtin" or "custom" to filter metric types
        Returns: Dictionary with both metrics and tags for the plugin
        {
            "plugin": "host",
            "metrics": ["cpu.used", "memory.used", ...],
            "tags": {"host.name": {...}, "host.type": {...}, ...},
            "summary": {"total_metrics": 50, "total_tags": 25}
        }
        This COMBINES get_metrics and get_tag_catalog into a single call

    get_metrics - Get infrastructure metrics catalog for a specific plugin
        - plugin (required): Plugin ID from get_plugins (e.g., "host", "jvmRuntimePlatform", "oTelLLM")
        - filter (optional): "builtin" or "custom" to filter metric types
        Returns: List of metric names available for the plugin
        Use returned metric names exactly in analyze operations

    get_tag_catalog - Get valid tag names for a specific plugin
        - plugin (required): Plugin ID from get_plugins (e.g., "host", "kubernetesPod", "oTelLLM")
        Returns: Available tag names for filtering and grouping
        Use returned tag names exactly in analyze operations

RESOURCES (resource_type="resources"):
    operations: get_snapshot, get_snapshots
    params: {snapshot_id, to_time, window_size, query, from_time, size, plugin, offline, detailed}

    get_snapshot - Get detailed information for a specific snapshot ID
        - snapshot_id (required): The snapshot ID to retrieve details for
        - to_time (optional): End timestamp — milliseconds OR datetime string — see "Time parameters" section below for format rules.
        - window_size (optional): Window size in milliseconds
        Returns: Complete snapshot details including configuration, metrics, and state
        Use this when you have a specific snapshot ID and need its full details

    get_snapshots - Search and discover multiple snapshots matching criteria
        - query (optional): Search query string to filter snapshots
        - from_time (optional): Start timestamp — milliseconds OR datetime string — see "Time parameters" section below for format rules. (default: 1 hour ago)
        - to_time (optional): End timestamp — milliseconds OR datetime string — see "Time parameters" section below for format rules. (default: now)
        - size (optional): Maximum number of results to return (default: 100)
        - plugin (optional): Entity type to filter by (e.g., "host", "jvmRuntimePlatform", "oTelLLM")
        - offline (optional): Include offline snapshots (default: false)
        - detailed (optional): Return full raw data vs summarized (default: false)
        Returns: List of snapshots matching the search criteria
        Use this to discover entities, search infrastructure, or find components

ALERT_CONFIG (resource_type="alert_config"):
    operations: find_active, find, find_versions, create, update, delete, enable, disable, restore
    params: {id, alert_ids, valid_on, created, payload}

    find_active - List all active Infra Smart Alert configurations
        RECOMMENDED: Omit both alert_ids and page/page_size for a plain listing. Client-side
        pagination (default page_size=50) is always applied to the full API response to prevent
        LLM context overflow — the first page of 50 results is returned automatically.

        - alert_ids (optional): Restrict results to this explicit set of config IDs. Use when
              you already know which alerts to inspect. Omit to return all active configurations.
              NOTE: pagination params are still applied on top of the filtered set.
        - page (optional): 1-based page number for paging through the active list (default: 1).
              Only needed when the total exceeds page_size and you want a later page.
        - page_size (optional): Results per page (default: 50, max: 1000). The default of 50
              exists specifically to avoid overwhelming the LLM context with large alert lists.
              Increase only when you need more results in a single response.
        Returns: {configs, count, total, page, page_size, total_pages, has_next, has_previous}

    find - Get a specific configuration by ID
        - id (required): The configuration ID
        - valid_on (optional): Unix timestamp (ms) OR datetime string (e.g., "YYYY-MM-DD HH:mm:ss|UTC") to retrieve the version active at that time
        Returns: Full configuration object

    find_versions - Get all historical versions of a configuration
        - id (required): The configuration ID
        Returns: List of all versions sorted by creation date (descending)

    create - Create a new Infra Smart Alert configuration
        - payload (required): Configuration object
            REQUIRED fields:
              name (string, max 256): Alert name
              description (string): Alert description
              granularity (int): Evaluation window in ms — one of: 60000, 300000, 600000, 900000, 1200000, 1800000
              groupBy (list): Plain tag-name strings to group by, e.g. ["host.name"] (can be empty []).
                  Not objects: the {"tagName": ...} shape is only for Application and Log alert configs.
              tagFilterExpression (dict): Entity filter — e.g. {"type": "EXPRESSION", "logicalOperator": "AND", "elements": []}
              timeThreshold (dict): Time condition — e.g. {"type": "violationsInSequence", "timeWindow": 600000}
            OPTIONAL fields:
              severity (int): 5 (Warning) or 10 (Critical)
              evaluationType (string): "PER_ENTITY" or "CUSTOM"
              rule (dict): Single alert rule — shape:
                  alertType (string): "genericRule"
                  metricName (string): Metric name from get_metrics (e.g. "cpu.used")
                  entityType (string): Plugin ID from get_plugins (e.g. "host")
                  aggregation (string): "MEAN", "MAX", "MIN", or "SUM"
                  crossSeriesAggregation (string): Same values as aggregation
                  NOTE: metricGroupBy is auto-defaulted to [] — you may omit it
              rules (list): Multiple rules (up to 5) — each entry shape:
                  thresholdOperator (string): e.g. ">="
                  rule (dict): Same shape as the top-level rule dict above
                  thresholds (dict): e.g. {"WARNING": {"type": "staticThreshold", "value": 0.8}}
                  NOTE: rule.metricGroupBy is auto-defaulted to [] in every entry
              threshold (dict): Threshold for single-rule configs — e.g. {"type": "staticThreshold", "operator": ">=", "value": 0.8}
              triggering (bool): Whether to also trigger an Incident
              alertChannelIds (list): Alert channel IDs (defaults to [])
              customPayloadFields (list): Extra notification fields (defaults to [])
              gracePeriod (int): Duration (ms) alert stays open after conditions clear

    update - Update an existing configuration
        - id (required): The configuration ID
        - payload (required): Full updated configuration object (same fields as create)

    delete - PERMANENTLY delete a configuration (irreversible)
        - id (required): The configuration ID
        WARNING: This operation cannot be undone. The configuration is removed immediately.
        PREFER "disable" over "delete" when you only want to stop the alert temporarily.
        RECOVERY: if deleted by mistake, use "restore" with a version timestamp from "find_versions".

    enable - Enable a configuration
        - id (required): The configuration ID

    disable - Disable a configuration
        - id (required): The configuration ID

    restore - Restore a deleted configuration
        - id (required): The configuration ID
        - created (required): Unix timestamp (ms) of the version to restore (from find_versions)

Time parameters:
    - Relative window (preferred): pass only timeFrame {"windowSize": <milliseconds>} and omit "to"; the server uses the current time.
    - Relative to now (for any absolute-time parameter): "now", "yesterday", "<N> seconds|minutes|hours|days|weeks ago" or "in <N> seconds|minutes|hours|days|weeks" (for example "2 days ago", "in 2 hours"). The server resolves these from its own UTC clock, so use them instead of computing a timestamp yourself.
    - Absolute time (only when the user gave one): <unix_timestamp_milliseconds>, "YYYY-MM-DDTHH:mm:ssZ" or "YYYY-MM-DD HH:mm:ss|UTC". A datetime string without a zone is read as UTC. If the user named a timezone (e.g. IST), keep their local time and append that zone after "|" (e.g. "YYYY-MM-DD HH:mm:ss|IST") instead of converting to UTC yourself.
    - Never guess or invent the current date or time.
    - If the user provides a date without a year (e.g. "26 Oct 9 am IST"), pass it as-is without adding a year (e.g. "26 October, 9:00 AM|IST"). The server will automatically substitute the current year.

Args:
    resource_type: "analyze", "catalog", "resources", or "alert_config"
    operation: Specific operation for the resource type
    params: Operation-specific parameters (optional)

Returns:
    Dictionary with results from the appropriate tool

Examples:
    resource_type="catalog", operation="get_plugins"
    resource_type="catalog", operation="get_metrics", params={"plugin": "host"}
    resource_type="catalog", operation="get_plugin_schema", params={"plugin": "host"}
    resource_type="catalog", operation="get_metrics", params={"plugin": "jvmRuntimePlatform", "filter": "builtin"}
    resource_type="catalog", operation="get_tag_catalog", params={"plugin": "host"}
    resource_type="analyze", operation="get_entities", params={"payload": {"type": "host", "metrics": [{"metric": "cpu.used", "granularity": 3600000, "aggregation": "MEAN"}], "timeFrame": {"windowSize": 3600000}}}
    resource_type="analyze", operation="get_entities", params={"payload": {"type": "jvmRuntimePlatform", "metrics": [{"metric": "memory.used", "granularity": 3600000, "aggregation": "MAX"}, {"metric": "threads.blocked", "granularity": 3600000, "aggregation": "MEAN"}], "timeFrame": {"windowSize": 3600000}, "tagFilterExpression": {"type": "TAG_FILTER", "entity": "NOT_APPLICABLE", "name": "host.name", "operator": "EQUALS", "value": "server1"}, "pagination": {"retrievalSize": 200}}}
    resource_type="analyze", operation="get_entity_groups", params={"payload": {"type": "host", "groupBy": ["host.name"], "metrics": [{"metric": "cpu.used", "granularity": 3600000, "aggregation": "MEAN"}], "timeFrame": {"windowSize": 3600000}, "tagFilterExpression": {"type": "TAG_FILTER", "entity": "NOT_APPLICABLE", "name": "host.name", "operator": "CONTAINS", "value": "prod"}, "pagination": {"retrievalSize": 20}}}
    resource_type="resources", operation="get_snapshot", params={"snapshot_id": "abc123xyz"}
    resource_type="resources", operation="get_snapshots", params={"plugin": "host", "size": 50}
    resource_type="resources", operation="get_snapshots", params={"query": "high cpu", "from_time": <unix_timestamp_milliseconds>, "to_time": <unix_timestamp_milliseconds>, "detailed": true}
    resource_type="alert_config", operation="find_active"
    resource_type="alert_config", operation="find_active", params={"alert_ids": ["H5PW_lINTV6yGN8ad5jG49", "pkPW_lINTV6yGN8ad8jG49"]}
    resource_type="alert_config", operation="find_active", params={"page": 2, "page_size": 25}
    resource_type="alert_config", operation="find", params={"id": "H5PW_lINTV6yGN8ad5jG49"}
    resource_type="alert_config", operation="find_versions", params={"id": "H5PW_lINTV6yGN8ad5jG49"}
    resource_type="alert_config", operation="create", params={"payload": {"name": "High CPU Alert", "description": "CPU exceeded threshold", "granularity": 600000, "groupBy": [], "tagFilterExpression": {"type": "EXPRESSION", "logicalOperator": "AND", "elements": []}, "timeThreshold": {"type": "violationsInSequence", "timeWindow": 600000}, "severity": 10, "rule": {"alertType": "genericRule", "metricName": "cpu.used", "entityType": "host", "aggregation": "MEAN", "crossSeriesAggregation": "MEAN"}, "threshold": {"type": "staticThreshold", "operator": ">=", "value": 0.9}}}
    resource_type="alert_config", operation="update", params={"id": "H5PW_lINTV6yGN8ad5jG49", "payload": {"name": "Updated Alert", "description": "Updated", "granularity": 600000, "groupBy": [], "tagFilterExpression": {"type": "EXPRESSION", "logicalOperator": "AND", "elements": []}, "timeThreshold": {"type": "violationsInSequence", "timeWindow": 600000}}}
    resource_type="alert_config", operation="delete", params={"id": "H5PW_lINTV6yGN8ad5jG49"}
    resource_type="alert_config", operation="enable", params={"id": "H5PW_lINTV6yGN8ad5jG49"}
    resource_type="alert_config", operation="disable", params={"id": "H5PW_lINTV6yGN8ad5jG49"}
    resource_type="alert_config", operation="restore", params={"id": "H5PW_lINTV6yGN8ad5jG49", "created": <unix_timestamp_milliseconds>}

    # GENAI / LLM examples —
    # "For recommendation-agent, shipping-agent, and payment-agent — total tokens and max response duration in last 24h"
    resource_type="analyze", operation="get_entity_groups", params={"payload": {"type": "oTelLLM", "groupBy": ["metric.tag.service_name"], "metrics": [{"metric": "metrics.gauges.llm.usage.total_tokens", "granularity": 3600000, "aggregation": "SUM"}, {"metric": "metrics.gauges.llm.response.duration", "granularity": 3600000, "aggregation": "MAX"}], "timeFrame": {"windowSize": 86400000}, "tagFilterExpression": {"type": "EXPRESSION", "logicalOperator": "OR", "elements": [{"type": "TAG_FILTER", "entity": "NOT_APPLICABLE", "name": "metric.tag.service_name", "operator": "EQUALS", "value": "payment-agent"}, {"type": "TAG_FILTER", "entity": "NOT_APPLICABLE", "name": "metric.tag.service_name", "operator": "EQUALS", "value": "recommendation-agent"}, {"type": "TAG_FILTER", "entity": "NOT_APPLICABLE", "name": "metric.tag.service_name", "operator": "EQUALS", "value": "shipping-agent"}]}, "pagination": {"retrievalSize": 20}}}
    """
    )
    async def manage_infrastructure(
        self,
        resource_type: str,
        operation: str,
        params: Optional[Dict[str, Any]] = None,
        ctx: Optional[Context] = None
    ) -> Dict[str, Any]:
        """Unified Instana infrastructure resource manager for entity monitoring and catalog operations."""

        try:
            logger.debug(f"Infrastructure Router: resource_type={resource_type}, operation={operation}")

            # Initialize params if not provided
            if params is None:
                params = {}

            # Validate resource_type
            valid_types = ["analyze", "catalog", "resources", "alert_config"]
            if resource_type not in valid_types:
                return {
                    "elicitation_needed": True,
                    "reason": "invalid_resource_type",
                    "api_error": [
                        {
                            "field": "resource_type",
                            "issue": f"'{resource_type}' is not a valid resource type",
                            "expected": valid_types
                        }
                    ],
                    "message": f"Invalid resource_type '{resource_type}'. Must be one of: {valid_types}"
                }

            # Route to the appropriate resource handler
            if resource_type == "analyze":
                return await self._handle_analyze(operation, params, ctx)
            elif resource_type == "catalog":
                return await self._handle_catalog(operation, params, ctx)
            elif resource_type == "resources":
                return await self._handle_resources(operation, params, ctx)
            elif resource_type == "alert_config":
                return await self._handle_alert_config(operation, params, ctx)
            else:
                return {
                    "elicitation_needed": True,
                    "reason": "invalid_resource_type",
                    "api_error": [
                        {
                            "field": "resource_type",
                            "issue": f"Unsupported resource_type: {resource_type}",
                            "expected": valid_types
                        }
                    ],
                    "message": f"Unsupported resource_type '{resource_type}'. Must be one of: {valid_types}"
                }

        except Exception as e:
            logger.error(
                f"Error in infrastructure smart router: {e} | "
                f"resource_type={resource_type}, operation={operation}, params={params}",
                exc_info=True
            )
            return {
                "error": f"Smart router error: {e!s}",
                "resource_type": resource_type,
                "operation": operation
            }

    async def _handle_analyze(
        self,
        operation: str,
        params: Dict[str, Any],
        ctx
    ) -> Dict[str, Any]:
        """Handle infrastructure analyze operations."""

        # Validate operation
        if operation not in ANALYZE_VALID_OPERATIONS:
            return {
                "elicitation_needed": True,
                "reason": "invalid_operation",
                "api_error": [
                    {
                        "field": "operation",
                        "issue": f"'{operation}' is not a valid analyze operation",
                        "expected": ANALYZE_VALID_OPERATIONS
                    }
                ],
                "message": f"Invalid operation '{operation}' for resource_type 'analyze'. Valid operations: {ANALYZE_VALID_OPERATIONS}"
            }

        # Extract payload
        payload = params.get(PARAM_PAYLOAD)

        if not payload:
            return {
                "elicitation_needed": True,
                "reason": "missing_required_params",
                "api_error": [
                    {
                        "field": "payload",
                        "issue": "payload is required for analyze operations",
                        "expected": {
                            "type": "entity_type_from_get_plugins",
                            "metrics": [{"metric": "metric_name", "granularity": 3600000, "aggregation": "MEAN"}],
                            "timeFrame": {"windowSize": 3600000}
                        }
                    }
                ],
                "message": "Missing required parameter 'payload'. Call get_plugins first to discover entity types."
            }

        # Convert datetime string in payload.timeFrame.to to a Unix ms timestamp if needed
        if isinstance(payload, dict):
            conversion_result = convert_nested_datetime_param(payload, "timeFrame", "to")
            if "error" in conversion_result:
                return {
                    "elicitation_needed": True,
                    "reason": "invalid_time_params",
                    "api_error": [{"field": "payload.timeFrame.to", "issue": conversion_result["error"]}],
                    "message": conversion_result["error"],
                }
            payload = conversion_result["params"]

        # Auto-detect the correct operation based on payload content
        # If groupBy is present, use get_entity_groups, otherwise use get_entities
        has_group_by = bool(payload.get("groupBy"))
        actual_operation = "get_entity_groups" if has_group_by else "get_entities"

        # Warn if user specified wrong operation
        if operation != actual_operation:
            logger.warning(
                f"Operation mismatch: user specified '{operation}' but payload "
                f"{'contains' if has_group_by else 'does not contain'} groupBy. "
                f"Auto-routing to '{actual_operation}'"
            )

        logger.debug(
            f"Routing to Infrastructure Analyze | "
            f"operation={actual_operation}, payload_type={payload.get('type')}, "
            f"has_groupBy={has_group_by}"
        )

        # Route to the correct operation based on payload content
        _routing = {"resource_type": "analyze", "tool_name": "manage_infrastructure"}
        if actual_operation == "get_entity_groups":
            result = await self.infrastructure_analyze_client.get_aggregated_entity_groups(
                payload=payload,
                ctx=ctx, **_routing,
            )
        else:
            result = await self.infrastructure_analyze_client.get_entities(
                payload=payload,
                ctx=ctx, **_routing,
            )

        # Return structured response
        response: Dict[str, Any] = {
            "resource_type": "analyze",
            "operation": actual_operation,
            "results": result
        }
        warning = self._empty_metrics_warning(payload, result)
        if warning:
            response["warning"] = warning
        return response

    @staticmethod
    def _collect_filter_tag_names(expr: Any) -> List[str]:
        """Return all tag names used in a tagFilterExpression (recursive)."""
        if not isinstance(expr, dict):
            return []
        names: List[str] = []
        if expr.get("name"):
            names.append(str(expr["name"]))
        elements = expr.get("elements")
        if isinstance(elements, list):
            for element in elements:
                names.extend(InfrastructureSmartRouterMCPTool._collect_filter_tag_names(element))
        return names

    @staticmethod
    def _empty_metrics_warning(payload: Any, result: Any) -> Optional[str]:
        """Warn when entities matched but no metric values were returned.

        Instana returns success with empty metric dictionaries or series in this case
        (for example when the filter uses the ``label`` tag), which is indistinguishable
        from "no data".
        """
        if not isinstance(payload, dict) or not payload.get("metrics") or not isinstance(result, dict):
            return None

        # Handle both flat entity lists ('items') and grouped entity lists ('groups'/'items')
        items = result.get("items") or result.get("groups")
        if not isinstance(items, list) or not items:
            return None

        # Helper to determine if an entity item actually contains non-empty metric data points
        def _has_metric_values(item: Any) -> bool:
            if not isinstance(item, dict):
                return False
            metrics = item.get("metrics")
            if not isinstance(metrics, dict) or not metrics:
                return False
            # Check if any metric key contains non-empty data point lists/values
            return any(bool(datapoints) for datapoints in metrics.values() if datapoints is not None)

        if any(_has_metric_values(i) for i in items):
            return None

        tag_names = InfrastructureSmartRouterMCPTool._collect_filter_tag_names(
            payload.get("tagFilterExpression")
        )
        hint = (
            "Retry the same query with an empty tagFilterExpression "
            '({"type": "EXPRESSION", "logicalOperator": "AND", "elements": []}) '
            "and pick the entity by its label in the results"
        )
        if "label" in tag_names:
            hint += ", or filter by a metric tag such as 'metric.tag.service_name' instead of 'label'"

        count = len(items)
        entity_str = "1 entity" if count == 1 else f"{count} entities"
        return (
            f"{entity_str} matched but no metric values were returned. "
            f"This does NOT mean the value is zero or that there is no data. {hint}."
        )

    async def _handle_catalog(
        self,
        operation: str,
        params: Dict[str, Any],
        ctx
    ) -> Dict[str, Any]:
        """Handle infrastructure catalog operations."""

        # Validate operation
        if operation not in CATALOG_VALID_OPERATIONS:
            return {
                "elicitation_needed": True,
                "reason": "invalid_operation",
                "api_error": [
                    {
                        "field": "operation",
                        "issue": f"'{operation}' is not a valid catalog operation",
                        "expected": CATALOG_VALID_OPERATIONS
                    }
                ],
                "message": f"Invalid operation '{operation}' for resource_type 'catalog'. Valid operations: {CATALOG_VALID_OPERATIONS}"
            }

        # Route to specific operation
        _routing = {"resource_type": "catalog", "tool_name": "manage_infrastructure"}
        if operation == "get_plugins":
            logger.debug("Routing to Infrastructure Catalog Plugins")
            result = await self.infrastructure_catalog_client.get_infrastructure_catalog_plugins()

        elif operation == "get_metrics":
            plugin = params.get(PARAM_PLUGIN)
            filter_type = params.get(PARAM_FILTER)

            if not plugin:
                return {
                    "elicitation_needed": True,
                    "reason": "missing_required_params",
                    "api_error": [
                        {
                            "field": "plugin",
                            "issue": "plugin is required for get_metrics",
                            "hint": HINT_GET_PLUGINS_FIRST
                        }
                    ],
                    "message": f"Missing required parameter 'plugin' for get_metrics. {HINT_GET_PLUGINS_FIRST}"
                }

            logger.debug(f"Routing to Infrastructure Catalog Metrics | plugin={plugin}, filter={filter_type}")
            result = await self.infrastructure_catalog_client.get_infrastructure_catalog_metrics(
                plugin=plugin,
                filter=filter_type,
                ctx=ctx, **_routing,
            )

        elif operation == "get_tag_catalog":
            plugin = params.get(PARAM_PLUGIN)

            if not plugin:
                return {
                    "elicitation_needed": True,
                    "reason": "missing_required_params",
                    "api_error": [
                        {
                            "field": "plugin",
                            "issue": "plugin is required for get_tag_catalog",
                            "hint": HINT_GET_PLUGINS_FIRST
                        }
                    ],
                    "message": f"Missing required parameter 'plugin' for get_tag_catalog. {HINT_GET_PLUGINS_FIRST}"
                }

            logger.debug(f"Routing to Infrastructure Tag Catalog | plugin={plugin}")
            result = await self.infrastructure_catalog_client.get_tag_catalog(
                plugin=plugin,
                ctx=ctx, **_routing,
            )

        elif operation == "get_plugin_schema":
            plugin = params.get(PARAM_PLUGIN)
            filter_type = params.get(PARAM_FILTER)

            if not plugin:
                return {
                    "elicitation_needed": True,
                    "reason": "missing_required_params",
                    "api_error": [
                        {
                            "field": "plugin",
                            "issue": "plugin is required for get_plugin_schema",
                            "hint": HINT_GET_PLUGINS_FIRST
                        }
                    ],
                    "message": f"Missing required parameter 'plugin' for get_plugin_schema. {HINT_GET_PLUGINS_FIRST}"
                }

            logger.debug(f"Routing to Infrastructure Plugin Schema | plugin={plugin}, filter={filter_type}")
            result = await self.infrastructure_catalog_client.get_plugin_schema(
                plugin=plugin,
                filter=filter_type,
                ctx=ctx, **_routing,
            )

        # Return structured response
        return {
            "resource_type": "catalog",
            "operation": operation,
            "results": result
        }

    async def _handle_resources(
        self,
        operation: str,
        params: Dict[str, Any],
        ctx
    ) -> Dict[str, Any]:
        """Handle infrastructure resources operations."""

        # Validate operation
        if operation not in RESOURCES_VALID_OPERATIONS:
            return {
                "elicitation_needed": True,
                "reason": "invalid_operation",
                "api_error": [
                    {
                        "field": "operation",
                        "issue": f"'{operation}' is not a valid resources operation",
                        "expected": RESOURCES_VALID_OPERATIONS
                    }
                ],
                "message": f"Invalid operation '{operation}' for resource_type 'resources'. Valid operations: {RESOURCES_VALID_OPERATIONS}"
            }

        # Route to specific operation
        _routing = {"resource_type": "resources", "tool_name": "manage_infrastructure"}
        if operation == "get_snapshot":
            snapshot_id = params.get(PARAM_SNAPSHOT_ID)
            to_time = params.get(PARAM_TO_TIME)
            window_size = params.get(PARAM_WINDOW_SIZE)

            if not snapshot_id:
                return {
                    "elicitation_needed": True,
                    "reason": "missing_required_params",
                    "api_error": [
                        {
                            "field": "snapshot_id",
                            "issue": "snapshot_id is required for get_snapshot",
                            "hint": "Provide the snapshot ID to retrieve its details. Use get_snapshots to discover available snapshot IDs."
                        }
                    ],
                    "message": "Missing required parameter 'snapshot_id' for get_snapshot. Use get_snapshots to discover available IDs."
                }

            # Convert datetime string to timestamp if needed
            to_time_result = convert_datetime_param(to_time, "to_time")
            if "error" in to_time_result:
                return {"elicitation_needed": True, "reason": "invalid_time_params",
                        "api_error": [{"field": "to_time", "issue": to_time_result["error"]}],
                        "message": to_time_result["error"]}
            to_time = to_time_result["value"]

            logger.debug(f"Routing to Infrastructure Get Snapshot | snapshot_id={snapshot_id}")
            result = await self.infrastructure_resources_client.get_snapshot(
                snapshot_id=snapshot_id,
                to_time=to_time,
                window_size=window_size,
                ctx=ctx, **_routing,
            )

        elif operation == "get_snapshots":
            query = params.get(PARAM_QUERY)
            from_time = params.get(PARAM_FROM_TIME)
            to_time = params.get(PARAM_TO_TIME)
            size = params.get(PARAM_SIZE, 100)
            plugin = params.get(PARAM_PLUGIN)
            offline = params.get(PARAM_OFFLINE, False)
            detailed = params.get(PARAM_DETAILED, False)

            # Convert datetime strings to timestamps if needed
            from_time_result = convert_datetime_param(from_time, "from_time")
            if "error" in from_time_result:
                return {"elicitation_needed": True, "reason": "invalid_time_params",
                        "api_error": [{"field": "from_time", "issue": from_time_result["error"]}],
                        "message": from_time_result["error"]}
            from_time = from_time_result["value"]

            to_time_result = convert_datetime_param(to_time, "to_time")
            if "error" in to_time_result:
                return {"elicitation_needed": True, "reason": "invalid_time_params",
                        "api_error": [{"field": "to_time", "issue": to_time_result["error"]}],
                        "message": to_time_result["error"]}
            to_time = to_time_result["value"]

            order_error = check_time_order(from_time, to_time, "from_time", "to_time")
            if order_error:
                return {"elicitation_needed": True, "reason": "invalid_time_params",
                        "api_error": [{"field": "from_time", "issue": order_error}],
                        "message": order_error}

            logger.debug(f"Routing to Infrastructure Get Snapshots | query={query}, plugin={plugin}, size={size}")
            result = await self.infrastructure_resources_client.get_snapshots(
                query=query,
                from_time=from_time,
                to_time=to_time,
                size=size,
                plugin=plugin,
                offline=offline,
                detailed=detailed,
                ctx=ctx, **_routing,
            )

        # Return structured response
        return {
            "resource_type": "resources",
            "operation": operation,
            "results": result
        }

    async def _handle_alert_config(
        self,
        operation: str,
        params: Dict[str, Any],
        ctx
    ) -> Dict[str, Any]:
        """Handle Infrastructure Smart Alert Config operations."""

        if operation not in ALERT_CONFIG_VALID_OPERATIONS:
            return {
                "elicitation_needed": True,
                "reason": "invalid_operation",
                "api_error": [
                    {
                        "field": "operation",
                        "issue": f"'{operation}' is not a valid alert_config operation",
                        "expected": ALERT_CONFIG_VALID_OPERATIONS
                    }
                ],
                "message": f"Invalid operation '{operation}' for resource_type 'alert_config'. Valid operations: {ALERT_CONFIG_VALID_OPERATIONS}"
            }

        valid_on = params.get("valid_on")
        if operation == "find":
            valid_on_conversion = convert_datetime_param(valid_on, "valid_on")
            if "error" in valid_on_conversion:
                return {
                    "elicitation_needed": True,
                    "reason": "invalid_time_params",
                    "api_error": [{"field": "valid_on", "issue": valid_on_conversion["error"]}],
                    "message": valid_on_conversion["error"],
                }
            valid_on = valid_on_conversion["value"]

        result = await self.infrastructure_alert_config_client.execute_alert_config_operation(
            operation=operation,
            id=params.get("id"),
            alert_ids=params.get("alert_ids"),
            valid_on=valid_on,
            created=params.get("created"),
            payload=params.get("payload"),
            page=params.get("page"),
            page_size=params.get("page_size"),
            ctx=ctx,
            resource_type="alert_config",
            tool_name="manage_infrastructure",
        )

        return {
            "resource_type": "alert_config",
            "operation": operation,
            "results": result,
        }


"""
Agent Monitoring Events MCP Tools Module

This module provides agent monitoring events-specific MCP tools for Instana monitoring.
"""

import ast
import functools
import json
import logging
import re
from contextlib import suppress
from typing import Any, Dict, List, Optional, Union

import anyio

try:
    from instana_client.api.events_api import (
        EventsApi,
    )
except ImportError:
    import logging
    logger = logging.getLogger(__name__)
    logger.error("Failed to import Events API", exc_info=True)
    raise

from mcp.types import ToolAnnotations

from src.core.timestamp_utils import epoch_ms_to_utc, utc_now_ms
from src.core.utils import (
    BaseInstanaClient,
    call_sdk_fn,
    is_success_status,
    register_as_tool,
    sdk_call_with_keepalive,
    stream_filter_events,
    with_header_auth,
)

logger = logging.getLogger(__name__)

# Time conversion constants (in milliseconds)
MS_PER_MINUTE = 60 * 1000
MS_PER_HOUR = 60 * MS_PER_MINUTE
MS_PER_DAY = 24 * MS_PER_HOUR
MS_PER_WEEK = 7 * MS_PER_DAY
MS_PER_MONTH = 30 * MS_PER_DAY

# Default values
DEFAULT_TIME_WINDOW_MINUTES = 10
DEFAULT_MAX_EVENTS = 50
DEFAULT_SIZE = 100

# Event severity levels
SEVERITY_CHANGE = -1  # Informational change events
SEVERITY_WARNING = 5  # Warning events
SEVERITY_CRITICAL = 10  # Critical events

# API parameter names
API_PARAM_FROM = "var_from"
API_PARAM_TO = "to"
API_PARAM_WINDOW_SIZE = "window_size"
API_PARAM_FILTER_EVENT_UPDATES = "filter_event_updates"
API_PARAM_EXCLUDE_TRIGGERED_BEFORE = "exclude_triggered_before"
API_PARAM_EVENT_TYPE_FILTERS = "event_type_filters"

# Valid event types (API values)
VALID_EVENT_TYPES = {"INCIDENT", "ISSUE", "CHANGE"}

# Valid entity types
VALID_ENTITY_TYPES = {"application", "service", "endpoint", "infrastructure"}

class AgentMonitoringEventsMCPTools(BaseInstanaClient):

    def __init__(self, read_token: str, base_url: str):
        super().__init__(read_token=read_token, base_url=base_url)

    def _build_time_params(
        self,
        time_range: Optional[str] = None,
        from_time: Optional[int] = None,
        to_time: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        Build time parameters for API calls.

        Determines whether to use window_size or from_time/to_time based on what's provided.
        Priority: 1) from_time/to_time if provided, 2) window_size from time_range

        Args:
            time_range: Natural language time range like "last 5 minutes"
            from_time: Start timestamp in milliseconds (optional)
            to_time: End timestamp in milliseconds (optional)

        Returns:
            Dictionary with API parameters and display times:
            {
                "api_params": {"window_size": X} or {"var_from": X, "to": Y},
                "from_time": X,  # For display
                "to_time": Y     # For display
            }
        """
        api_params: Dict[str, Any] = {}

        if from_time is not None or to_time is not None:
            # Use explicit timestamps
            from_time, to_time = self._process_time_range(time_range, from_time, to_time)
            api_params[API_PARAM_FROM] = from_time
            api_params[API_PARAM_TO] = to_time
            logger.debug(
                f"[_build_time_params] Using explicit timestamps - "
                f"from_time: {from_time}, to_time: {to_time}"
            )
        elif time_range:
            # Convert time_range to window_size
            window_size_param = self._convert_time_range_to_window_size(time_range)
            api_params[API_PARAM_WINDOW_SIZE] = window_size_param
            logger.debug(
                f"[_build_time_params] Using window_size from time_range '{time_range}' - "
                f"window_size: {window_size_param}ms ({window_size_param/MS_PER_MINUTE:.1f} minutes)"
            )
            # For display purposes, calculate from/to times
            current_time_ms = utc_now_ms()
            to_time = current_time_ms
            from_time = current_time_ms - window_size_param
        else:
            # No time parameters provided, use defaults
            logger.debug(f"[_build_time_params] No time parameters provided, using default {DEFAULT_TIME_WINDOW_MINUTES} minutes")
            from_time, to_time = self._process_time_range(None, None, None)
            api_params[API_PARAM_FROM] = from_time
            api_params[API_PARAM_TO] = to_time

        return {
            "api_params": api_params,
            "from_time": from_time,
            "to_time": to_time
        }

    def _convert_time_range_to_window_size(self, time_range: str) -> Optional[int]:
        """
        Convert natural language time range to window_size in milliseconds.

        Args:
            time_range: Natural language time range like "last 5 minutes", "last 24 hours"

        Returns:
            Window size in milliseconds
        """
        if not time_range:
            return None

        time_range_lower = time_range.lower().strip()
        logger.debug(f"[_convert_time_range_to_window_size] Converting time range: '{time_range}'")

        # Extract minutes
        if "minute" in time_range_lower:
            minute_match = re.search(r'(\d+)\s?minute', time_range_lower)  # NOSONAR - \s? is safe, matches 0-1 whitespace
            if minute_match:
                minutes = int(minute_match.group(1))
                window_size = minutes * MS_PER_MINUTE
                logger.debug(f"[_convert_time_range_to_window_size] Parsed {minutes} minutes = {window_size}ms")
                return window_size

        # Extract hours
        elif "hour" in time_range_lower:
            hour_match = re.search(r'(\d+)\s?hour', time_range_lower)  # NOSONAR - \s? is safe, matches 0-1 whitespace
            if hour_match:
                hours = int(hour_match.group(1))
                window_size = hours * MS_PER_HOUR
                logger.debug(f"[_convert_time_range_to_window_size] Parsed {hours} hours = {window_size}ms")
                return window_size
            elif time_range_lower in ["last few hours", "last hours", "few hours"]:
                window_size = DEFAULT_TIME_WINDOW_MINUTES * MS_PER_MINUTE
                logger.debug(f"[_convert_time_range_to_window_size] Using default {DEFAULT_TIME_WINDOW_MINUTES} minutes = {window_size}ms")
                return window_size

        # Extract days
        elif "day" in time_range_lower:
            day_match = re.search(r'(\d+)\s?day', time_range_lower)  # NOSONAR - \s? is safe, matches 0-1 whitespace
            if day_match:
                days = int(day_match.group(1))
                window_size = days * MS_PER_DAY
                logger.debug(f"[_convert_time_range_to_window_size] Parsed {days} days = {window_size}ms")
                return window_size

        # Extract weeks
        elif "week" in time_range_lower:
            week_match = re.search(r'(\d+)\s?week', time_range_lower)  # NOSONAR - \s? is safe, matches 0-1 whitespace
            if week_match:
                weeks = int(week_match.group(1))
                window_size = weeks * MS_PER_WEEK
                logger.debug(f"[_convert_time_range_to_window_size] Parsed {weeks} weeks = {window_size}ms")
                return window_size

        # Extract months
        elif "month" in time_range_lower:
            month_match = re.search(r'(\d+)\s?month', time_range_lower)  # NOSONAR - \s? is safe, matches 0-1 whitespace
            if month_match:
                months = int(month_match.group(1))
                window_size = months * MS_PER_MONTH
                logger.debug(f"[_convert_time_range_to_window_size] Parsed {months} months = {window_size}ms")
                return window_size

        # Default to 10 minutes
        window_size = DEFAULT_TIME_WINDOW_MINUTES * MS_PER_MINUTE
        logger.debug(f"[_convert_time_range_to_window_size] No match found, using default {DEFAULT_TIME_WINDOW_MINUTES} minutes = {window_size}ms")
        return window_size

    def _process_time_range(self, time_range=None, from_time=None, to_time=None):
        """
        Process time range parameters to get standardized from_time and to_time values.

        DEPRECATED: This method is retained for backward compatibility and should be replaced
        with _convert_time_range_to_window_size for API calls.

        Args:
            time_range: Natural language time range like "last 24 hours"
            from_time: Start timestamp in milliseconds (optional)
            to_time: End timestamp in milliseconds (optional)

        Returns:
            Tuple of (from_time, to_time) in milliseconds
        """
        # Current time in milliseconds
        current_time_ms = utc_now_ms()

        # Process natural language time range if provided
        if time_range:
            window_size = self._convert_time_range_to_window_size(time_range)
            if window_size:
                from_time = current_time_ms - window_size
                to_time = current_time_ms

        # Set default time range if not provided
        if not to_time:
            to_time = current_time_ms
        if not from_time:
            from_time = to_time - (DEFAULT_TIME_WINDOW_MINUTES * MS_PER_MINUTE)  # Default to 10 minutes

        return from_time, to_time

    def _process_result(self, result):

        # Convert the result to a dictionary
        if hasattr(result, 'to_dict'):
            result_dict = result.to_dict()
        elif isinstance(result, list):
            # Convert list items if they have to_dict method
            items = []
            for item in result:
                if hasattr(item, 'to_dict'):
                    items.append(item.to_dict())
                else:
                    items.append(item)
            # Wrap list in a dictionary
            result_dict = {"items": items, "count": len(items)}
        elif isinstance(result, dict):
            # If it's already a dict, use it as is
            result_dict = result
        else:
            # For any other format, convert to string and wrap in dict
            result_dict = {"data": str(result)}

        return result_dict

    def _calculate_duration(self, start_ms: int, end_ms: int, state: str) -> str:
        """Calculate human-readable duration between start and end timestamps."""
        if state == "open":
            return "ongoing"

        duration_ms = end_ms - start_ms
        duration_seconds = duration_ms / 1000

        if duration_seconds < 60:
            return f"{int(duration_seconds)} seconds"
        elif duration_seconds < 3600:
            minutes = int(duration_seconds / 60)
            return f"{minutes} minute{'s' if minutes != 1 else ''}"
        elif duration_seconds < 86400:
            hours = int(duration_seconds / 3600)
            minutes = int((duration_seconds % 3600) / 60)
            if minutes > 0:
                return f"{hours} hour{'s' if hours != 1 else ''} {minutes} minute{'s' if minutes != 1 else ''}"
            return f"{hours} hour{'s' if hours != 1 else ''}"
        else:
            days = int(duration_seconds / 86400)
            hours = int((duration_seconds % 86400) / 3600)
            if hours > 0:
                return f"{days} day{'s' if days != 1 else ''} {hours} hour{'s' if hours != 1 else ''}"
            return f"{days} day{'s' if days != 1 else ''}"

    def _calculate_age(self, start_ms: int) -> str:
        """Calculate human-readable age from start timestamp to now."""
        current_time_ms = utc_now_ms()
        age_ms = current_time_ms - start_ms
        age_seconds = age_ms / 1000

        if age_seconds < 60:
            return "just now"
        elif age_seconds < 3600:
            minutes = int(age_seconds / 60)
            return f"{minutes} minute{'s' if minutes != 1 else ''} ago"
        elif age_seconds < 86400:
            hours = int(age_seconds / 3600)
            return f"{hours} hour{'s' if hours != 1 else ''} ago"
        else:
            days = int(age_seconds / 86400)
            return f"{days} day{'s' if days != 1 else ''} ago"

    def _simplify_probable_cause(self, probable_cause: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Simplify probable cause structure to essential information."""
        if not probable_cause or not probable_cause.get("found"):
            return None

        root_causes = probable_cause.get("currentRootCause", [])
        if not root_causes:
            return None

        # Get the first (most likely) root cause
        primary_cause = root_causes[0] if isinstance(root_causes, list) else root_causes

        # Extract key information
        confidence = primary_cause.get("probFailure", 0)

        topology = primary_cause.get("topology", {})
        shortest_path = topology.get("shortestPath", [])

        # Build a pluginId-suffix → readable type map
        _PLUGIN_TYPE_MAP = {
            "Service": "Service",
            "Endpoint": "Endpoint",
            "Application": "Application",
        }

        def _node_type(node: Dict[str, Any]) -> str:
            plugin_id = node.get("pluginId", "")
            suffix = plugin_id.split(".")[-1] if plugin_id else ""
            return _PLUGIN_TYPE_MAP.get(suffix, suffix)

        if shortest_path:
            # The last node in the shortest path is the root cause entity
            rc_node = shortest_path[-1]
            entity_type = _node_type(rc_node)
        else:
            # Fallback to entityID block
            rc_node = None
            entity_id = primary_cause.get("entityID", {})
            plugin_id = entity_id.get("pluginId", "")
            entity_type = _PLUGIN_TYPE_MAP.get(plugin_id.split(".")[-1], plugin_id.split(".")[-1]) if plugin_id else ""

        # Build topology path as a list of objects so callers can use snapshotId / steadyId
        # for further lookups (e.g. infrastructure snapshot queries).
        topology_nodes = []
        if shortest_path:
            for node in shortest_path:
                entry: Dict[str, Any] = {"type": _node_type(node), "steadyId": node.get("steadyId")}
                if node.get("snapshotId"):
                    entry["snapshotId"] = node.get("snapshotId")
                topology_nodes.append(entry)

        # Human-readable path string (e.g. "Service → Service → Service → Endpoint")
        topology_path = " → ".join(n["type"] or n["steadyId"] or "?" for n in topology_nodes) if topology_nodes else ""

        # Extract explainability stats — deduplicate on connectedServiceId, keep the
        # entry that covers "all" traffic as the primary summary signal.
        summary = "Root cause identified"
        explainability = primary_cause.get("explainability", [])
        # Find the "all" entry first (most representative), fall back to first entry
        primary_explain = next(
            (e for e in explainability if isinstance(e, dict) and e.get("connectedServiceId") == "all"),
            explainability[0] if explainability and isinstance(explainability[0], dict) else None,
        )
        if primary_explain:
            pct_through = primary_explain.get("percentageFailedThroughRC")
            pct_not_through = primary_explain.get("percentageFailedNotThroughRC")
            calls_through = primary_explain.get("numCallsInAggregationThroughRC")
            calls_not_through = primary_explain.get("numCallsInAggregationNotThroughRC")
            if pct_through is not None and pct_not_through is not None:
                summary = (
                    f"{int(pct_through * 100)}% of calls through root cause failed "
                    f"vs {int(pct_not_through * 100)}% not through it"
                )
                if calls_through is not None and calls_not_through is not None:
                    summary += f" ({calls_through} calls through RC, {calls_not_through} not through RC)"
            else:
                summary = primary_explain.get("text", summary)

        rc_entity: Dict[str, Any] = {
            "type": entity_type,
            "steadyId": rc_node.get("steadyId") if shortest_path else (primary_cause.get("entityID") or {}).get("steadyId"),
        }
        if shortest_path and rc_node.get("snapshotId"):
            rc_entity["snapshotId"] = rc_node.get("snapshotId")

        result: Dict[str, Any] = {
            "found": True,
            "confidence": round(confidence, 2),
            "rootCauseEntity": rc_entity,
            "summary": summary,
        }
        if topology_nodes:
            result["topologyPath"] = topology_path
            result["topologyNodes"] = topology_nodes
        return result

    def _optimize_event_data(self, event: Dict[str, Any]) -> Dict[str, Any]:
        """
        Optimize event data by removing low-value fields and simplifying structure.
        Reduces token usage by ~60-65% while preserving actionable information.
        """
        event_type = event.get("type", "")
        start = event.get("start")
        end = event.get("end")
        state = event.get("state", "")
        problem = event.get("problem", "")

        # Check if this is an agent monitoring event (always has "Monitoring issue:" prefix)
        is_agent_monitoring = problem.startswith("Monitoring issue:")

        # Base optimized structure with age
        optimized = {
            "eventId": event.get("eventId"),
            "eventSpecificationId": event.get("eventSpecificationId"),
            "start": start,
            "type": event_type,
            "state": state,
            "problem": problem,
        }

        # Add age for all event types
        if start:
            optimized["age"] = self._calculate_age(start)

        # Add severity and duration only for incidents and issues
        if event_type in ["incident", "issue"]:
            optimized["end"] = end

            # For agent monitoring events, severity is always 5, so we can omit it
            # For other events, include severity
            if not is_agent_monitoring:
                optimized["severity"] = event.get("severity")

            # Add duration
            if start and end:
                optimized["duration"] = self._calculate_duration(start, end, state)

            # Only include detail and fixSuggestion if they have meaningful content
            detail = event.get("detail", "")
            fix_suggestion = event.get("fixSuggestion", "")

            if detail and detail.strip():
                optimized["detail"] = detail
            if fix_suggestion and fix_suggestion.strip():
                optimized["fixSuggestion"] = fix_suggestion

            # Simplified entity info
            entity_label = event.get("entityLabel") or "Unknown"
            entity_type = event.get("entityType")

            # For agent monitoring events, entityType is always "INFRASTRUCTURE" and entityName is always "Process"
            # So we can simplify to just the label
            if is_agent_monitoring:
                optimized["entity"] = entity_label
            else:
                optimized["entity"] = {
                    "type": entity_type,
                    "label": entity_label,
                }

                # Add entity-specific IDs if present (only for non-agent-monitoring events)
                if event.get("serviceId"):
                    optimized["entity"]["serviceId"] = event.get("serviceId")
                if event.get("applicationId"):
                    optimized["entity"]["applicationId"] = event.get("applicationId")
                if event.get("endpointId"):
                    optimized["entity"]["endpointId"] = event.get("endpointId")
                if event.get("mobileAppId"):
                    optimized["entity"]["mobileAppId"] = event.get("mobileAppId")

            # Simplify metrics to just names (skip if empty, which is common for agent monitoring).
            # The API may return metrics as plain strings or as {"metricName": ...} dicts.
            metrics = event.get("metrics", [])
            if metrics:
                metric_names = []
                for m in metrics:
                    if isinstance(m, str):
                        metric_names.append(m)
                    elif isinstance(m, dict) and m.get("metricName"):
                        metric_names.append(m["metricName"])
                if metric_names:
                    optimized["affectedMetrics"] = metric_names

            # Count of recent events instead of full array
            recent_events = event.get("recentEvents", [])
            if recent_events:
                optimized["relatedEventsCount"] = len(recent_events)

            # Simplify probable cause (incidents only)
            if event_type == "incident":
                probable_cause = event.get("probableCause", {})
                simplified_cause = self._simplify_probable_cause(probable_cause)
                if simplified_cause:
                    optimized["probableCause"] = simplified_cause

            # snapshotId removed as per requirements

        elif event_type == "change":
            # For changes, use single timestamp since start == end
            optimized["timestamp"] = start
            # Remove start from optimized for changes
            del optimized["start"]

            # Handle null labels with fallback
            entity_label = event.get("entityLabel")
            if not entity_label or entity_label == "null":
                entity_type = event.get("entityType", "Unknown")
                entity_label = f"Unknown {entity_type}"

            optimized["entity"] = {
                "type": event.get("entityType"),
                "label": entity_label,
            }

            # Only include detail if it's meaningful (not just repeating entity type)
            detail = event.get("detail", "")
            entity_type = event.get("entityType", "")
            if detail and detail != entity_type and detail != "":
                optimized["detail"] = detail

        return optimized

    def _summarize_events_result(self, events, total_count=None, max_events=None):

        if not events:
            return {"events_count": 0, "summary": "No events found"}

        # Use provided total count or length of events list
        total_events_count = total_count or len(events)

        # Limit events if max_events is specified
        if max_events and len(events) > max_events:
            events = events[:max_events]

        # Group events by type
        event_types = {}
        for event in events:
            event_type = event.get("eventType", "Unknown")
            if event_type not in event_types:
                event_types[event_type] = 0
            event_types[event_type] += 1

        # Sort event types by count
        sorted_types = sorted(event_types.items(), key=lambda x: x[1], reverse=True)

        # Create summary
        summary = {
            "events_count": total_events_count,
            "events_analyzed": len(events),
            "event_types": dict(sorted_types),
            "top_event_types": sorted_types[:5] if len(sorted_types) > 5 else sorted_types
        }

        return summary

    @with_header_auth(EventsApi)
    async def get_event(self, event_id: str, ctx=None, api_client=None,
                        resource_type: Optional[str] = None,
                        tool_name: Optional[str] = None) -> Dict[str, Any]:
        """
        Get a specific event by ID.

        This tool retrieves detailed information about a specific event using its unique ID.
        Use this when you need to examine a particular event's details, severity, or related entities.

        Examples:
        Get details of a specific incident:
        - event_id: "1a2b3c4d5e6f"

        Args:
            event_id: The ID of the event to retrieve
            ctx: The MCP context (optional)
            api_client: API client for testing (optional)

        Returns:
            Dictionary containing the event data or error information
        """
        try:
            logger.debug(f"get_event called with event_id={event_id}")

            if not event_id:
                return {
                    "elicitation_needed": True,
                    "reason": "get_event: event_id is required",
                    "api_error": [
                        "event_id: required — provide the event ID string "
                        "(obtain one from get_events or get_events_by_ids)"
                    ],
                    "message": (
                        "event_id is required for 'get_event'. "
                        "Obtain one from the 'get_events' operation first."
                    ),
                }

            # Use the raw response path directly to avoid Pydantic model
            # validation errors in the SDK's ServiceEventResult model, which
            # rejects the flat primitive shapes the API actually returns for
            # fields such as `metrics`, `recentEvents`, and `probableCause.found`.
            try:
                response_data = await sdk_call_with_keepalive(
                    call_sdk_fn(api_client.get_event_without_preload_content, event_id=event_id),
                    ctx=ctx,
                    operation_name="get_event",
                    resource_type=resource_type,
                    tool_name=tool_name,
                )

                if isinstance(response_data, dict):  # timeout error dict from sdk_call_with_keepalive
                    return response_data
                if response_data.status == 404:
                    return {"error": f"Event with ID {event_id} not found", "event_id": event_id}
                elif response_data.status in (401, 403):
                    return {"error": "Authentication failed. Please check your API token and permissions."}
                elif not is_success_status(response_data):
                    error_message = f"Failed to get event: HTTP {response_data.status}"
                    logger.error(error_message)
                    return {"error": error_message, "event_id": event_id}

                response_text = response_data.data.decode('utf-8')

                try:
                    result_dict = json.loads(response_text)
                except json.JSONDecodeError as json_err:
                    error_message = f"Failed to parse JSON response: {json_err}"
                    logger.error(error_message)
                    return {"error": error_message, "event_id": event_id}

                optimized_result = self._optimize_event_data(result_dict)
                logger.debug(f"Successfully retrieved event with ID {event_id}")
                return optimized_result

            except Exception as api_error:
                if hasattr(api_error, 'status'):
                    if api_error.status == 404:
                        return {"error": f"Event with ID {event_id} not found", "event_id": event_id}
                    elif api_error.status in (401, 403):
                        return {"error": "Authentication failed. Please check your API token and permissions."}
                raise

        except Exception as e:
            logger.error(f"Error in get_event: {e}", exc_info=True)
            return {"error": f"Failed to get event: {e!s}", "event_id": event_id}

    @with_header_auth(EventsApi)
    async def get_kubernetes_info_events(self,
                                         from_time: Optional[int] = None,
                                         to_time: Optional[int] = None,
                                         time_range: Optional[str] = None,
                                         max_events: Optional[int] = 50,
                                         ctx=None, api_client=None,
                                         resource_type: Optional[str] = None,
                                         tool_name: Optional[str] = None) -> Dict[str, Any]:
        """
        Get Kubernetes info events based on the provided parameters and return a detailed analysis.

        This tool retrieves Kubernetes events from Instana and provides a detailed analysis focusing on top problems,
        their details, and actionable fix suggestions. You can specify a time range using timestamps or natural language
        like "last 24 hours" or "last 2 days".

        Examples:
        Get Kubernetes events from the last 24 hours:
           - time_range: "last 24 hours"

        Args:
            from_time: Start timestamp in milliseconds since epoch (optional)
            to_time: End timestamp in milliseconds since epoch (optional)
            time_range: Natural language time range like "last 24 hours", "last 2 days", "last week" (optional)
            max_events: Maximum number of events to process (default: 50)
            ctx: The MCP context (optional)
            api_client: API client for testing (optional)

        Returns:
            Dictionary containing detailed Kubernetes events analysis or error information
        """
        try:
            logger.debug(
                f"[get_kubernetes_info_events] Called with time_range: {time_range}, "
                f"from_time: {from_time}, to_time: {to_time}, max_events: {max_events}"
            )

            # Build time parameters
            time_params = self._build_time_params(time_range, from_time, to_time)
            from_time = time_params["from_time"]
            to_time = time_params["to_time"]

            from_date = epoch_ms_to_utc(from_time).strftime('%Y-%m-%d %H:%M:%S UTC')
            to_date = epoch_ms_to_utc(to_time).strftime('%Y-%m-%d %H:%M:%S UTC')

            logger.debug(
                f"[get_kubernetes_info_events] Time range: {from_date} to {to_date}, "
                f"API params: {time_params['api_params']}"
            )

            try:
                result = await sdk_call_with_keepalive(
                    call_sdk_fn(
                        api_client.kubernetes_info_events,
                        **time_params["api_params"],
                        filter_event_updates=None,
                        exclude_triggered_before=None,
                    ),
                    ctx=ctx,
                    operation_name="get_kubernetes_info_events",
                    resource_type=resource_type,
                    tool_name=tool_name,
                )
                logger.debug(
                    f"[get_kubernetes_info_events] API call successful - "
                    f"result type: {type(result)}, "
                    f"length: {len(result) if isinstance(result, list) else 'not a list'}"
                )
            except Exception as api_error:
                logger.error(
                    f"[get_kubernetes_info_events] API call failed - error: {api_error!s}",
                    exc_info=True
                )
                return {
                    "error": f"Failed to get Kubernetes info events: {api_error}",
                    "details": str(api_error)
                }

            if isinstance(result, dict):  # timeout error dict from sdk_call_with_keepalive
                return result

            events = result if isinstance(result, list) else ([result] if result else [])
            total_events_count = len(events)
            events = events[:max_events]

            logger.debug(
                f"[get_kubernetes_info_events] Processing {len(events)} events "
                f"(total available: {total_events_count}, max_events: {max_events})"
            )
            event_dicts = []
            for event in events:
                if hasattr(event, 'to_dict'):
                    event_dicts.append(event.to_dict())
                else:
                    event_dicts.append(event)
            if not event_dicts:
                return {
                    "events": [],
                    "events_count": 0,
                    "time_range": f"{from_date} to {to_date}",
                    "analysis": f"No Kubernetes events found between {from_date} and {to_date}."
                }
            problem_groups = {}
            for event in event_dicts:
                problem = event.get("problem", "Unknown")
                if problem not in problem_groups:
                    problem_groups[problem] = {
                        "count": 0,
                        "affected_namespaces": set(),
                        "affected_entities": set(),
                        "details": set(),
                        "fix_suggestions": set(),
                        "sample_events": []
                    }
                problem_groups[problem]["count"] += 1
                entity_label = event.get("entityLabel", "")
                if "/" in entity_label:
                    namespace, entity = entity_label.split("/", 1)
                    problem_groups[problem]["affected_namespaces"].add(namespace)
                    problem_groups[problem]["affected_entities"].add(entity)
                detail = event.get("detail", "")
                if detail:
                    problem_groups[problem]["details"].add(detail)
                fix_suggestion = event.get("fixSuggestion", "")
                if fix_suggestion:
                    problem_groups[problem]["fix_suggestions"].add(fix_suggestion)
                if len(problem_groups[problem]["sample_events"]) < 3:
                    simple_event = {
                        "eventId": event.get("eventId", ""),
                        "start": event.get("start", 0),
                        "entityLabel": event.get("entityLabel", ""),
                        "detail": detail
                    }
                    problem_groups[problem]["sample_events"].append(simple_event)
            sorted_problems = sorted(problem_groups.items(), key=lambda x: x[1]["count"], reverse=True)
            problem_analyses = []
            for problem_name, problem_data in sorted_problems:
                problem_analysis = {
                    "problem": problem_name,
                    "count": problem_data["count"],
                    "affected_namespaces": list(problem_data["affected_namespaces"]),
                    "details": list(problem_data["details"]),
                    "fix_suggestions": list(problem_data["fix_suggestions"]),
                    "sample_events": problem_data["sample_events"]
                }
                problem_analyses.append(problem_analysis)
            analysis_result = {
                "summary": f"Analysis based on {len(events)} of {total_events_count} Kubernetes events between {from_date} and {to_date}.",
                "time_range": f"{from_date} to {to_date}",
                "events_count": total_events_count,
                "events_analyzed": len(events),
                "problem_analyses": problem_analyses[:10]
            }
            markdown_summary = "# Kubernetes Events Analysis\n\n"
            markdown_summary += f"Analysis based on {len(events)} of {total_events_count} Kubernetes events between {from_date} and {to_date}.\n\n"
            markdown_summary += "## Top Problems\n\n"
            for problem_analysis in problem_analyses[:5]:
                problem_name = problem_analysis["problem"]
                count = problem_analysis["count"]
                markdown_summary += f"### {problem_name} ({count} events)\n\n"
                if problem_analysis.get("affected_namespaces"):
                    namespaces = ", ".join(problem_analysis["affected_namespaces"][:5])
                    if len(problem_analysis["affected_namespaces"]) > 5:
                        namespaces += f" and {len(problem_analysis['affected_namespaces']) - 5} more"
                    markdown_summary += f"**Affected Namespaces:** {namespaces}\n\n"
                if problem_analysis.get("fix_suggestions"):
                    markdown_summary += "**Fix Suggestions:**\n\n"
                    for suggestion in list(problem_analysis["fix_suggestions"])[:3]:
                        markdown_summary += f"- {suggestion}\n"
                markdown_summary += "\n"
            analysis_result["markdown_summary"] = markdown_summary
            analysis_result["events"] = event_dicts
            return analysis_result
        except Exception as e:
            logger.error(f"Error in get_kubernetes_info_events: {e}", exc_info=True)
            return {
                "error": f"Failed to get Kubernetes info events: {e!s}",
                "details": str(e)
            }

    @with_header_auth(EventsApi)
    async def get_agent_monitoring_events(self,
                                          query: Optional[str] = None,
                                          from_time: Optional[int] = None,
                                          to_time: Optional[int] = None,
                                          size: Optional[int] = 100,
                                          max_events: Optional[int] = 50,
                                          time_range: Optional[str] = None,
                                          ctx=None, api_client=None,
                                          resource_type: Optional[str] = None,
                                          tool_name: Optional[str] = None) -> Dict[str, Any]:
        """
        Get agent monitoring events from Instana and return a detailed analysis.

        This tool retrieves agent monitoring events from Instana and provides a detailed analysis focusing on
        monitoring issues, their frequency, and affected entities. You can specify a time range using timestamps
        or natural language like "last 24 hours" or "last 2 days".

        Examples:
        Get agent monitoring events from the last 24 hours:
           - time_range: "last 24 hours"

        Args:
            query: Query string to filter events (optional)
            from_time: Start timestamp in milliseconds since epoch (optional, defaults to 1 hour ago)
            to_time: End timestamp in milliseconds since epoch (optional, defaults to now)
            size: Maximum number of events to return from API (optional, default 100)
            max_events: Maximum number of events to process for analysis (optional, default 50)
            time_range: Natural language time range like "last 24 hours", "last 2 days", "last week" (optional)
            ctx: The MCP context (optional)
            api_client: API client for testing (optional)

        Returns:
            Dictionary containing summarized agent monitoring events data or error information
        """
        try:
            logger.debug(f"get_agent_monitoring_events called with query={query}, time_range={time_range}, from_time={from_time}, to_time={to_time}, size={size}")

            # Build time parameters
            time_params = self._build_time_params(time_range, from_time, to_time)
            from_time = time_params["from_time"]
            to_time = time_params["to_time"]

            from_date = epoch_ms_to_utc(from_time).strftime('%Y-%m-%d %H:%M:%S UTC')
            to_date = epoch_ms_to_utc(to_time).strftime('%Y-%m-%d %H:%M:%S UTC')

            try:
                result = await sdk_call_with_keepalive(
                    call_sdk_fn(
                        api_client.agent_monitoring_events,
                        **time_params["api_params"],
                        filter_event_updates=None,
                        exclude_triggered_before=None,
                    ),
                    ctx=ctx,
                    operation_name="get_agent_monitoring_events",
                    resource_type=resource_type,
                    tool_name=tool_name,
                )
                logger.debug(f"Raw API result type: {type(result)}")
                logger.debug(f"Raw API result length: {len(result) if isinstance(result, list) else 'not a list'}")
            except Exception as api_error:
                logger.error(f"API call failed: {api_error}", exc_info=True)
                return {
                    "error": f"Failed to get agent monitoring events: {api_error}",
                    "details": str(api_error)
                }
            if isinstance(result, dict):  # timeout error dict from sdk_call_with_keepalive
                return result

            events = result if isinstance(result, list) else ([result] if result else [])
            total_events_count = len(events)
            events = events[:max_events]
            event_dicts = []
            for event in events:
                if hasattr(event, 'to_dict'):
                    event_dicts.append(event.to_dict())
                else:
                    event_dicts.append(event)
            if not event_dicts:
                return {
                    "events": [],
                    "events_count": 0,
                    "time_range": f"{from_date} to {to_date}",
                    "analysis": f"No agent monitoring events found between {from_date} and {to_date}."
                }
            problem_groups = {}
            for event in event_dicts:
                full_problem = event.get("problem", "Unknown")
                problem = full_problem.replace("Monitoring issue: ", "") if "Monitoring issue: " in full_problem else full_problem
                if problem not in problem_groups:
                    problem_groups[problem] = {
                        "count": 0,
                        "affected_entities": set(),
                        "entity_types": set(),
                        "sample_events": []
                    }
                problem_groups[problem]["count"] += 1
                entity_name = event.get("entityName", "Unknown")
                entity_label = event.get("entityLabel", "Unknown")
                entity_type = event.get("entityType", "Unknown")
                entity_info = f"{entity_name} ({entity_label})"
                problem_groups[problem]["affected_entities"].add(entity_info)
                problem_groups[problem]["entity_types"].add(entity_type)
                if len(problem_groups[problem]["sample_events"]) < 3:
                    simple_event = {
                        "eventId": event.get("eventId", ""),
                        "start": event.get("start", 0),
                        "entityName": entity_name,
                        "entityLabel": entity_label,
                        "severity": event.get("severity", 0)
                    }
                    problem_groups[problem]["sample_events"].append(simple_event)
            sorted_problems = sorted(problem_groups.items(), key=lambda x: x[1]["count"], reverse=True)
            problem_analyses = []
            for problem_name, problem_data in sorted_problems:
                problem_analysis = {
                    "problem": problem_name,
                    "count": problem_data["count"],
                    "affected_entities": list(problem_data["affected_entities"]),
                    "entity_types": list(problem_data["entity_types"]),
                    "sample_events": problem_data["sample_events"]
                }
                problem_analyses.append(problem_analysis)
            analysis_result = {
                "summary": f"Analysis based on {len(events)} of {total_events_count} agent monitoring events between {from_date} and {to_date}.",
                "time_range": f"{from_date} to {to_date}",
                "events_count": total_events_count,
                "events_analyzed": len(events),
                "problem_analyses": problem_analyses[:10]
            }
            markdown_summary = "# Agent Monitoring Events Analysis\n\n"
            markdown_summary += f"Analysis based on {len(events)} of {total_events_count} agent monitoring events between {from_date} and {to_date}.\n\n"
            markdown_summary += "## Top Monitoring Issues\n\n"
            for problem_analysis in problem_analyses[:5]:
                problem_name = problem_analysis["problem"]
                count = problem_analysis["count"]
                markdown_summary += f"### {problem_name} ({count} events)\n\n"
                if problem_analysis.get("affected_entities"):
                    entities = ", ".join(problem_analysis["affected_entities"][:5])
                    if len(problem_analysis["affected_entities"]) > 5:
                        entities += f" and {len(problem_analysis['affected_entities']) - 5} more"
                    markdown_summary += f"**Affected Entities:** {entities}\n\n"
                markdown_summary += "\n"
            analysis_result["markdown_summary"] = markdown_summary
            analysis_result["events"] = event_dicts
            return analysis_result
        except Exception as e:
            logger.error(f"Error in get_agent_monitoring_events: {e}", exc_info=True)
            return {
                "error": f"Failed to get agent monitoring events: {e!s}",
                "details": str(e)
            }

    @with_header_auth(EventsApi)
    async def get_events(
        self,
        filters: Optional[Dict[str, Any]] = None,
        ctx=None,
        api_client=None,
        resource_type: Optional[str] = None,
        tool_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Get events from Instana with flexible filtering options.

        This method retrieves events from Instana and supports various filtering options including
        time range, event type, entity type, state, problem, severity, and more. You can specify
        a time range using timestamps or natural language like "last 24 hours" or "last 2 days".

        Args:
            filters: Dictionary containing all event filters
            ctx: The MCP context (optional)
            api_client: API client for testing (optional)

        Returns:
            Dictionary containing:
                - events: List of optimized event data
                - events_returned: Number of events returned
                - total_events: Total number of events matching filters
                - time_range: UTC bounds sent to the API, or N/A if the bounds are unknown
                - error: Error message if operation failed

        Examples:
            Get all incidents from the last 24 hours:
                event_type_filters=["INCIDENT"], time_range="last 24 hours"

            Get open critical events for a specific service:
                entity_type="service", state="open", severity=10

            Get events with specific problem text:
                problem="memory", time_range="last 2 days"
        """
        try:
            logger.debug(f"[get_events] Called with filters={filters}")

            filters = filters or {}

            extracted = self._extract_event_filters(filters)

            etf_error = self._validate_event_type_filters(extracted["event_type_filters"])
            if etf_error:
                return etf_error

            time_params = self._build_time_params(
                extracted["time_range"],
                extracted["from_time"],
                extracted["to_time"]
            )

            api_params = time_params["api_params"]
            response_data = await sdk_call_with_keepalive(
                call_sdk_fn(
                    api_client.get_events_without_preload_content,
                    **api_params,
                    filter_event_updates=extracted["filter_event_updates"],
                    exclude_triggered_before=extracted["exclude_triggered_before"],
                    event_type_filters=extracted["event_type_filters"] or None,
                ),
                ctx=ctx,
                operation_name="get_events",
                resource_type=resource_type,
                tool_name=tool_name,
            )

            if isinstance(response_data, dict):  # timeout error dict from sdk_call_with_keepalive
                return response_data
            if not is_success_status(response_data):
                raise ValueError(f"HTTP {response_data.status}")

            # Stream-parse the response one object at a time, applying post-API
            # filters per object and discarding non-matching items immediately.
            # Peak memory is O(chunk_size + max_events x avg_item_size) rather
            # than O(full_response_body).
            #
            # The work is CPU-bound synchronous I/O (urllib3 .read calls +
            # json.JSONDecoder.raw_decode).  Offload to a worker thread so the
            # event loop stays responsive throughout.
            has_filters = self._has_active_filters(extracted)

            def _filter_fn(obj):
                if not isinstance(obj, dict):
                    return False
                return not has_filters or self._event_matches_filters(obj, extracted)

            matched, total_seen = await anyio.to_thread.run_sync(
                functools.partial(
                    stream_filter_events,
                    response_data,
                    _filter_fn,
                    extracted["max_events"],
                ),
                abandon_on_cancel=True,
            )

            optimized = [self._optimize_event_data(event) for event in matched]

            reported_range = time_params.get("human_readable", "N/A")
            if API_PARAM_FROM in api_params and API_PARAM_TO in api_params:
                # A successful event lookup remains usable when its bounds cannot be formatted.
                with suppress(ValueError):
                    start = epoch_ms_to_utc(api_params[API_PARAM_FROM])
                    end = epoch_ms_to_utc(api_params[API_PARAM_TO])
                    reported_range = (
                        f"{start.isoformat(timespec='milliseconds')} to "
                        f"{end.isoformat(timespec='milliseconds')}"
                    )

            return {
                "events": optimized,
                "events_returned": len(optimized),
                "total_events": total_seen,
                "time_range": reported_range,
            }

        except Exception as e:
            logger.error(f"[get_events] Error: {e}", exc_info=True)
            return {"error": f"Failed to get events: {e!s}"}

    def _extract_event_filters(self, filters: Dict[str, Any]) -> Dict[str, Any]:
        ALLOWED_FILTERS = {
            "query": None,
            "from_time": None,
            "to_time": None,
            "filter_event_updates": None,
            "exclude_triggered_before": None,
            "max_events": 50,
            "event_type_filters": None,
            "time_range": None,
            "entity_type": None,
            "entity_name": None,
            "entity_label": None,
            "state": None,
            "problem": None,
            "severity": None,
            "event_specification_id": None,
            "rca": None,
        }

        return {k: filters.get(k, v) for k, v in ALLOWED_FILTERS.items()}

    def _validate_event_type_filters(self, event_type_filters):
        """
        Validate event_type_filters and return an elicitation dict if invalid,
        or None if valid/absent.

        Replaces the previous raise-based approach so errors reach the LLM
        as structured elicitation responses instead of being swallowed by the
        outer exception handler as plain {"error": "Failed to get events: ..."}.
        """
        if not event_type_filters:
            return None

        errors: list = []

        if not isinstance(event_type_filters, list):
            errors.append(
                "event_type_filters: must be a list. "
                'Example: ["INCIDENT", "ISSUE", "CHANGE"]'
            )
        else:
            for i, event_type in enumerate(event_type_filters):
                if not isinstance(event_type, str):
                    errors.append(
                        f"event_type_filters[{i}]: must be a string, "
                        f"got {type(event_type).__name__!r}"
                    )
                elif event_type.upper() not in VALID_EVENT_TYPES:
                    errors.append(
                        f"event_type_filters[{i}]: {event_type!r} is not valid. "
                        f"Must be one of: {sorted(VALID_EVENT_TYPES)}"
                    )

        if not errors:
            return None

        return {
            "elicitation_needed": True,
            "reason": f"event_type_filters has {len(errors)} validation problem(s)",
            "api_error": errors,
            "message": (
                f"event_type_filters has {len(errors)} problem(s). "
                "Correct all issues below and retry:\n"
                + "\n".join(f"  - {e}" for e in errors)
            ),
        }

    def _has_active_filters(self, f):
        """Return True if any post-API filter is active."""
        return any([
            f["entity_type"], f["state"], f["entity_name"], f["entity_label"],
            f["problem"], f["severity"], f["query"], f["event_specification_id"],
            f["rca"] is not None
        ])

    def _event_matches_filters(self, event, f):
        """Check if an event matches all provided filters using early returns."""
        if not isinstance(event, dict):
            return False

        # Define filter checks as tuples of (filter_value, matcher_function)
        filter_checks = [
            (f["entity_type"], lambda: self._matches_entity_type(event, f["entity_type"])),
            (f["state"], lambda: self._matches_state(event, f["state"])),
            (f["problem"], lambda: self._matches_problem(event, f["problem"])),
            (f["entity_name"], lambda: self._matches_entity_name(event, f["entity_name"])),
            (f["entity_label"], lambda: self._matches_entity_label(event, f["entity_label"])),
            (f["event_specification_id"], lambda: self._matches_event_specification_id(event, f["event_specification_id"])),
            (f["query"], lambda: self._matches_query(event, f["query"])),
        ]

        # Check filters that use truthy values
        for filter_value, matcher in filter_checks:
            if filter_value and not matcher():
                return False

        # Check severity (uses None check instead of truthy)
        if f["severity"] is not None and not self._matches_severity(event, f["severity"]):
            return False

        # Check rca (uses None check instead of truthy)
        return f["rca"] is None or self._matches_rca(event, f["rca"])

    def _matches_entity_type(self, event, entity_type):
        """Check if event matches entity type filter."""
        return event.get("entityType", "").lower() == entity_type.lower()

    def _matches_state(self, event, state):
        """Check if event matches state filter."""
        return event.get("state", "").lower() == state.lower()

    def _matches_problem(self, event, problem):
        """Check if event matches problem filter."""
        p = problem.lower()
        return (p in event.get("problem", "").lower() or
                p in event.get("detail", "").lower())

    def _matches_severity(self, event, severity):
        """Check if event matches severity filter."""
        if severity not in (SEVERITY_CHANGE, SEVERITY_WARNING, SEVERITY_CRITICAL):
            raise ValueError("Invalid severity value")
        return event.get("severity") == severity

    def _matches_entity_name(self, event, entity_name):
        """Check if event matches entity name filter (category/type)."""
        n = entity_name.lower()
        return n in event.get("entityName", "").lower()

    def _matches_entity_label(self, event, entity_label):
        """Check if event matches entity label filter (specific instance identifier)."""
        label = entity_label.lower()
        return label in event.get("entityLabel", "").lower()

    def _matches_event_specification_id(self, event, event_specification_id):
        """Check if event matches event specification ID filter."""
        return event.get("eventSpecificationId") == event_specification_id

    def _matches_query(self, event, query):
        """Check if event matches query filter."""
        return query.lower() in str(event).lower()

    def _matches_rca(self, event, rca):
        """Check if event matches root cause analysis filter."""
        probable_cause = event.get("probableCause", {})
        has_rca = probable_cause.get("found", False)

        # If rca is True, return events where probableCause.found is True
        # If rca is False, return events where probableCause.found is False or missing
        return has_rca == rca
    def _optimize_and_limit(self, events, f, max_events):
        """Filter, optimize, and limit events in a single pass — avoids building an intermediate filtered list."""
        has_filters = self._has_active_filters(f)
        result = []
        for event in events:
            if len(result) >= max_events:
                break
            if has_filters and not self._event_matches_filters(event, f):
                continue
            result.append(self._optimize_event_data(event))
        return result

    @with_header_auth(EventsApi)
    async def get_events_by_ids(
        self,
        event_ids: list[str] | str,
        ctx=None, api_client=None,
        resource_type: Optional[str] = None,
        tool_name: Optional[str] = None) -> Dict[str, Any]:
        """
        Get events by their IDs.
        This tool retrieves multiple events at once using their unique IDs.
        It supports both batch retrieval and individual fallback requests if the batch API fails.

        Examples:
        Get events using a list of IDs:
           - event_ids: ["1a2b3c4d5e6f", "7g8h9i0j1k2l"]

        Args:
            event_ids: List of event IDs to retrieve or a comma-separated string of IDs
            ctx: The MCP context (optional)
            api_client: API client for testing (optional)

        Returns:
            Dictionary containing the list of events or error information
        """

        try:
            logger.debug(f"get_events_by_ids called with event_ids={event_ids}")

            # Handle string input conversion
            if isinstance(event_ids, str):
                if event_ids.startswith('[') and event_ids.endswith(']'):
                    try:
                        event_ids = ast.literal_eval(event_ids)
                    except (SyntaxError, ValueError) as e:
                        logger.error(f"Failed to parse event_ids as list: {e}")
                        return {"error": f"Invalid event_ids format: {e}"}
                else:
                    event_ids = [id.strip() for id in event_ids.split(',')]

            # Validate input
            if not event_ids:
                return {
                    "elicitation_needed": True,
                    "reason": "get_events_by_ids: event_ids is required",
                    "api_error": [
                        "event_ids: required — provide a non-empty list of event ID strings. "
                        'Example: ["1a2b3c4d5e6f", "7g8h9i0j1k2l"]'
                    ],
                    "message": (
                        "event_ids is required and must be a non-empty list. "
                        'Example: {"event_ids": ["1a2b3c4d5e6f", "7g8h9i0j1k2l"]}'
                    ),
                }

            logger.debug(f"Processing {len(event_ids)} event IDs")

            # Use the batch API to retrieve all events at once
            try:
                logger.debug("Retrieving events using batch API")
                events_result = await sdk_call_with_keepalive(
                    call_sdk_fn(api_client.get_events_by_ids, request_body=event_ids),
                    ctx=ctx,
                    operation_name="get_events_by_ids",
                    resource_type=resource_type,
                    tool_name=tool_name,
                )

                # A timeout is returned as an error dict; return it rather than iterating its
                # keys, which would fail and trigger the slow per-event fallback below.
                if isinstance(events_result, dict):  # timeout error dict from sdk_call_with_keepalive
                    return events_result

                all_events = []
                for event in events_result:
                    if hasattr(event, 'to_dict'):
                        event_dict = event.to_dict()
                    else:
                        event_dict = event
                    all_events.append(event_dict)

                # Optimize events to reduce token usage
                optimized_events = [self._optimize_event_data(event) for event in all_events]

                result = {
                    "events": optimized_events,
                    "events_count": len(all_events),
                    "successful_retrievals": len(all_events),
                    "failed_retrievals": 0,
                    "summary": self._summarize_events_result(all_events)
                }

                logger.debug(f"Retrieved {result['successful_retrievals']} events successfully using batch API")
                return result

            except Exception as batch_error:
                logger.warning(f"Batch API failed: {batch_error}. Falling back to individual requests.")

                # Fallback to individual requests using without_preload_content
                all_events = []
                for event_id in event_ids:
                    try:
                        logger.debug(f"Retrieving event ID: {event_id}")
                        response_data = await sdk_call_with_keepalive(
                            call_sdk_fn(api_client.get_events_by_ids_without_preload_content, request_body=[event_id]),
                            ctx=ctx,
                            operation_name="get_events_by_ids_fallback",
                            resource_type=resource_type,
                            tool_name=tool_name,
                        )

                        if isinstance(response_data, dict):  # timeout error dict from sdk_call_with_keepalive
                            all_events.append({"eventId": event_id, **response_data})
                            continue
                        # Only 200 carries the events payload here; other 2xx codes
                        # (e.g. 204) have no body to parse, so don't accept the whole 2xx range.
                        if not is_success_status(response_data, allowed={200}):
                            error_message = f"Failed to get event {event_id}: HTTP {response_data.status}"
                            logger.error(error_message)
                            all_events.append({"eventId": event_id, "error": error_message})
                            continue

                        # Read and parse the response content
                        response_text = response_data.data.decode('utf-8')
                        try:
                            event_dict = json.loads(response_text)
                            if isinstance(event_dict, list) and event_dict:
                                all_events.append(event_dict[0])
                            else:
                                all_events.append({"eventId": event_id, "error": "No event data returned"})
                        except json.JSONDecodeError as json_err:
                            error_message = f"Failed to parse JSON for event {event_id}: {json_err}"
                            logger.error(error_message)
                            all_events.append({"eventId": event_id, "error": error_message})

                    except Exception as e:
                        logger.error(f"Error retrieving event ID {event_id}: {e}", exc_info=True)
                        all_events.append({"eventId": event_id, "error": f"Failed to retrieve: {e!s}"})

                # Optimize successful events to reduce token usage
                successful_events = [e for e in all_events if "error" not in e]
                optimized_events = [self._optimize_event_data(event) if "error" not in event else event for event in all_events]

                result = {
                    "events": optimized_events,
                    "events_count": len(all_events),
                    "successful_retrievals": len(successful_events),
                    "failed_retrievals": sum(1 for event in all_events if "error" in event),
                    "summary": self._summarize_events_result(successful_events)
                }

                logger.debug(f"Retrieved {result['successful_retrievals']} events successfully, {result['failed_retrievals']} failed using individual requests")
                return result
        except Exception as e:
            logger.error(f"Error in get_events_by_ids: {e}", exc_info=True)
            return {
                "error": f"Failed to get events by IDs: {e!s}",
                "details": str(e)
            }

<!-- START doctoc generated TOC please keep comment here to allow auto update -->
<!-- DON'T EDIT THIS SECTION, INSTEAD RE-RUN doctoc TO UPDATE -->
**Table of Contents**  *generated with [DocToc](https://github.com/thlorenz/doctoc)*

- [Contributing to MCP-Instana](#contributing-to-mcp-instana)
  - [Prerequisites](#prerequisites)
  - [Architecture](#architecture)
    - [Components](#components)
    - [Repository layout](#repository-layout)
    - [Component requirements](#component-requirements)
  - [Development Workflow](#development-workflow)
    - [1. Fork the repository and create a feature branch](#1-fork-the-repository-and-create-a-feature-branch)
    - [2. Set up the development environment](#2-set-up-the-development-environment)
    - [3. Implement the inner client](#3-implement-the-inner-client)
    - [4. Implement the smart router](#4-implement-the-smart-router)
    - [5. Write the tool description](#5-write-the-tool-description)
    - [6. Register the tool in `server.py`](#6-register-the-tool-in-serverpy)
    - [7. Implement and register prompts](#7-implement-and-register-prompts)
    - [8. Implement and register unit tests](#8-implement-and-register-unit-tests)
    - [9. Verify the tool manually](#9-verify-the-tool-manually)
    - [10. Update the documentation](#10-update-the-documentation)
    - [11. Run the linter](#11-run-the-linter)
    - [12. Pre-PR checklist](#12-pre-pr-checklist)
      - [Step 1: Run tests with coverage](#step-1-run-tests-with-coverage)
      - [Step 2: Final verification](#step-2-final-verification)
  - [Coding Standards](#coding-standards)
    - [Design](#design)
    - [Tool descriptions and schema](#tool-descriptions-and-schema)
    - [Errors and responses](#errors-and-responses)
    - [Code](#code)
  - [Dockerfile](#dockerfile)
  - [Troubleshooting](#troubleshooting)
  - [Getting Help](#getting-help)

<!-- END doctoc generated TOC please keep comment here to allow auto update -->

# Contributing to MCP-Instana

This document describes how to add a new MCP (Model Context Protocol) tool for the [Instana API](https://developer.ibm.com/apis/catalog/instana--instana-rest-api/Introduction) to the mcp-instana project. It specifies the code structure, the development workflow, the coding standards, and the validation required before a pull request is raised.

## Prerequisites

- Python 3.11 or higher
- [`uv`](https://docs.astral.sh/uv/) package manager
- An Instana instance (API token and base URL)
- The Instana Python SDK, [instana/client-python](https://github.com/instana/client-python). The project depends on it as `instana-client` (version pinned in `pyproject.toml`).
- Knowledge of the [Instana API endpoints](https://developer.ibm.com/apis/catalog/instana--instana-rest-api/Introduction) that the tool wraps
- Knowledge of Python `async`/`await`

## Architecture

The server exposes **one MCP tool per domain** (for example `manage_slo` or `manage_releases`), not one tool per API call. Each tool is a *smart router* that accepts an `operation` (and, for larger domains, a `resource_type`) plus a `params` dictionary. The router validates the request and delegates it to an *inner client*, which calls the Instana SDK.

```mermaid
flowchart TD
    Host["MCP host<br/>(Claude, Copilot, Bob, ...)"]

    subgraph Server["mcp-instana server"]
        Router["Smart router<br/>src/router/"]
        Client["Inner client<br/>src/domain/"]
        Router -->|"validated operation and params"| Client
    end

    API["Instana REST API"]

    Host -->|"calls manage_domain"| Router
    Client -->|"instana_client SDK"| API
```

### Components

| Component | Location | Responsibility |
|---|---|---|
| Smart router | `src/router/<domain>_smart_router_tool.py` | Defines the MCP tool. Validates input and routes to the inner client. |
| Inner client | `src/<domain>/` | Calls the Instana SDK and returns dictionaries. |
| Prompts | `src/prompts/<domain>/` | Defines MCP prompts for the domain. |
| Server | `src/core/server.py` | Registers tools, prompts and categories. Handles `--tools` and `--omit-tools`. |
| Core utilities | `src/core/` | `BaseInstanaClient`, decorators, SDK call helpers, pagination, time parsing, validation. |

### Repository layout

```text
src/
├── router/                  Smart routers. One MCP tool per domain.
├── <domain>/                Inner clients that wrap the Instana SDK
│                            (for example slo/, releases/, maintenance_window/).
├── prompts/<domain>/        MCP prompts for the domain.
└── core/
    ├── server.py            Server entry point, tool and prompt registration, --tools categories.
    ├── utils.py             BaseInstanaClient, register_as_tool, with_header_auth,
    │                        sdk_call_with_keepalive, call_sdk_fn.
    └── ...                  Shared helpers: pagination.py, timestamp_utils.py,
                             validation.py, elicitation.py, ui_links.py.

tests/
├── <domain>/                Unit tests for routers and inner clients (mirrors src/).
├── prompts/<domain>/        Unit tests for prompts.
└── run_all_tests.py         Test runner with an explicit list of test modules.

docs/                        TOOLS_AND_EXAMPLES.md, PERMISSIONS.md, MCP client guides.
```

### Component requirements

**Smart router**

- Is the only layer registered as an MCP tool, using `@register_as_tool(...)`.
- Subclasses `BaseInstanaClient`.
- Applies defaults, normalizes aliases, and validates `operation` (and `resource_type`).
- Returns an elicitation payload for invalid or missing input (see [Coding Standards](#coding-standards)).
- Creates the inner client in `__init__` with a lazy import, to avoid circular dependencies.

**Inner client**

- Subclasses `BaseInstanaClient`.
- Does not use `@register_as_tool`.
- Decorates each method that calls Instana with `@with_header_auth(<SdkApiClass>)`, which injects `api_client`.
- Calls the SDK through `sdk_call_with_keepalive(call_sdk_fn(...), ...)` and checks the result with `self.check_response_status(...)`.
- Always returns a dictionary.

**Authentication**

- Is handled by `@with_header_auth`. Tool code does not read or log credentials.
- Stdio mode: credentials come from `INSTANA_API_TOKEN` and `INSTANA_BASE_URL`.
- Streamable HTTP mode: credentials come from request headers (for example `instana-api-token` and `instana-base-url`).

**Categories**

- Every tool belongs to a category (for example `app`, `infra`, `slo`).
- Categories are selected with `--tools` / `--omit-tools` and with the `select-tools` / `omit-tools` HTTP headers.
- A tool that is not wired into a category is not exposed. See [step 6](#6-register-the-tool-in-serverpy).

## Development Workflow

In the steps below, `<domain>` is the name of the area the tool covers (for example `releases`), and `<Domain>` is the same name in CamelCase.

### 1. Fork the repository and create a feature branch

Contributions are made from a personal fork. Do not create branches directly in the upstream repository.

1. Fork [instana/mcp-instana](https://github.com/instana/mcp-instana) to your own GitHub account, using the **Fork** button on GitHub.
2. Clone your fork, add the upstream repository as a remote, and create the feature branch:

```bash
# Clone your fork (replace <your-github-username>)
git clone git@github.com:<your-github-username>/mcp-instana.git
cd mcp-instana

# Add the upstream repository as a remote
git remote add upstream https://github.com/instana/mcp-instana.git

# Update main from upstream and push it to your fork
git checkout main
git pull upstream main
git push origin main

# Create the feature branch
git checkout -b <feature-branch-name>
```

Push the feature branch to your fork (`git push origin <feature-branch-name>`) and open the pull request from the fork against the `main` branch of `instana/mcp-instana`.

### 2. Set up the development environment

```bash
# Install the project and development dependencies from the checkout
uv sync --extra dev
```

`pip install mcp-instana` installs the published package, not the local changes, and is not suitable for development.

### 3. Implement the inner client

Create `src/<domain>/<domain>_tools.py` with a class named `<Domain>MCPTools(BaseInstanaClient)`. Add an empty `__init__.py` if the folder is new. Templates: [`src/releases/releases_tools.py`](src/releases/releases_tools.py) and [`src/alert_channel/alert_channels_tools.py`](src/alert_channel/alert_channels_tools.py).

```python
import logging
from typing import Any, Dict, Optional

from instana_client.api.releases_api import ReleasesApi

from src.core.utils import BaseInstanaClient, call_sdk_fn, sdk_call_with_keepalive, with_header_auth

logger = logging.getLogger(__name__)


class ReleasesMCPTools(BaseInstanaClient):
    @with_header_auth(ReleasesApi)
    async def get_release(
        self,
        release_id: str,
        ctx=None,
        api_client=None,
        resource_type: Optional[str] = None,
        tool_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Get one release by ID."""
        try:
            response = await sdk_call_with_keepalive(
                call_sdk_fn(api_client.get_release_without_preload_content, release_id=release_id),
                ctx=ctx,
                operation_name="get_release",
                resource_type=resource_type,
                tool_name=tool_name,
            )
            if (err := self.check_response_status(response, "get release", logger)):
                return {"success": False, **err}
            ...  # parse response.data and return a dictionary
        except Exception as e:
            logger.error("get_release failed: %s", e, exc_info=True)
            return {"success": False, "error": f"Failed to get release: {e!s}"}
```

Notes:

- Use the SDK `*_without_preload_content` variants and parse the JSON in the client when the SDK Pydantic models reject real responses.
- Pass `resource_type` and `tool_name` from the router to the SDK helper so that calls are traceable in logs.
- Use `src/core/pagination.py` for pagination and `src/core/timestamp_utils.py` for time parsing.
- A domain that needs several SDK APIs uses one client class per API, in the same folder.

### 4. Implement the smart router

Create `src/router/<domain>_smart_router_tool.py` with a class named `<Domain>SmartRouterMCPTool(BaseInstanaClient)`. Templates: [`alert_channels_smart_router_tool.py`](src/router/alert_channels_smart_router_tool.py) (read-only tools) and [`maintenance_window_smart_router.py`](src/router/maintenance_window_smart_router.py) or [`releases_smart_router_tool.py`](src/router/releases_smart_router_tool.py) (tools with write/update operations).

```python
import logging
from typing import Any, Dict, Optional

from fastmcp import Context
from mcp.types import ToolAnnotations

from src.core.utils import BaseInstanaClient, register_as_tool

logger = logging.getLogger(__name__)

VALID_OPERATIONS = ["get_release", "get_all_releases", "create_release", "update_release", "delete_release"]


class ReleasesSmartRouterMCPTool(BaseInstanaClient):
    def __init__(self, read_token: str, base_url: str):
        super().__init__(read_token=read_token, base_url=base_url)
        # Lazy import to avoid circular dependencies
        from src.releases.releases_tools import ReleasesMCPTools
        self.releases_client = ReleasesMCPTools(read_token, base_url)

    @register_as_tool(
        title="Manage Instana Releases",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False),
        description="""...see step 5...""",
    )
    async def manage_releases(
        self,
        operation: str,
        params: Optional[Dict[str, Any]] = None,
        ctx: Optional[Context] = None,
    ) -> Dict[str, Any]:
        """Unified Instana releases manager."""
        TOOL_NAME = "manage_releases"
        try:
            params = params or {}
            if operation not in VALID_OPERATIONS:
                return {
                    "elicitation_needed": True,
                    "reason": "invalid_operation",
                    "api_error": [{"field": "operation", "issue": f"'{operation}' is not valid", "expected": VALID_OPERATIONS}],
                    "message": f"Invalid operation '{operation}'. Valid operations: {VALID_OPERATIONS}",
                }
            # Validate required params, then route to the inner client, for example:
            # return await self.releases_client.get_release(release_id=params["release_id"], ctx=ctx, tool_name=TOOL_NAME)
        except Exception as e:
            logger.error("[%s] Unhandled router error: %s", TOOL_NAME, e, exc_info=True)
            return {"error": f"Releases smart router error: {e!s}"}
```

Router conventions:

| Area | Convention |
|---|---|
| Tool annotations | • Read-only tools (e.g. `automation`, `alert_channels`): `ToolAnnotations(readOnlyHint=True, destructiveHint=False)`<br/>• Tools with write/update capabilities (e.g. `releases`, `application`, `infra`, `slo`, `maintenance_window`): `ToolAnnotations(readOnlyHint=False, destructiveHint=False)` |
| Constants | Operation and parameter names are defined as constants (see `OP_*` and `PARAM_*` in the maintenance window router). |
| Optional arguments | Every optional argument has a default. Some MCP clients omit them. |
| Parameter aliases | Common aliases are accepted (for example `page_size` and `pageSize`). |
| Resource types | A domain with several resource types adds a `resource_type` argument and routes on it, as the maintenance window router does. A domain with one resource type uses `operation` and `params` only. |

### 5. Write the tool description

The `description=` argument of `@register_as_tool` is what the LLM reads to decide when and how to call the tool. If `description=` is not set, the first paragraph of the docstring is used. Routers must set `description=` explicitly.

A description contains, in this order:

1. One line stating what the tool does.
2. The resource types and operations.
3. For each operation: purpose, required parameters, optional parameters.
4. An `Args` section describing each parameter with its allowed values and formats.
5. Rules the LLM must follow (for example time formats, "never guess IDs").
6. Examples that cover every operation and the main parameter combinations.

Reference: the description of `manage_maintenance_windows` in [`maintenance_window_smart_router.py`](src/router/maintenance_window_smart_router.py).

### 6. Register the tool in `server.py`

Tool registration requires five changes in [`src/core/server.py`](src/core/server.py). If one is missing, the tool is not exposed or cannot be filtered.

1. **`MCPState`**: add a field, for example `smart_router_releases_client: Any = None`.
2. **`get_client_categories()`**: import the router and add it to a category:
   ```python
   "releases": [
       ('smart_router_releases_client', ReleasesSmartRouterMCPTool),
   ],
   ```
3. **`_CATEGORY_TO_TOOLS`**: map the category to the tool name that the router registers, for example `"releases": frozenset({"manage_releases"})`. This map drives the `select-tools` / `omit-tools` header filtering.
4. **`--tools` help text** (the `help=` of the `--tools` argument in `main()`): add the new category name.
5. **`all_categories`** (the set defined in `main()`): add the new category name. `--tools` and `--omit-tools` validate against this set.

Add the new category to the expected lists in `tests/core/test_server.py`:
`test_get_client_categories_alphabetical_order`,
`test_get_prompt_categories_alphabetical_order` (keep them alphabetical), and
`test_category_map_has_all_known_categories`.

### 7. Implement and register prompts

Most tools have prompts. They provide ready-made entry points for the tool in MCP hosts.

**Prompts class.** Create `src/prompts/<domain>/<domain>_prompts.py` (and an `__init__.py` if the folder is new). Template: [`src/prompts/slo/slo_prompts.py`](src/prompts/slo/slo_prompts.py).

```python
from typing import Optional

from src.prompts import auto_register_prompt


class SLOPrompts:
    """Class containing SLO-related prompts."""

    @auto_register_prompt
    @staticmethod
    def get_slo_report_full(slo_id: str, var_from: Optional[str] = None) -> str:
        """Generate a full SLO report"""
        return f"""
        Generate a full SLO report.

        Call:
          manage_slo, resource_type="report", operation="get",
          params={{"slo_id": "{slo_id}"}}
          → slo_id (required): {slo_id}
          → var_from (optional): {var_from or '(not specified)'}

        Presentation guidelines:
        - ...
        """

    @classmethod
    def get_prompts(cls):
        """Return all (name, method) tuples for all prompts defined in this class."""
        return [
            ('get_slo_report_full', cls.get_slo_report_full),
        ]
```

Requirements:

- Each prompt is a `@staticmethod` decorated with `@auto_register_prompt`.
- Each prompt is listed in `get_prompts()`.
- A prompt names the tool, the `resource_type`, the `operation` and the `params` to call, and states how to present the result.

**Registration.** In `get_prompt_categories()` in `src/core/server.py`:

1. Import the class inside the `try` block.
2. Call `<Domain>Prompts.get_prompts()` and store the result in a variable.
3. Add the variable to the returned dictionary under the **same category name** as the tool:
   ```python
   "slo": [
       ("SLO", slo_prompts),
   ],
   ```

Prompts are enabled and disabled with the same `--tools` category as the tool.

**Tests.** Add `tests/prompts/<domain>/test_<domain>_prompts.py` (with an `__init__.py`). Template: [`tests/prompts/slo/test_slo_prompts.py`](tests/prompts/slo/test_slo_prompts.py). Register the module in `tests/run_all_tests.py` (see step 8).

### 8. Implement and register unit tests

Add tests in `tests/<domain>/test_<module>.py` (with an `__init__.py` in the directory). Tests cover both layers:

- **Router**: validation, routing to the correct method, error payloads.
- **Inner client**: success, API error response, exception.

Template for mocking the SDK and `mcp` modules: [`tests/maintenance_window/test_maintenance_window_smart_router.py`](tests/maintenance_window/test_maintenance_window_smart_router.py). See [`tests/README.md`](tests/README.md) for further detail.

Run the tests, then run the whole suite. All tests must pass.

```bash
# Tests for one domain
uv run pytest tests/<domain> -q

# The whole suite
uv run pytest tests -q
```

`uv run test` (used by CI) runs the explicit module list in `tests/run_all_tests.py` when it is called without arguments. Add each new test module to that list so that it is also run by `uv run test`.

### 9. Verify the tool manually

Start the server from the checkout. All start options are described in [Starting the Local MCP Server](README.md#starting-the-local-mcp-server).

```bash
# Streamable HTTP mode with debug logging
uv run src/core/server.py --transport streamable-http --debug

# Only one category
uv run src/core/server.py --transport streamable-http --tools <category> --debug

# List all available categories
uv run src/core/server.py --list-tools
```

Connect an MCP client to the local server. The README lists the [supported MCP clients](README.md#supported-mcp-clients) and links to a setup guide for each client in `docs/mcp-clients/`. In streamable HTTP mode, credentials are passed as headers (see [Streamable HTTP Mode](README.md#streamable-http-mode)). In stdio mode, credentials come from `INSTANA_API_TOKEN` and `INSTANA_BASE_URL`.

Verify that:

- the tool appears in the tool list and is hidden when its category is omitted,
- the LLM selects the correct operation and parameters from the description,
- the prompts are listed,
- error cases return actionable messages.

### 10. Update the documentation

- [`README.md`](README.md): add a row to the **Available Tools** table.

  ```markdown
  | Tool                 | Category        | Description                                |
  |----------------------|-----------------|--------------------------------------------|
  | `manage_<domain>`    | <Category name> | <One-line description of what it manages>  |
  ```
- [`docs/TOOLS_AND_EXAMPLES.md`](docs/TOOLS_AND_EXAMPLES.md): add the category to the **Tool Categories** table, and add a section with capabilities and example prompts. Follow the existing format: a `## N. <Title>` heading with a `**Tool Name:** \`manage_<domain>\`` line immediately following:

  ```markdown
  ## 12. Alert Channels

  **Tool Name:** `manage_alert_channels`
  ```
- [`docs/PERMISSIONS.md`](docs/PERMISSIONS.md): add a `#### manage_<domain>` table with the Instana permission each operation needs, under "Read-Only Tools" or "Tools With Write Operations".
- [`README.md`](README.md#tool-filtering) and [`docs/TOOLS_FILTERING_CUSTOMIZATIONS.md`](docs/TOOLS_FILTERING_CUSTOMIZATIONS.md): add the new category identifier to the list of available categories.

### 11. Run the linter

The project uses [Ruff](https://github.com/astral-sh/ruff). Configuration and lint rules are defined in `pyproject.toml` under `[tool.ruff.lint]` and checked via `./run_ruff_check.sh`.

```bash
# Check for issues
./run_ruff_check.sh

# Fix issues automatically
./run_ruff_check.sh --fix

# Also apply unsafe fixes (review the diff afterwards)
./run_ruff_check.sh --fix --unsafe-fixes
```

Relative imports are banned. Use absolute imports (`from src.core.utils import ...`).

### 12. Pre-PR checklist

All items are required before a pull request is raised. On pull requests against `main`, the CI workflow ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs `ruff check`, the unit tests and the mocked E2E tests in `tests/e2e/`.

#### Step 1: Run tests with coverage

```bash
uv run coverage erase && uv run coverage run --source=src -m pytest tests -q && uv run coverage report -m
```

**Coverage requirements:**

- Aim for at least 85% line coverage (see [Coverage Goals](tests/README.md#coverage-goals)).

If coverage is below 85%, add tests for the uncovered code.

#### Step 2: Final verification

- [ ] `uv run pytest tests -q` passes, and the coverage target of 85% is met
- [ ] `./run_ruff_check.sh` passes
- [ ] The tool is registered in all five places in `server.py`, and `tests/core/test_server.py` is updated
- [ ] Prompts are implemented and registered in `get_prompt_categories()` (if the tool has prompts)
- [ ] `README.md`, `docs/TOOLS_AND_EXAMPLES.md`, `docs/PERMISSIONS.md`, and `docs/TOOLS_FILTERING_CUSTOMIZATIONS.md` are updated

## Coding Standards

### Design

| Requirement | Prohibited |
|---|---|
| One tool per domain, with `operation` / `params` (and `resource_type` when needed). | One MCP tool per SDK call. |
| Only the router is registered with `@register_as_tool`. | `@register_as_tool` on inner client methods. |
| Shared logic lives in `src/core/` and is reused. | Copies of pagination, time parsing or auth code in a domain module. |
| The inner client is imported lazily inside the router `__init__`. | Module-level imports of routers and clients that create circular imports. |

### Tool descriptions and schema

| Requirement | Prohibited |
|---|---|
| `description=` is set explicitly and covers every operation, required and optional parameters, and examples. | Relying on a short docstring. The LLM reads the description, not the code. |
| Accepted formats (for example time formats) are documented, and the description states what the LLM must not do ("never guess the current date"). | Letting the LLM invent IDs, timestamps or names. A lookup or list operation is provided instead. |
| `ToolAnnotations` match the tool's capabilities: `readOnlyHint=True` for read-only tools (e.g. `automation`, `alert_channels`), and `readOnlyHint=False` for tools with write operations (e.g. `releases`, `application`, `slo`, `maintenance_window`). | Misrepresenting a write-capable tool as read-only. |
| Optional parameters have defaults, and common aliases are accepted. | Assuming that the client sends every argument. |

### Errors and responses

| Requirement | Prohibited |
|---|---|
| Tools return dictionaries. Inner clients return `{"success": False, "error": "..."}`, routers return `{"error": "..."}`. | Raising exceptions out of a tool. |
| Invalid or missing input returns an elicitation payload: `{"elicitation_needed": True, "reason": ..., "api_error": [{"field", "issue", "expected"}], "message": ...}`. | Vague errors such as "invalid input". |
| HTTP errors are handled with `self.check_response_status(...)` and `handle_api_error_response(...)`. | Ignoring the HTTP status of SDK responses. |
| Responses are small: paginated, projected to the needed fields, trimmed for large catalogs. | Returning full raw API payloads. They consume the LLM context window. |
| Secrets and tokens are masked in responses (see `manage_alert_channels`). | Returning credentials, webhook URLs or tokens. |

### Code

| Requirement | Prohibited |
|---|---|
| `logging.getLogger(__name__)` at the right level. | `print()`. In stdio mode stdout carries the MCP protocol. |
| `@with_header_auth` creates the SDK client. | Reading or logging tokens or base URLs in tool code. |
| Absolute imports. | Relative imports (banned by Ruff). |
| Code passes all Ruff checks (`./run_ruff_check.sh`). | Bypassing or ignoring linter errors. |
| Unit tests are written together with the code, targeting 85% coverage. | Deferring tests. |

## Dockerfile

The container image is built from `Dockerfile`. Changes to the image are made in that file only.

## Troubleshooting

| Symptom | Cause and resolution |
|---|---|
| `ImportError` / circular import | Use absolute imports (`src....`). Import the inner client lazily inside the router `__init__`. |
| Tool does not appear in the host | The router is missing from `get_client_categories()`, or `MCPState` has no field for it. Run `uv run src/core/server.py --list-tools` to list the registered classes. |
| Tool disappears with `select-tools` / `omit-tools` | The category and tool name are missing from `_CATEGORY_TO_TOOLS`. Category names must match exactly. |
| `Unknown category` on startup | The category is missing from `_CATEGORY_TO_TOOLS` or from the `all_categories` set in `main()`. |
| Prompts do not appear | The prompts class is not imported or not added in `get_prompt_categories()` under the tool's category name, or a prompt is missing from `get_prompts()`. |
| `tests/core/test_server.py` category test fails | Update the expected category lists in `test_get_client_categories_alphabetical_order`, `test_get_prompt_categories_alphabetical_order`, and `test_category_map_has_all_known_categories`. |
| Tests do not run with `uv run test` | Add the test module to the `test_modules` list in `tests/run_all_tests.py` (or run with `uv run pytest`). |
| Authentication error (stdio) | Set `INSTANA_API_TOKEN` and `INSTANA_BASE_URL`. |
| Authentication error (streamable HTTP) | Send the required Instana headers from the MCP client. |
| HTTP 401/403 from Instana | The API token lacks permissions for the operation. See [`docs/PERMISSIONS.md`](docs/PERMISSIONS.md). |
| SSL errors against a test instance | Check `INSTANA_SSL_VERIFY` and `INSTANA_CA_BUNDLE`. |
| Slow calls time out | The timeout is set by `INSTANA_API_TIMEOUT` (seconds). |
| LLM selects the wrong operation or parameters | Improve the tool description with examples and explicit rules (step 5). |

For more detail while debugging, start the server with `--debug` (or `--log-level DEBUG`) and read the server log. Use logging, not `print()`.

## Getting Help

Open an issue in this repository or contact the project maintainers.
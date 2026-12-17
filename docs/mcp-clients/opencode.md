## OpenCode Setup

OpenCode is an open-source AI coding assistant with an interactive terminal interface (CLI / TUI). It connects to the Instana MCP server using these transport methods:

- Streamable HTTP
- stdio

### Prerequisites

- OpenCode with the `mcp.servers` configuration schema (V2). Check with `opencode --version` (see [OpenCode Installation](https://opencode.ai/docs)).
- An Instana instance URL and API token.

### Configuration File Locations

You can configure MCP servers either globally (across all projects) or per-project:

- **Global Configuration:** `~/.config/opencode/opencode.json` (or `opencode.jsonc`)
- **Project Configuration:** `opencode.json` (or `opencode.jsonc`) in your project root directory

---

### Streamable HTTP Mode (Recommended)

Streamable HTTP mode connects to a running Instana MCP server over HTTP/HTTPS.

**Step 1: Start the MCP Server in Streamable HTTP Mode**

Before configuring OpenCode, start the MCP server in Streamable HTTP mode. Please refer to the [Starting the Local MCP Server](../../README.md#starting-the-local-mcp-server) section for detailed instructions.

**Step 2: Configure OpenCode**

#### Option A: Using Configuration File

Add the following to your `opencode.json` or `opencode.jsonc`:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "instana": {
        "type": "remote",
        "url": "http://0.0.0.0:8080/mcp",
        "oauth": false,
        "headers": {
          "instana-base-url": "https://your-instana-instance.instana.io",
          "instana-api-token": "your_instana_api_token"
        }
      }
    }
  }
}
```

**Note:**
- Replace `https://your-instana-instance.instana.io` and `your_instana_api_token` with your actual Instana instance URL and API token.
- OpenCode enables OAuth by default for remote servers; setting `"oauth": false` is required as Instana MCP uses header-based API token authentication.
- You can use environment variable substitution in your configuration file, for example: `"instana-api-token": "{env:INSTANA_API_TOKEN}"`.

**Optional: Restrict visible tool categories**

Add the `select-tools` header to limit which tool categories this client sees (see [Tool Filtering](../../README.md#tool-filtering-via-http-header-streamable-http-mode)):

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "instana": {
        "type": "remote",
        "url": "http://0.0.0.0:8080/mcp",
        "oauth": false,
        "headers": {
          "instana-base-url": "https://your-instana-instance.instana.io",
          "instana-api-token": "your_instana_api_token",
          "select-tools": "infra,events"
        }
      }
    }
  }
}
```

Available categories are listed in the [Tool Filtering](../../README.md#tool-filtering-via-http-header-streamable-http-mode) section.

#### Option B: Using OpenCode CLI

1. Add the server using `opencode mcp add` (append `--global` to configure across all projects):

   ```bash
   opencode mcp add instana \
     --url http://0.0.0.0:8080/mcp \
     --header 'instana-base-url=https://your-instana-instance.instana.io' \
     --header 'instana-api-token=your_instana_api_token'
   ```

2. Open the generated `opencode.json` (or `~/.config/opencode/opencode.json`) and ensure `"oauth": false` is present under the `instana` entry:

   ```json
   "instana": {
     "type": "remote",
     "url": "http://0.0.0.0:8080/mcp",
     "oauth": false,
     "headers": {
       "instana-base-url": "https://your-instana-instance.instana.io",
       "instana-api-token": "your_instana_api_token"
     }
   }
   ```

**Step 3: Verify the Connection**

1. Run `opencode mcp list` to check server status:
   ```bash
   opencode mcp list
   ```
   You should see `instana` listed as connected.

2. Launch OpenCode in your terminal and test with a query:
   ```bash
   opencode
   ```
   Inside OpenCode, you can run `/mcps` to see available tools or ask a query directly:
   ```
   List my applications in Instana.
   ```

---

### Remote Server

Use the configuration below to connect to an Instana MCP server running on a remote host (e.g., deployed on IBM Code Engine):

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "instana": {
        "type": "remote",
        "url": "https://<your-mcp-server-host>/mcp",
        "oauth": false,
        "headers": {
          "instana-base-url": "https://your-instana-instance.instana.io",
          "instana-api-token": "your_instana_api_token"
        }
      }
    }
  }
}
```

**Note:** Always use `https://` for remote hosts to ensure credentials transmitted via HTTP headers are encrypted in transit. The MCP server runs behind your platform's TLS-terminating endpoint (e.g., IBM Code Engine or reverse proxy).

---

### Stdio Mode

Stdio transport runs the MCP server as a local child process on your machine. Please refer to the [Starting in Stdio Mode](../../README.md#starting-in-stdio-mode) section for detailed instructions on prerequisites and configuration.

**Step 1: Configure OpenCode**

#### Configuration (PyPI Installation - Recommended)

Add the following to your `opencode.json` or `opencode.jsonc`:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "instana": {
        "type": "local",
        "command": [
          "mcp-instana",
          "--transport",
          "stdio"
        ],
        "environment": {
          "INSTANA_BASE_URL": "https://your-instana-instance.instana.io",
          "INSTANA_API_TOKEN": "your_instana_api_token"
        }
      }
    }
  }
}
```

Or add it using the OpenCode CLI:

```bash
opencode mcp add instana \
  --env INSTANA_BASE_URL=https://your-instana-instance.instana.io \
  --env INSTANA_API_TOKEN=your_instana_api_token \
  -- mcp-instana --transport stdio
```

**Note:** If you encounter "command not found" errors, use the full path to `mcp-instana` (e.g., `/path/to/mcp-instana` or `.venv/bin/mcp-instana`). Find it with `which mcp-instana` and use that path in the `command` array instead.

#### Configuration (Development Installation)

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "instana": {
        "type": "local",
        "command": [
          "uv",
          "run",
          "--directory",
          "<path-to-mcp-instana-folder>",
          "src/core/server.py",
          "--transport",
          "stdio"
        ],
        "environment": {
          "INSTANA_BASE_URL": "https://your-instana-instance.instana.io",
          "INSTANA_API_TOKEN": "your_instana_api_token"
        }
      }
    }
  }
}
```

**Note:**
- Set `--directory` to the absolute path of your cloned `mcp-instana` directory.
- If `uv` is not found in PATH, use the full path returned by `which uv`.

**Step 2: Verify the Connection**

1. Run `opencode mcp list` to check server status:
   ```bash
   opencode mcp list
   ```
   You should see `instana` listed as connected.

2. Launch OpenCode in your terminal and test with a query:
   ```bash
   opencode
   ```
   Inside OpenCode, you can run `/mcps` to see available tools or ask a query directly:
   ```
   List my applications in Instana.
   ```

---

For more information about MCP configuration in OpenCode, see the [OpenCode MCP Documentation](https://opencode.ai/docs/mcp-servers/).
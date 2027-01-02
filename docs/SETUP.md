# Connect spendguard to your MCP client

spendguard runs as a local stdio MCP server. Set it up on the same
computer (or remote development host) that runs your MCP client. You can
verify the connection without a cloud account or executing SQL.

## 1. Install the server

Install Git and Python 3.10 or newer, then clone and install spendguard in
its own virtual environment. On macOS or Linux:

```sh
git clone https://github.com/tanveer-arch/spendguard.git
cd spendguard
python3 -m venv .venv
.venv/bin/python -m pip install . "mcp<2"
pwd
```

On Windows PowerShell:

```powershell
git clone https://github.com/tanveer-arch/spendguard.git
Set-Location spendguard
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install . "mcp<2"
(Get-Location).Path
```

The current server imports FastMCP from the MCP Python SDK 1.x. The
explicit `mcp<2` constraint keeps this installation compatible until the
server migrates to SDK 2.x.

The installed command is `spendguard`, not the distribution name
`spendguard-mcp`. Use an **absolute** path to the installed executable
in the examples below. Replace `/absolute/path/to/spendguard` with the
clone path printed above. On Windows, for example, use
`C:/Users/your-name/spendguard/.venv/Scripts/spendguard.exe` instead
(forward slashes avoid JSON backslash escaping).
This approach does not depend on the client's PATH or a published
package version. The optional `serve` argument selects stdio explicitly.

Keep any existing server entries in the configuration; merge only the
`spendguard` entry into the appropriate top-level object. JSON does not
allow trailing commas.

## Alternative: run the published package with uvx

Install [uv](https://docs.astral.sh/uv/) and use this command to launch the
published package in an isolated environment:

```sh
uvx --from spendguard-mcp --with "mcp<2" spendguard
```

The PyPI distribution is `spendguard-mcp`, while the console script is
`spendguard`. Keep `--with "mcp<2"` for the currently published package:
its metadata allows MCP SDK 2.x, but this server currently uses the SDK 1.x
FastMCP API. The repository dependency is also capped at `mcp<2` so the
same compatibility rule applies to the next package release.

For an MCP client using stdio, configure `uvx` as the command and pass
these arguments:

```json
{
  "mcpServers": {
    "spendguard": {
      "command": "uvx",
      "args": ["--from", "spendguard-mcp", "--with", "mcp<2", "spendguard"]
    }
  }
}
```
## 2. Choose one client

### Claude Code

In the project where you use Claude Code, create or edit
`.mcp.json` at the project root:

```json
{
  "mcpServers": {
    "spendguard": {
      "type": "stdio",
      "command": "/absolute/path/to/spendguard/.venv/bin/spendguard",
      "args": ["serve"]
    }
  }
}
```

Open Claude Code in that project and approve the project server after
reviewing the command. Use `/mcp` to inspect the connection, or
`claude mcp list` in your terminal. For a private, project-local
configuration instead of a shared file, you can use:

```sh
claude mcp add --transport stdio --scope local spendguard -- "/absolute/path/to/spendguard/.venv/bin/spendguard" serve
```

Use one setup method, not both. See the
[Claude Code MCP documentation](https://code.claude.com/docs/en/mcp).

### Claude Desktop

In Claude Desktop, open application Settings, select Developer, and
choose Edit Config. The file is normally
`~/Library/Application Support/Claude/claude_desktop_config.json` on macOS,
`%APPDATA%/Claude/claude_desktop_config.json` on Windows, or
`~/.config/Claude/claude_desktop_config.json` on Linux.

Add this entry:

```json
{
  "mcpServers": {
    "spendguard": {
      "command": "/absolute/path/to/spendguard/.venv/bin/spendguard",
      "args": ["serve"]
    }
  }
}
```

Save the JSON, quit Claude Desktop completely and relaunch it. Look for
spendguard in the available connectors/tools in the conversation.
See [connecting local servers](https://modelcontextprotocol.io/docs/2026-07-28/develop/connect-local-servers).

### Cursor

In the project root, create `.cursor/mcp.json` (create the directory
if needed). For a personal server available across projects, use
`~/.cursor/mcp.json` instead.

```json
{
  "mcpServers": {
    "spendguard": {
      "command": "/absolute/path/to/spendguard/.venv/bin/spendguard",
      "args": ["serve"]
    }
  }
}
```

Open Cursor's MCP settings, check that spendguard is enabled and approve
it if prompted. Use an agent session on the computer where you installed
the executable, not a cloud agent without that installation.
See [Cursor's MCP setup guide](https://cursor.com/guides/coding-agent-mcp).

### VS Code with GitHub Copilot

For the current Copilot harness, use the Command Palette's
`MCP: Add Server` and select the Copilot Global destination (normally
`~/.copilot/mcp-config.json`, or under `COPILOT_HOME` if set).
Alternatively edit that file directly. Use the following native format:

```json
{
  "mcpServers": {
    "spendguard": {
      "type": "stdio",
      "command": "/absolute/path/to/spendguard/.venv/bin/spendguard",
      "args": ["serve"],
      "tools": ["describe_engine_capabilities", "estimate_query_cost", "suggest_cheaper_query", "spend_report", "set_budget", "run_query_bounded"]
    }
  }
}
```

For a workspace-specific native configuration, put the same entry in
`.mcp.json` at the workspace root. In the Agent Customizations editor,
look for MCP Servers or use `MCP: List Servers` to check the connection.
If you connect to a remote host, install the executable there and update
its absolute path.

Older/editor-managed configurations use `.vscode/mcp.json` at the
workspace root, with a different top-level key:

```json
{
  "servers": {
    "spendguard": {
      "type": "stdio",
      "command": "/absolute/path/to/spendguard/.venv/bin/spendguard",
      "args": ["serve"]
    }
  }
}
```

This editor-managed format is for Local harness compatibility, not the
recommended native Copilot setup. In either case, check the server's
command and only grant tool approvals you intend to use. See the
[VS Code MCP configuration reference](https://code.visualstudio.com/docs/agents/reference/mcp-configuration).

## 3. Verify the connection without credentials

In the selected client, ask:

> Call spendguard's describe_engine_capabilities tool with engine
> "bigquery". Do not estimate or execute any SQL.

The result should identify the `bigquery` engine and its accuracy tier
`PRECISE` with capability details and caveats. This tool reads a static
capability description without connecting to a warehouse. You should
also see the other five tools listed in the [README](../README.md#the-tools).
No cloud credentials or spend budget are required for this check.

## 4. Configure a warehouse only when needed

The basic configurations above deliberately omit credentials. For a
warehouse you are authorized to access, add an `env` object inside the
server entry. The existing
[sample configuration](../examples/.mcp.json.example) lists the
environment variable names. Set only the variables for the engine you
intend to use:

- BigQuery: `BIGQUERY_PROJECT` and application default credentials
  (for example, `GOOGLE_APPLICATION_CREDENTIALS` pointing to a local
  credential file).
- Snowflake: `SNOWFLAKE_ACCOUNT`, `SNOWFLAKE_USER`, optionally
  `SNOWFLAKE_ROLE` and `SNOWFLAKE_WAREHOUSE`, and the applicable
  authentication variable (password or private key file path).
- Databricks: `DATABRICKS_SERVER_HOSTNAME`, `DATABRICKS_HTTP_PATH`,
  `DATABRICKS_TOKEN`; optionally configure `DATABRICKS_WAREHOUSE_SIZE`
  and `DATABRICKS_TIER`.

Use your client's supported private secret/environment configuration, and
restart/reconnect the server after changes. Avoid putting real secrets
in shared JSON or version control, or sending them in prompts. Prefer
restricted warehouse permissions. Do not approve live warehouse operations
until you understand the cost and have set an appropriate budget.

## Troubleshooting

- If the server cannot launch, confirm that the absolute executable path
  exists and that the virtual environment installation succeeded. The
  `spendguard serve` command waits for MCP input on stdin; it is not a web
  server and should not be expected to return a URL.
- If a tool is absent, verify the client-specific JSON key, restart or
  reconnect the server, and check its status/logs for startup errors.
- A missing warehouse credential does not prevent the capability check.
  Configure credentials only before the warehouse-specific tools are needed.
- The ledger defaults to `~/.spendguard/`; set `SPENDGUARD_HOME` in the
  server's environment for a different local directory. Do not commit ledger
  or spend data.

# DOTMAX MCP

[简体中文](README.zh-CN.md) · [DOTMAX G1](https://dotmax.net) · [Manage connections](https://mcp.dotmax.net/oauth/connections)

[DOTMAX G1](https://dotmax.net) mounts on the toilet rim and tracks protein metabolism (`UREA`), fat burning (`KET`) and hydration (`HI`) trends at home. Connect your assistant to review these trends alongside food and water logs, record an entry you approve, or check your device status.

## Connect your assistant

The hosted endpoint is `https://mcp.dotmax.net/mcp`. Choose **Streamable HTTP** and **OAuth 2.1**. No local server is required. For file-based setup, download this repository and run commands from its root.

| Client | Quick setup |
| --- | --- |
| Claude Code | Run `claude --plugin-dir .` to load the server and [skill](skills/dotmax-health/SKILL.md) for this session. Open `/mcp` to authenticate. |
| Cursor | Merge the `dotmax` entry from [.mcp.json](.mcp.json) into `mcpServers` in `.cursor/mcp.json`. Enable it and connect. |
| Codex | Run `./codex/install.sh`, then follow the browser prompt. If needed, run `codex mcp login dotmax`. For manual setup, merge [config.toml](codex/config.toml) into your Codex configuration. |
| Kimi Code CLI | Run `kimi mcp add --transport http --auth oauth dotmax https://mcp.dotmax.net/mcp`. |
| Muse | Import [mcp-client.json](adapters/kimi-muse-dsh/mcp-client.json) or enter the hosted endpoint. |
| DeepSeek Harness | Use the [DSH adapter settings](adapters/kimi-muse-dsh/README.md#deepseek-harness-dsh) or import the same JSON where supported. |
| Doubao Work | Add the hosted endpoint or follow the [OpenAPI import guide](adapters/doubao-work/README.md) if your workspace supports authenticated JSON-RPC. |

Client features vary by version and workspace. For Codex, the equivalent installation command is `codex mcp add dotmax --url https://mcp.dotmax.net/mcp`. The installer preserves existing entries.

## Choose what to share

Sign in on the DOTMAX authorization page. OAuth 2.1 uses an authorization code with PKCE S256. Review the client name and grant only the permissions you need.

| Permission | Access |
| --- | --- |
| `health:read` | Read wellness trends and logs |
| `logs:write` | Create, update or delete supported records |
| `device:read` | View linked devices and their status |

Your assistant can receive data returned by authorized calls. Review your client's data practices before connecting. Keep credentials out of chats and configuration files. [Revoke access](https://mcp.dotmax.net/oauth/connections) at any time.

## Try a read-only request

> Show my hydration trend for the past week alongside my water logs. Point out days with missing records.

The server exposes two tools. `search` discovers operations and their required permissions. `invoke` runs a selected operation. Review the details before approving any change to your records.

## General wellness

DOTMAX is for general wellness only. Trends are informational and cannot diagnose, treat or prevent disease. Do not use them to change medication. Consult a qualified healthcare professional for medical advice.

[Privacy](https://dotmax.net/info/privacy/) · [MIT license](LICENSE)

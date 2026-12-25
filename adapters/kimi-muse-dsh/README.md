# Kimi, Muse and DeepSeek Harness

Use one of the following options. Each requires remote Streamable HTTP and browser-based OAuth with PKCE S256.

## Kimi Code CLI

```sh
kimi mcp add --transport http --auth oauth dotmax https://mcp.dotmax.net/mcp
```

Follow the sign-in prompt.

## Muse

If your version accepts an `mcpServers` file, import [mcp-client.json](mcp-client.json). Otherwise add a remote server named `dotmax` with URL `https://mcp.dotmax.net/mcp`, Streamable HTTP and OAuth.

## DeepSeek Harness (DSH)

Import [mcp-client.json](mcp-client.json) in builds with JSON import. For a native MCP adapter with a credential service, use this configuration and authorize the connection in the host.

```yaml
serverName: dotmax
transport: streamable-http
url: https://mcp.dotmax.net/mcp
oauth:
  credentialKey: mcp-client/dotmax
```

## Check the connection

After consent, verify that DOTMAX exposes `search` and `invoke`. Try “Find my DOTMAX water log tools without changing any records.” For clients supporting skills, install [dotmax-health](../../skills/dotmax-health/SKILL.md) under the same skill name.

# Doubao Work

Availability depends on your workspace and administrator settings.

- **Remote MCP** — Add `dotmax` using Streamable HTTP at `https://mcp.dotmax.net/mcp`. Select OAuth, sign in and approve the requested permissions.
- **OpenAPI import** — If your workspace supports authenticated JSON-RPC requests, import [openapi.json](../../openapi/openapi.json). The schema describes a single POST operation for `tools/call`. Your host must manage per-user OAuth 2.1 with PKCE S256 and authenticate each request. Use discovery at `https://mcp.dotmax.net/.well-known/oauth-authorization-server`. If dynamic registration is unavailable, arrange a registered client and matching callback URL with DOTMAX before connecting.

Importing the schema alone does not sign anyone in. If the host lacks these capabilities, use a compatible MCP client. Never put shared credentials into the schema.

Run the included search example. Check both the JSON-RPC error field and `result.isError` before using a response.

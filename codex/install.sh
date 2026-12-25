#!/bin/sh
set -eu
if ! command -v codex >/dev/null 2>&1; then
  echo 'Install Codex CLI, then run: codex mcp add dotmax --url https://mcp.dotmax.net/mcp' >&2
  exit 1
fi
if codex mcp get dotmax >/dev/null 2>&1; then
  echo 'Existing dotmax entry preserved. Check it with codex mcp get dotmax.'
else
  codex mcp add dotmax --url https://mcp.dotmax.net/mcp
fi
echo 'If needed, connect your account with codex mcp login dotmax'

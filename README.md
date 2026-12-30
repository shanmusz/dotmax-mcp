# DOTMAX MCP

[简体中文](README.zh-CN.md) · [DOTMAX G1](https://dotmax.net) · [Manage connections](https://mcp.dotmax.net/oauth/connections)

[DOTMAX G1](https://dotmax.net) mounts on the toilet rim and tracks protein metabolism (`UUNCr` / legacy `UREA`), fat burning (`KET`) and hydration (`HI`) trends at home. Connect your assistant to review these trends alongside food, water, weight and manual wellness logs, record an entry you approve, or check your device status.

## What's included (v0.9.1 · `2026.12.29.34t`)

- Read measurements with `health.profile.get` (health:read). Only with explicit user confirmation and `health:manage`, use `health.profile.update` for changed numeric heightCm, weightKg or waistCm, `health.goals.upsert` for an effective date range, `medication.plans.create` for an existing confirmed plan, or `diet.foods.custom.create` for a private food. Verify goals with `health.goals.get` using date. Reuse the same clientRecordId on plan retries. Never infer a category or dose. Search before retrying a custom food creation because it has no idempotency key.

- **Medication days**. Use `medication.logs.summary` with `health:read` and an inclusive date range of up to 367 days. It returns the number of unique taken days and the earliest taken date in that range.
- **Existing meal photos**. Use `diet.records.update` with the record `id` and uploaded `mediaIds`. Append is the default. Replace and clear require an explicit request. Both `health:read` and `logs:write` are required.
- **Urine trends**. `health.urine.trends` accepts a local date, an optional `timeZone` and day, week, month, quarter or year. All sources are included unless filtered.
- **34 wellness tools** via `search` and `invoke`: G1 daily summaries, urine snapshots, trends, reports and goals; diet catalog search/detail and meal logs; water, weight, medication and mood logs; connected device status; manual & external indicators (`indicators.manual.*`); and private photo uploads (`media.upload`).
- **Secure photo relay (`media.upload`)**: Privately uploads meal or weight journey photos (JPEG, PNG or WebP, up to 5 MiB) and returns only an opaque `mediaId`—never exposing storage paths, bucket names or credentials.
- **Nutrition catalog detail & full schema**: `diet.foods.detail` retrieves complete nutrition facts and `dataVersion`, while `diet.records.create` accepts structured `foodSnapshot` and `nutritionDetails` (fiber, sugar, sodium, GI/GL and nutrition source).
- **Imperial & metric units**: Native support for `weightLbs` / `weightKg` (`weight.records.create`) and `amountOz` / `amountMl` (`water.records.create`) with automatic server-side conversion and validation.
- **Dynamic bilingual authorization (`EN / 中文`)**: OAuth 2.1 consent and connection management pages automatically adapt to English and Simplified Chinese with an in-page language switcher.
- **Dynamic manual indicators & catalog self-healing**: `search` returns per-session `dynamicIndicators` and a `catalogVersion` fingerprint. Passing `catalogVersion` on `invoke` returns `409 CATALOG_OUTDATED` whenever schemas or indicators update, letting your assistant refresh via `search` automatically.

## Core urine indicators & `HI` color logging

| Code | Meaning | Value format / Unit | Notes |
| --- | --- | --- | --- |
| `UUNCr` | Protein metabolism (urine urea nitrogen-to-creatinine ratio) | Numeric, unitless | Primary protein metabolism code (legacy `UREA` remains temporarily compatible) |
| `KET` | Fat burning (urine ketones) | Numeric | Align shorthand `K` → `KET` |
| `HI` | Hydration (urine color) | `#RRGGBB` hex via `valueText` | Align shorthand `H` → `HI`; e.g. `#FDF4CC` (pale hydrated) or `#C8892A` (darker amber) |

When recording manual indicators via `indicators.manual.create`, provide at least one of `valueNum` (numeric) or `valueText` (text). For `HI` urine color entries, pass the `#RRGGBB` hex string in `valueText` (the same `valueText` field is also returned on trend points):

```json
{
  "indicatorCode": "HI",
  "valueText": "#FDF4CC",
  "sourceType": "MCP_AGENT",
  "localDate": "2026-12-28"
}
```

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

Sign in on the DOTMAX authorization page (supports **EN / 中文**). OAuth 2.1 uses an authorization code with PKCE S256. Review the client name and grant only the permissions you need.

| Permission | Access |
| --- | --- |
| `health:read` | Read wellness trends, nutrition catalog and logs |
| `health:manage` | Edit measurements and goals, create plans and custom foods |
| `logs:write` | Create, update or delete supported records and upload photos |
| `device:read` | View linked devices and their status |

Your assistant can receive data returned by authorized calls. Review your client's data practices before connecting. Keep credentials out of chats and configuration files. [Revoke access](https://mcp.dotmax.net/oauth/connections) at any time.

## Try a read-only request

> Show my hydration trend for the past week alongside my water logs. Point out days with missing records.

The server exposes two meta-tools. `search` discovers operations, schemas, `dynamicIndicators` and `catalogVersion`. `invoke` runs a selected operation. Review the details before approving any change to your records.

## General wellness

DOTMAX is for general wellness only. Trends are informational and cannot diagnose, treat or prevent disease. Do not use them to change medication. Consult a qualified healthcare professional for medical advice.

[Privacy](https://dotmax.net/info/privacy/) · [MIT license](LICENSE)

### Direct uploads from Codex

Local mode requires Python 3, Go 1.23+, access to the DOTMAX Go gateway source with `-local-photos`, and a DOTMAX app configuration. Run from the plugin root with your local paths.

```sh
python3 codex/local.py --source /path/to/mcp-server --config /path/to/production.local.json
```

The launcher reads `DOTMAX_AUTH_URL`, `DOTMAX_API_URL`, `DOTMAX_CLIENT_ID` and `DOTMAX_TENANT_ID`. Restart with `python3 codex/local.py`. In a second terminal run `codex mcp add dotmax-local --url http://127.0.0.1:18734/mcp` and sign in.

Place only photos approved for upload in `.local-dotmax/photos/`. Local clients with write access can upload images from this directory by filename. Call `media.upload` on `dotmax-local` with `{"purpose":"diet","filePath":"breakfast.jpg"}`. The local gateway obtains a signed form from Auth and sends up to 5 MiB directly to OSS. Use the same running instance to attach the returned `mediaId` to a record before restarting.

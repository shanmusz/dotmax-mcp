# DOTMAX MCP 中文安装指南

[English](README.md) · [DOTMAX 官网](https://dotmax.net) · [管理授权](https://mcp.dotmax.net/oauth/connections)

DOTMAX G1 帮你在家查看蛋白质代谢（`UUNCr`，过渡期兼容 `UREA`）、脂肪燃烧（`KET`）和水合状态（`HI`）趋势。连接后，可让助手对照饮食、饮水、体重和手填健康记录查看趋势，或在你确认后写入记录。

## 核心能力（v0.9.1 · `2026.12.29.34t`）

- 用 `health.profile.get` 读取身高、档案体重和腰围。用户确认并授予 `health:manage` 后，可用 `health.profile.update` 仅提交变更的体测值，用 `health.goals.upsert` 设置指定日期范围的目标，用 `medication.plans.create` 记录已有计划，用 `diet.foods.custom.create` 新增私人食物。计划重试需复用 clientRecordId，私人食物重试前先搜索查重。

- **用药天数**。使用 `health:read` 调用 `medication.logs.summary`，传入包含首尾、最多 367 天的区间，返回已用药天数和窗口内最早的已用药日期。
- **已有饮食记录的照片**。使用 `diet.records.update` 传入记录 `id` 和上传后的 `mediaIds`，默认追加，明确指定后可替换或清空。需要 `health:read` 和 `logs:write` 权限。
- **尿检趋势**。`health.urine.trends` 支持本地日期、可选时区 `timeZone` 和日、周、月、季度、年查询。默认包含全部来源。
- **34 项健康工具**：通过 `search` 发现、`invoke` 执行，覆盖 G1 每日摘要/尿检快照/趋势/周月报/目标、食物营养库搜索与详情、饮食/饮水/体重/用药/心情记录、设备状态、手填与外部指标（`indicators.manual.*`）以及隐私照片上传（`media.upload`）。
- **安全图片中转（`media.upload`）**：私密上传饮食或体重记录照片（支持 JPEG/PNG/WebP，最大 5 MiB），仅返回不透明的 `mediaId`，不暴露任何对象存储路径或凭证。
- **营养库详情与完整 Schema**：通过 `diet.foods.detail` 获取官方食物营养详情与 `dataVersion`，写入 `diet.records.create` 时支持完整的 `foodSnapshot` 与 `nutritionDetails`（膳食纤维、糖、钠、GI/GL 与来源标注）。
- **美制与公制单位**：`weight.records.create` 原生支持 `weightLbs` / `weightKg`，`water.records.create` 原生支持 `amountOz` / `amountMl`，由服务端自动换算并校验。
- **动态多语言授权页（EN / 中文）**：OAuth 2.1 授权与连接管理页面自动适配中英文，并支持页内实时切换。
- **动态开放指标与版本自愈**：`search` 返回当前会话可用的 `dynamicIndicators` 与 `catalogVersion` 指纹；`invoke` 携带 `catalogVersion` 时，如遇服务端工具或指标目录更新会返回 `409 CATALOG_OUTDATED`，助手将自动重拉 `search` 完成刷新。

## 核心尿检指标与 `HI` 尿液颜色录入

| 指标编码 | 含义 | 数值 / 单位 | 说明 |
| --- | --- | --- | --- |
| `UUNCr` | 蛋白质代谢（尿素氮肌酐比值） | 数值型，无单位 | 蛋白质代谢主编码（原 `UREA` 过渡兼容） |
| `KET` | 燃脂状态（尿酮体） | 数值型 | 简称 `K` 应映射至 `KET` |
| `HI` | 水合状态（尿液颜色） | 文本型 `#RRGGBB`（`valueText`） | 简称 `H` 应映射至 `HI`，如浅黄 `#FDF4CC`、偏深琥珀 `#C8892A` |

调用 `indicators.manual.create` 录入指标时，`valueNum`（数值型）与 `valueText`（文本型）至少填写一项；录入 `HI` 尿液颜色请使用 `valueText` 传入 `#RRGGBB` 色值（趋势查询接口也会在对应点位返回 `valueText`）：

```json
{
  "indicatorCode": "HI",
  "valueText": "#FDF4CC",
  "sourceType": "MCP_AGENT",
  "localDate": "2026-12-28"
}
```

## 选择客户端

远程地址为 `https://mcp.dotmax.net/mcp`，选择 Streamable HTTP 和 OAuth 2.1。需要本地文件时，下载仓库并在根目录执行命令。

- **Claude Code**　运行 `claude --plugin-dir .` 加载本次会话的插件，在 `/mcp` 中登录。
- **Cursor**　将 [.mcp.json](.mcp.json) 中的 `dotmax` 合并到 `.cursor/mcp.json` 的 `mcpServers`，启用并连接。
- **Codex**　运行 `./codex/install.sh`，按浏览器提示授权。若未自动打开登录流程，运行 `codex mcp login dotmax`。也可手动合并 [TOML 配置](codex/config.toml)。
- **Kimi Code CLI**　运行 `kimi mcp add --transport http --auth oauth dotmax https://mcp.dotmax.net/mcp`。
- **Muse / DeepSeek Harness**　支持导入时使用 [JSON 配置](adapters/kimi-muse-dsh/mcp-client.json)，其他版本参考[适配说明](adapters/kimi-muse-dsh/README.md)。
- **豆包工作版（Doubao Work）**　按工作区能力添加远程地址，或参考 [OpenAPI 导入指南](adapters/doubao-work/README.md)。导入后仍需用户授权。

## 授权与试用

在 DOTMAX 授权页（支持 **EN / 中文** 切换）核对客户端名称，按需勾选读取健康记录（`health:read`）、写入/删除记录与上传照片（`logs:write`）、管理档案与目标及新增计划和私人食物（`health:manage`）、读取设备状态（`device:read`）。授权采用 PKCE S256。助手能接收已授权的查询结果，请先了解客户端的数据处理方式。可随时[撤销连接](https://mcp.dotmax.net/oauth/connections)。

试着问「请对照过去七天的饮水记录，展示我的水合状态趋势，标出缺少记录的日期。」助手通过 `search` 查找工具与 `dynamicIndicators`，通过 `invoke` 执行操作。修改记录前请确认具体内容。

DOTMAX 仅供日常健康管理，趋势信息不能用于诊断、治疗、预防疾病或调整用药。医疗问题请咨询专业医务人员。

[隐私政策](https://dotmax.net/info/privacy/) · [MIT 许可](LICENSE)

### Codex 本地直传

本地模式需要 Python 3、Go 1.23+、支持 `-local-photos` 的 DOTMAX Go 源码和对应环境的 App 配置。首次在插件目录运行以下命令，路径指向本地的源码和配置文件。

```sh
python3 codex/local.py --source /path/to/mcp-server --config /path/to/production.local.json
```

配置读取 `DOTMAX_AUTH_URL`、`DOTMAX_API_URL`、`DOTMAX_CLIENT_ID` 和 `DOTMAX_TENANT_ID`。后续用 `python3 codex/local.py` 启动。另开终端执行 `codex mcp add dotmax-local --url http://127.0.0.1:18734/mcp` 并完成本地 OAuth 登录。

将选定的图片放入 `.local-dotmax/photos/`。在 dotmax-local 中调用 `media.upload`，例如 `{"purpose":"diet","filePath":"breakfast.jpg"}`。本机通过 Auth 获取临时签名并直接上传至 OSS，单张上限 5 MiB。使用同一运行实例返回的 mediaId 关联饮食或体重记录，重启会清除未绑定的 mediaId。仅将授权上传的文件放入该目录，本机持有写入授权的客户端可按文件名读取并上传其中的图片。

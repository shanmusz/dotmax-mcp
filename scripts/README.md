# Emma Brooks 60 天导入

需要 Python 3.9+、curl 和 Emma Portfolio 素材目录。先预览数据范围和请求样例。

```sh
python3 scripts/seed_emma.py --portfolio-dir "$PORTFOLIO_DIR" --anchor-date 2026-12-30 --dry-run
```

正式导入使用演示账号签发的 OAuth Bearer Token。导入需授予 `health:read`、`logs:write` 和 `health:manage`。网关必须是 v0.9.1。脚本通过 `search` 获取 v0.9.1 的实时业务工具 schema，并核对 34 项工具的 scope。首条写请求前，脚本构建整批待写参数并同时按本地和实时 schema 验证。新建记录和上传返回的 ID 先按已知类型、长度或取值边界验证样本，实际返回后再校验后续请求。`--verify-only` 只需 `health:read`。请通过环境变量提供短期令牌。

```sh
python3 scripts/seed_emma.py --portfolio-dir "$PORTFOLIO_DIR" --environment dev \
  --base-url "https://$DEV_MCP_HOST" --resolve "$DEV_MCP_HOST:443:$DEV_EDGE_IP" \
  --auth-url "$DEV_AUTH_URL"

python3 scripts/seed_emma.py --portfolio-dir "$PORTFOLIO_DIR" --environment dev \
  --endpoint "$DEV_MCP_ENDPOINT" --verify-only
```

`--base-url` 会追加 `/mcp`，`--endpoint` 接收完整路径。`--host` 可指定 HTTP Host。`--resolve` 按 `HOST:PORT:ADDRESS` 指定连接地址，并沿用 URL 中的主机名校验 TLS。dev 和 prod 的远程网关都要求 HTTPS。HTTP 仅允许直连 `127.0.0.1`、`localhost` 和 `[::1]`。开发公网边缘网关可设 `DEV_EDGE_IP=120.79.214.83`，同时在 HTTPS URL 中使用开发网关的域名。对应的环境变量为 `DOTMAX_MCP_ENDPOINT`、`DOTMAX_MCP_BASE_URL`、`DOTMAX_MCP_HOST`、`DOTMAX_MCP_RESOLVE`、`DOTMAX_MCP_TOKEN`，其中 `DOTMAX_MCP_DEV_*` 和 `DOTMAX_MCP_PROD_*` 优先于通用值。更换环境需要切换演示账号的令牌和网关配置。

导入和 `--verify-only` 均在发起任何 MCP 请求前，使用同一个 OAuth Bearer 请求同环境 Auth 的 `POST /oauth2/user-context`。Auth 必须返回 HTTP 200，且在顶层提供 `user_id`、`platform_id` 和 `email`。邮箱固定为 `dev@shanmu.ltd`，比较时忽略大小写和首尾空白。可用 `--expected-user-id` 和 `--expected-platform-id` 固定额外身份字段。缺少邮箱、身份不匹配或 Auth 调用失败会中止操作。

`--auth-url` 接收 Auth 基址或完整的 `/oauth2/user-context` URL。也可设置 `DOTMAX_MCP_DEV_AUTH_URL`、`DOTMAX_MCP_PROD_AUTH_URL` 或通用的 `DOTMAX_MCP_AUTH_URL`。均未配置时，脚本使用 MCP 同源下的 `/oauth2/user-context`。Auth 使用与 MCP 相同的远程 HTTPS 和回环规则。同源 HTTPS 使用已有的 `--resolve`，不同源的边缘转发可通过 `--auth-resolve HOST:PORT:ADDRESS` 明确配置。

使用同一个账号和锚点串行运行。中断后重跑同一命令，脚本会按 `clientRecordId` 回查已存在的记录，再按名称检查并复用私人食物。私人食物创建接口没有幂等键，并行运行可能创建重复食物。媒体 ID 按本次运行复用。若中断发生在上传完成与记录保存之间，续跑可能重新上传未绑定的照片。

导入末尾自动回查。JSON 汇总包含各记录族的匹配数、缺失和重复的 ID、核心字段不一致的记录及字段名、恰好一张餐食图或正面体态照的记录数、尿检快照及三项趋势点数、用药天数、给药计划状态、生效日、周日给药日（`frequencyConfig.weekday`）和记录归属，以及目标和档案校验。档案身高允许 `cm` 后缀，体重允许 `kg` 后缀，单位大小写不影响对账。列表接口只提供附件元数据，无法逐字节校验图片。核对不通过时返回退出码 1。记录按冻结数据的 ID 和核心字段逐条核对，包含餐次（接口字段 `dietPeriod`）、餐名、时间和营养值。区间总记录数另行显示。

```sh
python3 -B -m unittest discover -s scripts -v
```

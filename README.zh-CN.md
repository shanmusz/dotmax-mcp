# DOTMAX MCP 中文安装指南

[English](README.md) · [DOTMAX 官网](https://dotmax.net) · [管理授权](https://mcp.dotmax.net/oauth/connections)

DOTMAX G1 帮你在家查看蛋白质代谢（`UREA`）、脂肪燃烧（`KET`）和水合状态（`HI`）趋势。连接后，可让助手对照饮食、饮水记录查看趋势，或在你确认后写入记录。

## 选择客户端

远程地址为 `https://mcp.dotmax.net/mcp`，选择 Streamable HTTP 和 OAuth 2.1。需要本地文件时，下载仓库并在根目录执行命令。

- **Claude Code**　运行 `claude --plugin-dir .` 加载本次会话的插件，在 `/mcp` 中登录。
- **Cursor**　将 [.mcp.json](.mcp.json) 中的 `dotmax` 合并到 `.cursor/mcp.json` 的 `mcpServers`，启用并连接。
- **Codex**　运行 `./codex/install.sh`，按浏览器提示授权。若未自动打开登录流程，运行 `codex mcp login dotmax`。也可手动合并 [TOML 配置](codex/config.toml)。
- **Kimi Code CLI**　运行 `kimi mcp add --transport http --auth oauth dotmax https://mcp.dotmax.net/mcp`。
- **Muse / DeepSeek Harness**　支持导入时使用 [JSON 配置](adapters/kimi-muse-dsh/mcp-client.json)，其他版本参考[适配说明](adapters/kimi-muse-dsh/README.md)。
- **豆包工作版（Doubao Work）**　按工作区能力添加远程地址，或参考 [OpenAPI 导入指南](adapters/doubao-work/README.md)。导入后仍需用户授权。

## 授权与试用

在 DOTMAX 授权页核对客户端名称，按需勾选读取健康记录（`health:read`）、写入或删除记录（`logs:write`）、读取设备状态（`device:read`）。授权采用 PKCE S256。助手能接收已授权的查询结果，请先了解客户端的数据处理方式。可随时[撤销连接](https://mcp.dotmax.net/oauth/connections)。

试着问「请对照过去七天的饮水记录，展示我的水合状态趋势，标出缺少记录的日期。」助手通过 `search` 查找工具，通过 `invoke` 执行操作。修改记录前请确认具体内容。

DOTMAX 仅供日常健康管理，趋势信息不能用于诊断、治疗、预防疾病或调整用药。医疗问题请咨询专业医务人员。

[隐私政策](https://dotmax.net/info/privacy/) · [MIT 许可](LICENSE)

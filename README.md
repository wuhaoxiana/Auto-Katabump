## 🚀 katabump 多账号自动续期（GitHub Actions）

这是一个基于 GitHub Actions 的自动化脚本，用于定时登录并依次续期多个 [katabump](https://dashboard.katabump.com) 账号。

⚠️ 有cf盾,太垃圾的机房节点可能过不了，建议用稍微干净点的节点,[B2proxy住宅代理](https://www.b2proxy.com/signup?code=0F5133)

━━━━━━━━━━━━━━━━━━━━━━

### 🔐 Secrets 配置说明

| Secret 名称         | 是否必填 | 说明                                              |
|---------------------|----------|---------------------------------------------------|
| KATABUMP_ACCOUNTS  | ✅ 必填（或任选一种账号配置方式） | 多账号配置，推荐方式，见下方说明 |
| KATABUMP_EMAIL_1 / KATABUMP_PASSWORD_1 ... | ❌ 可选 | 编号账号，支持 `_1` ~ `_10` 共 10 组 |
| KATABUMP_EMAIL / KATABUMP_PASSWORD | ❌ 可选 | 旧版单账号配置，保持兼容 |
| NODE_LINK          | ❌ 可选  | 代理链接，如 vless:// vmess:// tuic:// hysteria2:// anytls:// socks5:// |
| TG_BOT_TOKEN       | ❌ 可选  | Telegram Bot Token（用于发送通知）                     |
| TG_CHAT_ID         | ❌ 可选  | Telegram Chat ID（接收通知的用户或群组 ID）              |
| ACCOUNT_DELAY      | ❌ 可选  | 账号之间的间隔秒数，默认 `3`（Workflow 变量，非 Secret） |

> 三种账号配置方式可同时使用，脚本会合并并按邮箱自动去重；至少要配置其中一种，否则不执行。

━━━━━━━━━━━━━━━━━━━━━━

### 👥 多账号配置方式

#### 方式一：KATABUMP_ACCOUNTS（推荐，账号数量不限）

在仓库 **Settings → Secrets and variables → Actions** 中新建 `KATABUMP_ACCOUNTS`（Secret 或 Variable 均可，优先读取 Secret；若要用行号筛选，建议存为逐行文本 Variable）。
支持两种写法：

**A. JSON 数组**（密码含逗号、冒号、换行时推荐）

```json
[
  {"email": "a@example.com", "password": "pass1"},
  {"email": "b@example.com", "password": "pass2"},
  {"email": "c@example.com", "password": "pass3"}
]
```

**B. 逐行文本**（每行 `email,password` 或 `email:password`，`#` 开头为注释）

```text
a@example.com,pass1
b@example.com,pass2
# c@example.com,pass3
```

#### 方式二：编号 Secrets（适合少量账号）

为每组账号分别创建 `KATABUMP_EMAIL_1` + `KATABUMP_PASSWORD_1`、`KATABUMP_EMAIL_2` + `KATABUMP_PASSWORD_2`，以此类推，最多 10 组。

#### 方式三：旧版单账号配置

沿用 `KATABUMP_EMAIL` + `KATABUMP_PASSWORD`，无需改动即可继续运行。

━━━━━━━━━━━━━━━━━━━━━━

━━━━━━━━━━━━━━━━━━━━━━

### ⏰ 定时运行与手动触发

- **定时触发**：cron 为 `50 0 * * *`（每天 UTC 00:50 / 北京时间 08:50），并带有日期检查：从 `START="2026-07-27"` 起每隔 4 天真正执行一次，其余日期自动跳过（可在 `.github/workflows/renew.yml` 中修改 `START`、间隔天数或 cron）。
- **手动触发**：进入 Actions → `Auto-renew-katabump` → Run workflow，跳过日期检查直接运行；可在 `accounts` 输入框填写要续期的账号序号，例如 `1,3`、`2-4`、`1,3-5`，留空则续期全部账号。
- **行号规则**：序号从 `1` 开始，按账号加载顺序计算（即 `KATABUMP_ACCOUNTS` 中有效账号行的顺序，空行和 `#` 注释行不计入；随后是编号 Secrets、旧版单账号）。手动筛选时通知会标注 `[行号 2]` 以便对应 Variables 内容。

### 📩 通知与运行机制

- 每个账号使用**独立的浏览器会话**依次执行，单个账号失败不会中断后续账号。
- Telegram 通知会标注账号序号与脱敏邮箱，例如 `[2/3] ab****cd@example.com`（手动筛选时为 `[行号 2] ab****cd@example.com`）。
- 全部账号处理完成后，会额外推送一条**汇总通知**（成功 / 未到续期时间 / 失败数量及各账号明细）。
- 失败截图按账号编号命名（`acc1_login_failed.png` 等），避免相互覆盖。
- 账号较多时，可在 `.github/workflows/renew.yml` 中调大 `timeout-minutes`（当前为 90 分钟）。

### 代理格式（确认在v2rayN里使用正常的节点）

`NODE_LINK` 支持以下任意一种代理协议的完整分享链接（不配置则直连）：

- **VLESS**：`vless://uuid@server:port?security=reality&sni=...&type=ws&...`
- **VMess**：`vmess://base64encoded...`
- **Trojan**：`trojan://password@server:port?sni=...&type=ws&...`
- **tuic**：`tuic://uuid:password@server:port...`
- **anytls**：`anytls://uuid@server:port...`
- **hysteria2**：`hysteria2://base64@server:port...`
- **SOCKS5**：`socks5://user:pass@server:port` 或 `socks://user:pass@server:port`

### 注意事项
- 尽量添加一个干净的节点，以免过不了cf盾
- cron时间根据自己的服务到期时间的前一天来修改
- 多账号共用同一代理出口，若某账号触发风控，可调大 `ACCOUNT_DELAY` 间隔

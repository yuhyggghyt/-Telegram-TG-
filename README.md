# Telegram 群关键词监听系统

多账号同时监听 Telegram 群组消息，按关键词规则命中后自动归档、通知和转发，自带 Web 管理面板。

## 功能特性
## [tg](https://t.me/gsosos)  [tg：#@gsosos]
- **多账号监听**：支持添加多个 Telegram 账户同时在线监听，互不干扰。
- **群组管理**：一键拉取账户所在全部群组，按群组单独启用 / 禁用监听。
- **关键词规则**：
  - 批量添加，统一使用 `关键词=` 前缀，前缀后支持换行、逗号、顿号、空格、分号分隔。
  - 支持三种匹配方式：包含（contains）、精确（exact）、正则（regex）。
  - 每条规则可配置命中后的自动回复内容。
- **消息处理**：
  - 实时事件监听 + 按群增量补收，解决会话更新过期导致的漏消息。
  - 自动过滤频道、机器人发送的消息，不入库、不转发、不通知。
  - 按「群 ID + 消息 ID」去重，同一消息只处理一次；多账号监听同一群不会重复推送。
- **多种通知方式**（可单独开关）：
  - **Bot 通知**：富文本格式，包含时间、内容、命中关键词、原文链接、发送者链接。
  - **账号提及通知**：由监听账号发出真实 `@提及`，对方未设用户名也能点进资料页（可开关）。
  - **转发**：命中消息转发到指定目标，支持 `me`、`@用户名`、`t.me/xxx` 链接、`-100` 群 ID。
  - **Webhook 推送**：自定义 HTTP 回调地址。
- **自动回复**：支持冷却间隔与每日回复上限，防止刷屏被限流。
- **Bot 远程控制**：配置 Bot 后可通过命令菜单远程管理，支持 Webhook 注册 / 轮询两种模式。
- **代理池**：支持 socks5 / http 代理，可单独测试连通性。
- **数据看板与归档**：实时统计、消息检索、CSV 导出（最多 10 万条）。
- **系统诊断**：一键检测数据库、Telegram 会话、网络、代理、Bot 配置、磁盘空间。
- **登录保护**：首次使用需设置管理员账号，所有 API 均需登录后访问。

## 技术栈

| 层级 | 技术 |
|------|------|
| 语言 | Python 3.13 |
| Telegram 客户端 | Telethon（MTProto） |
| Web 后端 | Flask 3 |
| 数据库 | SQLite（`data/app.db`） |
| 前端 | 原生 HTML / CSS / JavaScript |

## 项目结构

```
telegragejianting/
├── app.py                  # Flask 入口：页面路由与全部 Web API
├── run.bat                 # Windows 一键启动
├── requirements.txt        # 依赖清单
├── data/
│   └── app.db              # SQLite 数据库（首次运行自动创建）
├── core/
│   ├── __init__.py
│   ├── db.py               # 数据库访问层（表结构、增删改查）
│   ├── tg_service.py       # Telegram 监听、匹配、通知、转发核心逻辑
│   └── bot_control.py      # Bot 轮询与远程命令处理
├── templates/
│   └── index.html          # Web 管理面板页面
└── static/
    ├── app.js              # 前端交互逻辑
    └── style.css           # 面板样式
```

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 启动服务

**Windows：**

```bat
run.bat
```

**Linux / macOS：**

```bash
python app.py
```

默认监听 `http://127.0.0.1:5678`，可通过环境变量 `PORT` 修改端口：

```bash
PORT=8080 python app.py
```

### 3. 首次配置

1. 浏览器打开 `http://127.0.0.1:5678`，按提示设置管理员账号与密码。
2. 进入「账户管理」，添加 Telegram 账户，输入手机号（含国家码，如 `+8613800000000`），填写验证码与两步验证密码完成登录。
3. 点击「同步群组」，拉取该账户所在的全部群组，并启用需要监听的群。
4. 进入「关键词规则」，添加关键词（批量用 `关键词=关键词1,关键词2` 格式）。
5. 进入「Bot 通知与转发」，配置 Bot Token 和接收 Chat ID，或设置转发目标 / Webhook。
6. 命中消息会实时出现在「消息归档」，并按配置发送通知。

> 提示：`api_id` / `api_hash` 留空时使用内置参数即可免配置登录；建议在 [my.telegram.org](https://my.telegram.org) 创建自己的应用并填写，修改后需重新登录生效。

## 通知目标格式

| 填写内容 | 行为 |
|----------|------|
| 数字用户 ID（如 `9073040346`） | 发送私聊通知（Bot 需与该用户有过交互才能解析） |
| 负号开头的群 / 频道 ID（如 `-1001234567890`） | 直接转发到对应群 / 频道 |
| `@群用户名` 或 `https://t.me/xxx` | 自动解析为公开群 / 频道 |
| `me` | 转发到监听账号的收藏夹（Saved Messages） |

> 使用前提：Bot 需提前加入目标群并拥有对应权限；若配置为群通知，所有群成员均可看到命中内容。

## 数据库表

| 表名 | 说明 |
|------|------|
| `settings` | 全局配置项（KV 存储） |
| `accounts` | Telegram 账户与会话信息 |
| `groups` | 群组列表及启用状态 |
| `keywords` | 关键词规则与自动回复 |
| `messages` | 命中消息归档 |
| `proxies` | 代理池配置 |
| `seen_messages` | 已处理消息去重（主键：群 ID + 消息 ID） |

## 主要配置项

| 配置项 | 说明 |
|--------|------|
| `api_id` / `api_hash` | Telegram 应用参数，留空使用内置 |
| `account_role` | 账号角色：`monitor`（仅监听）/ `service` / `both` |
| `forward_enabled` / `forward_target` | 是否启用转发及转发目标 |
| `notify_telegram` | 是否启用 Telegram 通知 |
| `account_mention_enabled` / `account_mention_target` | 是否启用账号提及通知及目标 |
| `notify_webhook` | Webhook 回调地址 |
| `bot_token` / `bot_chat_id` | Bot 通知凭证与接收方 |
| `bot_control_enabled` / `bot_admin_chat_id` | Bot 远程控制开关与管理员 |
| `auto_reply_enabled` / `auto_reply_cooldown` / `auto_reply_daily_limit` | 自动回复开关、冷却间隔、每日上限 |

## 注意事项

- 受内容保护的群无法转发消息（Telegram 限制），Bot 通知与账号提及不受影响。
- 没有公开用户名的发送者，Bot 通知中仅显示纯文本 ID；开启「账号提及通知」后可点进资料页。
- 消息原文链接（`t.me/c/...`）要求查看通知的账号是该群成员，否则无法打开。
- 建议使用宝塔 / Supervisor / systemd 等守护进程运行，避免进程意外退出。

## 依赖

```
telethon>=1.36
flask>=3.0
```

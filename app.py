import atexit
import csv
import io
import os
import secrets
import shutil
import socket
from pathlib import Path

from flask import Flask, Response, jsonify, render_template, request, session
from werkzeug.security import check_password_hash, generate_password_hash

from core.bot_control import BotController
from core.db import Database
from core.tg_service import TGManager

BASE_DIR = Path(__file__).resolve().parent

db = Database()
manager = TGManager(db)
atexit.register(manager.shutdown)

bot = BotController(db, manager)
bot.ensure_polling()

app = Flask(__name__)
app.json.ensure_ascii = False


def _ensure_secret_key():
    key = db.get_setting("app_secret_key")
    if not key:
        key = secrets.token_hex(32)
        db.set_setting("app_secret_key", key)
    return key


app.secret_key = _ensure_secret_key()

SETTING_KEYS = (
    "api_id",
    "api_hash",
    "account_role",
    "forward_enabled",
    "forward_target",
    "notify_telegram",
    "account_mention_enabled",
    "account_mention_target",
    "notify_webhook",
    "bot_token",
    "bot_chat_id",
    "bot_control_enabled",
    "bot_admin_chat_id",
    "bot_webhook_url",
    "auto_reply_enabled",
    "auto_reply_cooldown",
    "auto_reply_daily_limit",
)

PUBLIC_AUTH_PATHS = ("/api/auth/status", "/api/auth/setup", "/api/auth/login")


def ok(**kwargs):
    return jsonify({"ok": True, **kwargs})


def fail(error, code=400):
    return jsonify({"ok": False, "error": str(error)}), code


def _app_configured():
    return bool(db.get_setting("app_username") and db.get_setting("app_password_hash"))


@app.before_request
def _guard_api():
    path = request.path
    if not path.startswith("/api/") or path in PUBLIC_AUTH_PATHS:
        return None
    if not _app_configured():
        return fail("请先设置登录账户", 401)
    if not session.get("user"):
        return fail("未登录，请先登录软件", 401)
    return None


@app.get("/")
def index():
    return render_template("index.html")


# ---------------- 软件账号 ----------------
@app.get("/api/auth/status")
def api_auth_status():
    return ok(
        configured=_app_configured(),
        logged_in=bool(session.get("user")),
        username=db.get_setting("app_username", ""),
    )


@app.post("/api/auth/setup")
def api_auth_setup():
    if _app_configured():
        return fail("账户已设置，请直接登录")
    data = request.get_json(silent=True) or {}
    username = str(data.get("username") or "").strip()
    password = str(data.get("password") or "")
    if len(username) < 2:
        return fail("账号至少 2 个字符")
    if len(password) < 4:
        return fail("密码至少 4 位")
    db.set_setting("app_username", username)
    db.set_setting("app_password_hash", generate_password_hash(password))
    session["user"] = username
    return ok(username=username)


@app.post("/api/auth/login")
def api_auth_login():
    if not _app_configured():
        return fail("请先设置登录账户")
    data = request.get_json(silent=True) or {}
    username = str(data.get("username") or "").strip()
    password = str(data.get("password") or "")
    stored_user = db.get_setting("app_username", "")
    stored_hash = db.get_setting("app_password_hash", "")
    if username != stored_user or not check_password_hash(stored_hash, password):
        return fail("账号或密码错误", 403)
    session["user"] = username
    return ok(username=username)


@app.post("/api/auth/logout")
def api_auth_logout():
    session.clear()
    return ok()


@app.post("/api/auth/password")
def api_change_password():
    data = request.get_json(silent=True) or {}
    old_password = str(data.get("old_password") or "")
    new_password = str(data.get("new_password") or "")
    stored_hash = db.get_setting("app_password_hash", "")
    if not check_password_hash(stored_hash, old_password):
        return fail("原密码错误", 403)
    if len(new_password) < 4:
        return fail("新密码至少 4 位")
    db.set_setting("app_password_hash", generate_password_hash(new_password))
    return ok()


# ---------------- Telegram 状态 / 账户 ----------------
@app.get("/api/status")
def api_status():
    accounts = manager.accounts()
    return ok(
        authorized=manager.state == "authorized",
        state=manager.state,
        error=manager.error,
        phone=manager.phone,
        accounts=accounts,
        custom_api=manager.using_custom_api(),
        role=db.get_setting("account_role", "monitor") or "monitor",
        proxy_active=manager.proxy_active(),
    )


@app.get("/api/accounts")
def api_accounts():
    return ok(accounts=manager.accounts())


@app.post("/api/accounts/send_code")
def api_accounts_send_code():
    data = request.get_json(silent=True) or {}
    phone = str(data.get("phone") or "").strip()
    if not phone:
        return fail("请输入手机号（含国家码，如 +8613800000000）")
    try:
        account_id, state = manager.add_and_send_code(
            phone, data.get("api_id"), data.get("api_hash")
        )
    except Exception as exc:
        return fail(exc)
    return ok(account_id=account_id, state=state, accounts=manager.accounts())


@app.post("/api/accounts/<int:account_id>/code")
def api_accounts_code(account_id):
    data = request.get_json(silent=True) or {}
    code = str(data.get("code") or "").strip()
    if not code:
        return fail("请输入验证码")
    try:
        state = manager.sign_code(account_id, code)
    except Exception as exc:
        return fail(exc)
    return ok(state=state, accounts=manager.accounts())


@app.post("/api/accounts/<int:account_id>/password")
def api_accounts_password(account_id):
    data = request.get_json(silent=True) or {}
    password = str(data.get("password") or "")
    if not password:
        return fail("请输入两步验证密码")
    try:
        state = manager.sign_password(account_id, password)
    except Exception as exc:
        return fail(exc)
    return ok(state=state, accounts=manager.accounts())


@app.post("/api/accounts/<int:account_id>/logout")
def api_accounts_logout(account_id):
    try:
        manager.logout(account_id)
    except Exception as exc:
        return fail(exc)
    return ok(accounts=manager.accounts())


@app.post("/api/accounts/<int:account_id>/toggle")
def api_accounts_toggle(account_id):
    data = request.get_json(silent=True) or {}
    try:
        manager.set_enabled(account_id, bool(data.get("enabled")))
    except Exception as exc:
        return fail(exc)
    return ok(accounts=manager.accounts())


@app.delete("/api/accounts/<int:account_id>")
def api_accounts_delete(account_id):
    try:
        manager.remove(account_id)
    except Exception as exc:
        return fail(exc)
    return ok(accounts=manager.accounts())


@app.post("/api/accounts/<int:account_id>/sync_groups")
def api_accounts_sync_groups(account_id):
    try:
        groups = manager.sync_groups(account_id)
    except Exception as exc:
        return fail(exc)
    return ok(groups=groups, accounts=manager.accounts())


# ---------------- 旧版单账号登录接口（转调第一个账户） ----------------
def _first_account():
    accounts = db.list_accounts()
    return accounts[0] if accounts else None


@app.post("/api/login/send_code")
def api_send_code():
    data = request.get_json(silent=True) or {}
    phone = str(data.get("phone") or "").strip()
    if not phone:
        return fail("请输入手机号（含国家码，如 +8613800000000）")
    try:
        account = _first_account()
        if account:
            state = manager.send_code(
                account["id"], phone, data.get("api_id"), data.get("api_hash")
            )
            account_id = account["id"]
        else:
            account_id, state = manager.add_and_send_code(
                phone, data.get("api_id"), data.get("api_hash")
            )
    except Exception as exc:
        return fail(exc)
    return ok(state=state, account_id=account_id)


@app.post("/api/login/code")
def api_login_code():
    data = request.get_json(silent=True) or {}
    code = str(data.get("code") or "").strip()
    if not code:
        return fail("请输入验证码")
    account = _first_account()
    if not account:
        return fail("尚未添加 Telegram 账户，请先在「账户管理」添加账户")
    try:
        state = manager.sign_code(account["id"], code)
    except Exception as exc:
        return fail(exc)
    return ok(state=state)


@app.post("/api/login/password")
def api_login_password():
    data = request.get_json(silent=True) or {}
    password = str(data.get("password") or "")
    if not password:
        return fail("请输入两步验证密码")
    account = _first_account()
    if not account:
        return fail("尚未添加 Telegram 账户，请先在「账户管理」添加账户")
    try:
        manager.sign_password(account["id"], password)
    except Exception as exc:
        return fail(exc)
    return ok(state=manager.state)


@app.post("/api/logout")
def api_logout():
    account = _first_account()
    if not account:
        return ok()
    try:
        manager.logout(account["id"])
    except Exception as exc:
        return fail(exc)
    return ok()


# ---------------- 数据看板 ----------------
@app.get("/api/dashboard")
def api_dashboard():
    data = db.dashboard()
    stats = data["stats"]
    role = db.get_setting("account_role", "monitor") or "monitor"
    accounts = manager.accounts()
    active = [
        a for a in accounts if a.get("enabled") and a.get("state") == "authorized"
    ]
    stats["monitor_accounts"] = len(active)
    stats["service_accounts"] = len(active) if role in ("service", "both") else 0
    stats["failed_accounts"] = sum(
        1 for a in accounts if a.get("error") or a.get("state") == "error"
    )
    stats["bot_enabled"] = (
        1 if (db.get_setting("bot_token") and db.get_setting("bot_chat_id")) else 0
    )
    stats["bot_total"] = 1
    stats["proxy_count"] = len(db.list_proxies())
    data["recent"] = db.list_messages(limit=5)
    counts = db.message_counts_by_account()
    data["account_capture"] = [
        {
            "name": a.get("title") or a.get("phone") or ("账户 %d" % a["id"]),
            "count": counts.get(a["id"], 0),
        }
        for a in accounts
    ]
    return ok(data=data)


# ---------------- 群组 ----------------
@app.get("/api/groups")
def api_groups():
    account_id = request.args.get("account_id", type=int)
    return ok(groups=db.list_groups(account_id))


@app.post("/api/groups/sync")
def api_sync_groups():
    data = request.get_json(silent=True) or {}
    account_id = data.get("account_id")
    try:
        if account_id not in (None, ""):
            groups = manager.sync_groups(int(account_id))
            return ok(groups=groups, accounts=manager.accounts())
        target_accounts = [
            a for a in manager.accounts() if a.get("enabled") and a.get("state") == "authorized"
        ]
        if not target_accounts:
            return fail("没有已登录的 Telegram 账户，请先在「账户管理」添加并登录")
        errors = []
        for account in target_accounts:
            try:
                manager.sync_groups(account["id"])
            except Exception as exc:
                errors.append("%s：%s" % (account.get("phone") or account["id"], exc))
    except Exception as exc:
        return fail(exc)
    groups = db.list_groups()
    if not groups and errors:
        return fail("；".join(errors))
    return ok(groups=groups, errors=errors, accounts=manager.accounts())


@app.post("/api/groups/toggle")
def api_toggle_group():
    data = request.get_json(silent=True) or {}
    try:
        tg_id = int(data.get("tg_id"))
    except (TypeError, ValueError):
        return fail("参数错误")
    account_id = data.get("account_id")
    if account_id not in (None, ""):
        try:
            account_id = int(account_id)
        except (TypeError, ValueError):
            return fail("参数错误")
    else:
        account_id = None
    db.set_group_enabled(tg_id, bool(data.get("enabled")), account_id)
    return ok()


# ---------------- 关键词规则 ----------------
@app.get("/api/keywords")
def api_keywords():
    return ok(keywords=db.list_keywords())


@app.post("/api/keywords")
def api_add_keyword():
    data = request.get_json(silent=True) or {}
    word = str(data.get("word") or "").strip()
    match_type = str(data.get("match_type") or "contains")
    reply_text = str(data.get("reply_text") or "").strip()
    if not word:
        return fail("关键词不能为空")
    if len(word) > 200:
        return fail("关键词不能超过 200 个字符")
    if match_type not in ("contains", "exact", "regex"):
        return fail("匹配方式不正确")
    if match_type == "regex":
        import re

        try:
            re.compile(word)
        except re.error as exc:
            return fail("正则表达式无效：" + str(exc))
    if not db.add_keyword(word, match_type, reply_text):
        return fail("该关键词已存在")
    return ok(keywords=db.list_keywords())


@app.post("/api/keywords/<int:kid>/update")
def api_update_keyword(kid):
    data = request.get_json(silent=True) or {}
    match_type = data.get("match_type")
    if match_type is not None and match_type not in ("contains", "exact", "regex"):
        return fail("匹配方式不正确")
    word = data.get("word")
    if word is not None:
        word = str(word).strip()
        if not word:
            return fail("关键词不能为空")
    db.update_keyword(
        kid,
        word=word,
        match_type=match_type,
        reply_text=data.get("reply_text"),
        enabled=data.get("enabled"),
    )
    return ok(keywords=db.list_keywords())


@app.delete("/api/keywords/<int:kid>")
def api_delete_keyword(kid):
    db.delete_keyword(kid)
    return ok(keywords=db.list_keywords())


@app.post("/api/keywords/<int:kid>/toggle")
def api_toggle_keyword(kid):
    data = request.get_json(silent=True) or {}
    db.toggle_keyword(kid, bool(data.get("enabled")))
    return ok(keywords=db.list_keywords())


# ---------------- 消息归档 ----------------
@app.get("/api/messages")
def api_messages():
    q = (request.args.get("q") or "").strip()
    chat_id = request.args.get("chat_id", type=int)
    after_id = request.args.get("after_id", type=int)
    limit = request.args.get("limit", default=200, type=int)
    limit = max(1, min(limit, 500))
    rows = db.list_messages(q=q or None, chat_id=chat_id, after_id=after_id, limit=limit)
    return ok(messages=rows)


@app.get("/api/messages/export")
def api_export_messages():
    q = (request.args.get("q") or "").strip()
    chat_id = request.args.get("chat_id", type=int)
    rows = db.list_messages(q=q or None, chat_id=chat_id, limit=100000)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["时间", "群组", "发送者", "用户名", "发送者ID", "命中关键词", "内容", "已转发", "已回复", "Bot通知"])
    for m in rows:
        writer.writerow(
            [
                m.get("msg_date") or "",
                m.get("group_title") or "",
                m.get("sender_name") or "",
                m.get("sender_username") or "",
                m.get("sender_id") or "",
                "、".join(m.get("matched") or []),
                m.get("text") or "",
                "是" if m.get("forwarded") else "否",
                "是" if m.get("replied") else "否",
                "是" if m.get("bot_notified") else "否",
            ]
        )
    content = "\ufeff" + buf.getvalue()
    return Response(
        content,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=message_archive.csv"},
    )


@app.delete("/api/messages")
def api_clear_messages():
    db.clear_messages()
    return ok()


@app.get("/api/stats")
def api_stats():
    return ok(stats=db.stats())


# ---------------- 设置 ----------------
@app.get("/api/settings")
def api_get_settings():
    return ok(settings={key: (db.get_setting(key, "") or "") for key in SETTING_KEYS})


@app.post("/api/settings")
def api_save_settings():
    data = request.get_json(silent=True) or {}
    if "api_id" in data or "api_hash" in data:
        api_id = str(data.get("api_id") or "").strip()
        api_hash = str(data.get("api_hash") or "").strip()
        if bool(api_id) != bool(api_hash):
            return fail("api_id 与 api_hash 需要同时填写，或同时留空使用内置参数")
        if api_id and not api_id.isdigit():
            return fail("api_id 必须是数字")
        db.set_setting("api_id", api_id)
        db.set_setting("api_hash", api_hash)
    for key in ("forward_enabled", "notify_telegram", "auto_reply_enabled", "bot_control_enabled", "account_mention_enabled"):
        if key in data:
            db.set_setting(key, "1" if data.get(key) else "0")
    for key in ("forward_target", "notify_webhook", "bot_token", "bot_chat_id", "bot_webhook_url", "account_mention_target"):
        if key in data:
            db.set_setting(key, str(data.get(key) or "").strip())
    if "account_role" in data:
        role = str(data.get("account_role") or "monitor")
        if role not in ("monitor", "service", "both"):
            return fail("账号角色不正确")
        db.set_setting("account_role", role)
    if "auto_reply_cooldown" in data:
        try:
            cooldown = max(0, int(data.get("auto_reply_cooldown") or 0))
        except (TypeError, ValueError):
            return fail("自动回复间隔必须是数字")
        db.set_setting("auto_reply_cooldown", cooldown)
    if "auto_reply_daily_limit" in data:
        try:
            limit = max(0, int(data.get("auto_reply_daily_limit") or 0))
        except (TypeError, ValueError):
            return fail("每日回复上限必须是数字")
        db.set_setting("auto_reply_daily_limit", limit)
    webhook = (db.get_setting("notify_webhook", "") or "").strip()
    if webhook and not (webhook.startswith("http://") or webhook.startswith("https://")):
        return fail("Webhook 地址必须以 http:// 或 https:// 开头")
    bot.ensure_polling()
    return ok(settings={key: (db.get_setting(key, "") or "") for key in SETTING_KEYS})


@app.post("/api/bot/test")
def api_bot_test():
    data = request.get_json(silent=True) or {}
    token = str(data.get("token") or "").strip()
    chat_id = str(data.get("chat_id") or "").strip()
    if not token or not chat_id:
        return fail("请先填写 Bot Token 和 Chat ID")
    ok_flag, detail = manager.test_bot(token, chat_id)
    if not ok_flag:
        return fail("发送失败：" + (detail or "未知错误"))
    return ok()


@app.post("/api/webhook/test")
def api_webhook_test():
    data = request.get_json(silent=True) or {}
    url = str(data.get("url") or "").strip()
    if not url.startswith("http://") and not url.startswith("https://"):
        return fail("Webhook 地址必须以 http:// 或 https:// 开头")
    delivered = manager._post_webhook(
        url,
        {"event": "test", "text": "TG 关键词监听 Webhook 测试消息"},
    )
    if not delivered:
        return fail("Webhook 请求失败，请检查地址或网络")
    return ok()


# ---------------- Telegram 入站 Webhook（不受登录保护，用密钥校验） ----------------
@app.post("/telegram/webhook")
def api_telegram_webhook():
    """Telegram Bot 推送的命令更新入口。"""
    expected = bot._secret()  # noqa: SLF001
    provided = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not expected or provided != expected:
        return fail("密钥校验失败", 403)
    update = request.get_json(silent=True)
    if not isinstance(update, dict):
        return fail("无效请求", 400)
    bot.handle_update(update)
    return ok()


# ---------------- Bot 远程控制 ----------------
@app.post("/api/bot/webhook/register")
def api_register_webhook():
    data = request.get_json(silent=True) or {}
    url = str(data.get("url") or "").strip()
    if not url:
        return fail("请填写 Webhook 公网地址")
    if not (url.startswith("https://") or url.startswith("http://")):
        return fail("Webhook 地址必须以 http:// 或 https:// 开头")
    if not (db.get_setting("bot_token", "") or "").strip():
        return fail("请先在「Bot 通知」中填写并保存 Bot Token")
    ok_flag, detail = bot.set_webhook(url)
    if not ok_flag:
        return fail("注册失败：" + (detail or "未知错误"))
    db.set_setting("bot_webhook_url", url)
    bot.ensure_polling()
    return ok(detail=detail)


@app.post("/api/bot/webhook/delete")
def api_delete_webhook():
    ok_flag, detail = bot.delete_webhook()
    if not ok_flag:
        return fail("删除失败：" + (detail or "未知错误"))
    db.set_setting("bot_webhook_url", "")
    bot.ensure_polling()
    return ok(detail=detail)


@app.get("/api/bot/webhook/info")
def api_webhook_info():
    ok_flag, result, detail = bot.webhook_info()
    return ok(ok=ok_flag, info=result, detail=detail, local=bot._webhook_url())  # noqa: SLF001


@app.post("/api/bot/menu")
def api_bot_menu():
    ok_flag, detail = bot.send_menu_to_admin()
    if not ok_flag:
        return fail(detail)
    return ok(detail=detail)


@app.post("/api/bot/admin/clear")
def api_bot_admin_clear():
    db.set_setting("bot_admin_chat_id", "")
    bot.ensure_polling()
    return ok()


# ---------------- 代理池 ----------------
@app.get("/api/proxies")
def api_proxies():
    return ok(proxies=db.list_proxies(), active=manager.proxy_active())


@app.post("/api/proxies")
def api_add_proxy():
    data = request.get_json(silent=True) or {}
    proxy_type = str(data.get("type") or "socks5")
    host = str(data.get("host") or "").strip()
    try:
        port = int(data.get("port"))
    except (TypeError, ValueError):
        return fail("端口必须是数字")
    if proxy_type not in ("socks5", "http"):
        return fail("代理类型仅支持 socks5 或 http")
    if not host or not (0 < port < 65536):
        return fail("请填写有效的代理地址和端口")
    db.add_proxy(
        proxy_type,
        host,
        port,
        str(data.get("username") or "").strip(),
        str(data.get("password") or ""),
    )
    return ok(proxies=db.list_proxies())


@app.post("/api/proxies/<int:pid>/toggle")
def api_toggle_proxy(pid):
    data = request.get_json(silent=True) or {}
    db.toggle_proxy(pid, bool(data.get("enabled")))
    return ok(proxies=db.list_proxies())


@app.delete("/api/proxies/<int:pid>")
def api_delete_proxy(pid):
    db.delete_proxy(pid)
    return ok(proxies=db.list_proxies())


@app.post("/api/proxies/<int:pid>/test")
def api_test_proxy(pid):
    target = None
    for p in db.list_proxies():
        if p["id"] == pid:
            target = p
            break
    if target is None:
        return fail("代理不存在")
    ok_flag, detail = manager.test_proxy(target)
    return ok(reachable=ok_flag, detail=detail)


# ---------------- 诊断 / 系统 ----------------
@app.get("/api/diagnostics")
def api_diagnostics():
    checks = []

    def run(name, fn):
        try:
            passed, detail = fn()
        except Exception as exc:
            passed, detail = False, str(exc)
        checks.append({"name": name, "ok": bool(passed), "detail": detail})

    def db_check():
        s = db.stats()
        return True, "正常，共 %d 条命中记录" % s["total"]

    def session_check():
        if manager.state == "authorized":
            return True, "Telegram 已登录"
        sessions = list((BASE_DIR / "data").glob("*.session"))
        sessions += list((BASE_DIR / "data" / "sessions").glob("*.session"))
        if sessions:
            return True, "存在 %d 个会话文件，当前未连接" % len(sessions)
        return False, "尚未登录 Telegram"

    def net_check():
        with socket.create_connection(("149.154.167.51", 443), timeout=4):
            pass
        return True, "可连接 Telegram 服务器"

    def proxy_check():
        p = db.enabled_proxy()
        if not p:
            return True, "未启用代理"
        passed, detail = manager.test_proxy(p)
        return passed, "%s://%s:%s %s" % (p["type"], p["host"], p["port"], detail)

    def bot_check():
        token = (db.get_setting("bot_token", "") or "").strip()
        if not token:
            return True, "未配置 Bot"
        return True, "已配置 Bot Token"

    def disk_check():
        usage = shutil.disk_usage(str(BASE_DIR))
        free_gb = usage.free / (1024 ** 3)
        return free_gb > 1, "剩余 %.1f GB" % free_gb

    run("数据库", db_check)
    run("Telegram 会话", session_check)
    run("Telegram 网络", net_check)
    run("代理连接", proxy_check)
    run("Bot 配置", bot_check)
    run("磁盘空间", disk_check)
    return ok(checks=checks)


@app.get("/api/system")
def api_system():
    db_size = os.path.getsize(db.path) if os.path.exists(db.path) else 0
    return ok(
        version="1.0.0",
        data_dir=str(BASE_DIR / "data"),
        db_size=db_size,
        message_count=db.stats()["total"],
        group_count=db.group_stats()["total"],
        port=int(os.environ.get("PORT", "5678")),
    )


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5678"))
    print("Telegram 群关键词监听已启动： http://127.0.0.1:%d" % port)
    app.run(host="127.0.0.1", port=port, threaded=True, use_reloader=False)

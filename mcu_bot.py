#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import io
import json
import logging
import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import requests
from flask import Flask, jsonify, request, send_file
from telegram import ReplyKeyboardMarkup, ReplyKeyboardRemove, Update
from telegram.ext import CallbackContext, CommandHandler, Filters, MessageHandler, Updater

# -------------------
# Config / env
# -------------------

def load_dotenv(path=".env"):
    if not os.path.exists(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                os.environ.setdefault(k, v)
    except Exception:
        pass


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
if not TELEGRAM_TOKEN:
    raise RuntimeError("TELEGRAM_TOKEN is not set (add it to .env or environment)")
NODEMCU_IP = os.getenv("NODEMCU_IP", "192.168.1.212")
NODEMCU_URL = os.getenv("NODEMCU_URL", f"http://{NODEMCU_IP}/api/info")

SENSOR_LOCATION = os.getenv("SENSOR_LOCATION", "Булата Окуджавы 9")
SENSOR_FLOOR = int(os.getenv("SENSOR_FLOOR", "10"))
ADMIN_ID = int(os.getenv("ADMIN_ID", "222287517"))
USERS_DB = os.getenv("USERS_DB", os.path.join(BASE_DIR, "users.db"))
TEMP_DB = os.getenv("TEMP_DB", os.path.join(BASE_DIR, "temperature.db"))

LOCAL_OFFSET_HOURS = float(os.getenv("LOCAL_OFFSET_HOURS", "5"))
LOCAL_OFFSET = timedelta(hours=LOCAL_OFFSET_HOURS)
DATA_STALE_MINUTES = int(os.getenv("DATA_STALE_MINUTES", "30"))
POLL_INTERVAL_SECONDS = int(os.getenv("POLL_INTERVAL_SECONDS", "300"))
REQUEST_TIMEOUT_SECONDS = int(os.getenv("REQUEST_TIMEOUT_SECONDS", "5"))
RETENTION_DAYS = int(os.getenv("RETENTION_DAYS", "365"))
HISTORY_LIMIT = int(os.getenv("HISTORY_LIMIT", "10"))
DAILY_REPORT_HOUR = int(os.getenv("DAILY_REPORT_HOUR", "8"))
DAILY_REPORT_MINUTE = int(os.getenv("DAILY_REPORT_MINUTE", "0"))
SHARP_CHANGE_DELTA = float(os.getenv("SHARP_CHANGE_DELTA", "3.0"))
SHARP_CHANGE_WINDOW_MINUTES = int(os.getenv("SHARP_CHANGE_WINDOW_MINUTES", "30"))
COLD_ALERT_THRESHOLD = float(os.getenv("COLD_ALERT_THRESHOLD", "-20"))
LISTEN_HOST = os.getenv("LISTEN_HOST", "127.0.0.1")
LISTEN_PORT = int(os.getenv("LISTEN_PORT", "5000"))
PROXY_URL = os.getenv("TELEGRAM_PROXY_URL", "socks5h://127.0.0.1:10808")

# -------------------
# Logging
# -------------------
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("nodemcu-bot")

# -------------------
# Buttons
# -------------------
BTN_TEMP = "🌡 Температура"
BTN_STATUS = "✅ Статус"
BTN_REFRESH = "🔄 Обновить"
BTN_GRAPH_24H = "📈 24ч"
BTN_GRAPH_7D = "📈 7д"
BTN_GRAPH_30D = "📈 30д"
BTN_STATS_24H = "📊 24ч"
BTN_STATS_7D = "📊 7д"
BTN_HISTORY = "🕘 История"
BTN_HOWTO = "ℹ️ Как устроено"
BTN_HELP = "❓ Помощь"
BTN_ALERTS_ON = "🔔 Вкл. уведомления"
BTN_ALERTS_OFF = "🔕 Выкл. уведомления"
BTN_ADMIN = "🛠 Админ"
BTN_USERS = "👥 Пользователи"

PERIODS = {
    "24h": {"label": "24 часа", "delta": timedelta(hours=24)},
    "7d": {"label": "7 дней", "delta": timedelta(days=7)},
    "30d": {"label": "30 дней", "delta": timedelta(days=30)},
}

# -------------------
# Description
# -------------------
SYSTEM_DESCRIPTION = """
🌡 Архитектура системы мониторинга температуры

------------------------------

1️⃣ NodeMCU (ESP8266 v3.0)
- Установлен на балконе.
- К нему подключён датчик температуры DS18B20, выведенный на улицу (10 этаж).
- На NodeMCU запущен веб-сервер, который отдаёт JSON с текущей температурой.

2️⃣ Сервер GMKtec (Ryzen 7 7840H)
- На сервере работает systemd-сервис, запускающий Python-скрипт с Flask.
- Flask периодически делает HTTP-запросы к NodeMCU и получает JSON с температурой.
- Данные обрабатываются и передаются на фронтенд и в Telegram-бота.

3️⃣ Фронтенд и Telegram-бот
- Фронтенд: через NGINX доступен сайт https://tbo9.ru с отображением температуры.
- Telegram-бот: https://t.me/temp_bo9bot получает актуальные данные с Flask-бэкенда.

------------------------------

🔹 Уточнения:
- NodeMCU программируется как Arduino, но физически это ESP8266.
- JSON формируется на NodeMCU, Flask забирает его по схеме pull (сервер сам опрашивает датчик).
""".strip()

HELP_TEXT = (
    "Доступные действия:\n"
    "• 🌡 Температура — текущее значение\n"
    "• ✅ Статус — состояние датчика/сервиса\n"
    "• 📈 24ч/7д/30д — график за период\n"
    "• 📊 24ч/7д — мин/макс/средняя за период\n"
    "• 🕘 История — последние измерения\n"
    "• 🔔/🔕 — подписка на уведомления (обрыв/восстановление, мороз, резкое изменение)\n"
    "• ℹ️ Как устроено — описание системы\n\n"
    "Команды тоже работают: /start /temp /status /refresh /graph /stats /history /help /alerts /howto /users"
)

# -------------------
# State
# -------------------
cache = {
    "temperature": None,
    "last_update": None,
    "last_success": None,  # datetime UTC
    "last_error": None,
    "last_poll": None,
}
runtime_state = {
    "stale_notified": False,
    "last_change_alert_temp": None,
    "last_change_alert_ts": None,
    "last_cold_alert_date": None,
    "last_daily_report_date": None,
}
state_lock = threading.Lock()
graph_lock = threading.Lock()
bot_instance = None
bot_lock = threading.Lock()

app = Flask(__name__)


# -------------------
# DB helpers
# -------------------

def get_temp_conn():
    return sqlite3.connect(TEMP_DB)


def get_users_conn():
    return sqlite3.connect(USERS_DB)


def init_temp_db():
    conn = get_temp_conn()
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS temperature_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            temperature REAL,
            timestamp TEXT
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_temperature_log_ts ON temperature_log(timestamp)")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS service_state (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    conn.commit()
    conn.close()


def init_users_db():
    conn = get_users_conn()
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            chat_id INTEGER,
            user_id INTEGER,
            first_name TEXT,
            username TEXT,
            last_seen TEXT,
            PRIMARY KEY(user_id)
        )
    """)
    # lightweight migration for subscriptions
    cur.execute("PRAGMA table_info(users)")
    cols = {row[1] for row in cur.fetchall()}
    if "subscribed" not in cols:
        cur.execute("ALTER TABLE users ADD COLUMN subscribed INTEGER DEFAULT 1")
    if "is_admin" not in cols:
        cur.execute("ALTER TABLE users ADD COLUMN is_admin INTEGER DEFAULT 0")
    conn.commit()
    conn.close()


def set_state_value(key, value):
    conn = get_temp_conn()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO service_state(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )
    conn.commit()
    conn.close()


def get_state_value(key, default=None):
    conn = get_temp_conn()
    cur = conn.cursor()
    cur.execute("SELECT value FROM service_state WHERE key=?", (key,))
    row = cur.fetchone()
    conn.close()
    return row[0] if row else default


def register_user(update: Update):
    if not update.effective_user or not update.effective_chat:
        return
    user = update.effective_user
    chat_id = update.effective_chat.id
    is_admin = 1 if chat_id == ADMIN_ID else 0
    conn = get_users_conn()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO users (chat_id, user_id, first_name, username, last_seen, subscribed, is_admin)
        VALUES (?, ?, ?, ?, ?, 1, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            chat_id=CASE WHEN excluded.chat_id > 0 THEN excluded.chat_id ELSE users.chat_id END,
            first_name=excluded.first_name,
            username=excluded.username,
            last_seen=excluded.last_seen,
            is_admin=CASE WHEN excluded.chat_id > 0 THEN excluded.is_admin ELSE users.is_admin END
        """,
        (
            chat_id,
            user.id,
            user.first_name,
            user.username,
            datetime.utcnow().isoformat(),
            is_admin,
        ),
    )
    conn.commit()
    conn.close()


def set_subscription(chat_id, subscribed):
    conn = get_users_conn()
    cur = conn.cursor()
    cur.execute("UPDATE users SET subscribed=? WHERE chat_id=?", (1 if subscribed else 0, chat_id))
    conn.commit()
    changed = cur.rowcount
    conn.close()
    return changed


def get_subscribed_chat_ids(include_admin=True, private_only=True):
    conn = get_users_conn()
    cur = conn.cursor()
    if include_admin:
        cur.execute("SELECT DISTINCT chat_id FROM users WHERE subscribed=1 OR is_admin=1 OR chat_id=?", (ADMIN_ID,))
    else:
        cur.execute("SELECT DISTINCT chat_id FROM users WHERE subscribed=1")
    rows = [r[0] for r in cur.fetchall()]
    conn.close()
    # Авто-уведомления не должны слать в группы/каналы (у них отрицательный chat_id).
    if private_only:
        rows = [cid for cid in rows if isinstance(cid, int) and cid > 0]
    if include_admin and ADMIN_ID not in rows and ((ADMIN_ID > 0) or not private_only):
        rows.append(ADMIN_ID)
    # dedupe
    seen = set()
    out = []
    for cid in rows:
        if cid not in seen:
            seen.add(cid)
            out.append(cid)
    return out


def get_user_stats():
    conn = get_users_conn()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM users")
    total = cur.fetchone()[0]
    since = (datetime.utcnow() - timedelta(days=1)).isoformat()
    cur.execute("SELECT COUNT(*) FROM users WHERE last_seen > ?", (since,))
    active = cur.fetchone()[0]
    cur.execute("SELECT COUNT(*) FROM users WHERE subscribed=1")
    subscribed = cur.fetchone()[0]
    conn.close()
    return {"total": total, "active_24h": active, "subscribed": subscribed}


def cleanup_old_data():
    cutoff = (datetime.utcnow() - timedelta(days=RETENTION_DAYS)).isoformat()
    conn = get_temp_conn()
    cur = conn.cursor()
    cur.execute("DELETE FROM temperature_log WHERE timestamp < ?", (cutoff,))
    deleted = cur.rowcount
    conn.commit()
    conn.close()
    if deleted:
        logger.info("Cleanup removed %s old rows (older than %s days)", deleted, RETENTION_DAYS)


# -------------------
# Temperature helpers
# -------------------

def load_last_temp_from_db():
    try:
        init_temp_db()
        conn = get_temp_conn()
        cur = conn.cursor()
        cur.execute("SELECT temperature, timestamp FROM temperature_log ORDER BY id DESC LIMIT 1")
        row = cur.fetchone()
        conn.close()
        if row:
            temp, ts = row
            cache["temperature"] = temp
            cache["last_success"] = datetime.fromisoformat(ts)
            cache["last_update"] = (cache["last_success"] + LOCAL_OFFSET).strftime("%Y-%m-%d %H:%M:%S")
            logger.info("Loaded last temperature from DB: %s", temp)
    except Exception:
        logger.exception("load_last_temp_from_db error")


def load_runtime_state():
    try:
        runtime_state["stale_notified"] = get_state_value("stale_notified", "0") == "1"
        last_change_temp = get_state_value("last_change_alert_temp")
        last_change_ts = get_state_value("last_change_alert_ts")
        runtime_state["last_change_alert_temp"] = float(last_change_temp) if last_change_temp else None
        runtime_state["last_change_alert_ts"] = datetime.fromisoformat(last_change_ts) if last_change_ts else None
        lcd = get_state_value("last_cold_alert_date")
        ldr = get_state_value("last_daily_report_date")
        runtime_state["last_cold_alert_date"] = lcd
        runtime_state["last_daily_report_date"] = ldr
    except Exception:
        logger.exception("load_runtime_state error")


def is_data_stale():
    last_success = cache.get("last_success")
    if not last_success:
        return True
    return (datetime.utcnow() - last_success) > timedelta(minutes=DATA_STALE_MINUTES)


def format_age(delta):
    seconds = int(delta.total_seconds())
    if seconds < 60:
        return f"{seconds} сек"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} мин"
    hours = minutes // 60
    mins = minutes % 60
    return f"{hours} ч {mins} мин"


def get_status_text():
    temp = cache.get("temperature")
    last_update = cache.get("last_update") or "—"
    last_success = cache.get("last_success")
    last_poll = cache.get("last_poll")
    stale = is_data_stale()
    age = format_age(datetime.utcnow() - last_success) if last_success else "нет данных"
    poll_str = (last_poll + LOCAL_OFFSET).strftime("%Y-%m-%d %H:%M:%S") if last_poll else "—"
    err = cache.get("last_error") or "нет"
    status = "⚠️ УСТАРЕЛИ" if stale else "✅ OK"
    lines = [
        f"Статус датчика: {status}",
        f"Текущая температура: {temp:.2f} °C" if temp is not None else "Текущая температура: нет данных",
        f"Последнее успешное обновление: {last_update}",
        f"Возраст данных: {age}",
        f"Последняя попытка опроса: {poll_str}",
        f"Последняя ошибка: {err}",
        f"Порог устаревания: {DATA_STALE_MINUTES} мин",
        f"Интервал опроса: {POLL_INTERVAL_SECONDS} сек",
    ]
    return "\n".join(lines)


def get_temp_rows_since(delta):
    since = (datetime.utcnow() - delta).isoformat()
    conn = get_temp_conn()
    cur = conn.cursor()
    cur.execute(
        "SELECT temperature, timestamp FROM temperature_log WHERE timestamp > ? ORDER BY timestamp",
        (since,),
    )
    rows = cur.fetchall()
    conn.close()
    return rows


def compute_stats(rows):
    if not rows:
        return None
    temps = [r[0] for r in rows if r[0] is not None]
    if not temps:
        return None
    return {
        "count": len(temps),
        "min": min(temps),
        "max": max(temps),
        "avg": sum(temps) / len(temps),
        "first_ts": rows[0][1],
        "last_ts": rows[-1][1],
    }


def generate_graph(period_key="24h"):
    # matplotlib (pyplot) не потокобезопасен: графики рисуются под общей блокировкой.
    with graph_lock:
        return _generate_graph_locked(period_key)


def _generate_graph_locked(period_key="24h"):
    period = PERIODS.get(period_key, PERIODS["24h"])
    rows = get_temp_rows_since(period["delta"])
    if len(rows) < 1:
        return None

    temps = [r[0] for r in rows]
    times = [datetime.fromisoformat(r[1]) + LOCAL_OFFSET for r in rows]

    plt.figure(figsize=(9, 4.5))
    plt.plot(times, temps, linestyle="-", linewidth=1.5)
    if len(temps) >= 2:
        # simple moving average for readability
        window = min(10, max(2, len(temps)//10))
        if window >= 2:
            smooth = []
            for i in range(len(temps)):
                start = max(0, i - window + 1)
                chunk = temps[start:i+1]
                smooth.append(sum(chunk)/len(chunk))
            plt.plot(times, smooth, linestyle="--", linewidth=1)
    plt.grid(True, alpha=0.3)
    plt.title(f"Температура за {period['label']}")
    plt.ylabel("°C")
    ax = plt.gca()
    if period_key == "24h":
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%H:%M'))
    else:
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%d.%m %H:%M'))
    plt.gcf().autofmt_xdate()
    plt.tight_layout()

    buf = io.BytesIO()
    plt.savefig(buf, format="png")
    plt.close()
    buf.seek(0)
    return buf


# -------------------
# Bot/UI helpers
# -------------------

def get_keyboard(chat_id):
    rows = [
        [BTN_TEMP, BTN_STATUS, BTN_REFRESH],
        [BTN_GRAPH_24H, BTN_GRAPH_7D, BTN_GRAPH_30D],
        [BTN_STATS_24H, BTN_STATS_7D, BTN_HISTORY],
        [BTN_ALERTS_ON, BTN_ALERTS_OFF],
        [BTN_HOWTO, BTN_HELP],
    ]
    if chat_id == ADMIN_ID:
        rows.append([BTN_ADMIN, BTN_USERS])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)


def reply(update: Update, text: str):
    chat = update.effective_chat
    chat_id = chat.id
    # В группах не показываем постоянную клавиатуру (иначе она всплывает у всех участников).
    if chat and chat.type == "private":
        update.message.reply_text(text, reply_markup=get_keyboard(chat_id))
    else:
        update.message.reply_text(text)
        if chat_id < 0:
            remove_group_keyboard(chat_id)


def send_to_chat(chat_id, text):
    with bot_lock:
        bot = bot_instance
    if not bot:
        logger.warning("Bot instance not ready, cannot send message to %s", chat_id)
        return
    try:
        bot.send_message(chat_id=chat_id, text=text)
    except Exception:
        logger.exception("Failed to send message to %s", chat_id)


def notify_subscribers(text, include_admin=True, private_only=True):
    for chat_id in get_subscribed_chat_ids(include_admin=include_admin, private_only=private_only):
        send_to_chat(chat_id, text)


CLEANED_GROUPS_FILE = os.path.join(BASE_DIR, "group_keyboard_cleaned.json")
_cleanup_lock = threading.Lock()


def load_cleaned_groups():
    try:
        with open(CLEANED_GROUPS_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    except Exception:
        return set()


def save_cleaned_groups(ids):
    try:
        with open(CLEANED_GROUPS_FILE, "w", encoding="utf-8") as f:
            json.dump(sorted(int(x) for x in ids), f)
    except Exception:
        logger.warning("Cannot save group keyboard cleanup state", exc_info=True)


def remove_group_keyboard(chat_id):
    """Один раз скрывает залипшую меню-клавиатуру у всех участников группы."""
    with _cleanup_lock:
        cleaned = load_cleaned_groups()
        if chat_id in cleaned:
            return
        with bot_lock:
            bot = bot_instance
        if not bot:
            return
        try:
            bot.send_message(
                chat_id=chat_id,
                text="Меню-клавиатура отключена в этой группе. Используйте команды: /temp /status /graph /stats /history /help",
                reply_markup=ReplyKeyboardRemove(),
            )
            cleaned.add(chat_id)
            save_cleaned_groups(cleaned)
            logger.info("Removed stale reply keyboard in group %s", chat_id)
        except Exception:
            logger.exception("Failed to remove reply keyboard in group %s", chat_id)


def cleanup_group_keyboards():
    """Убираем старые клавиатуры в группах, где бот работал до отключения меню."""
    conn = get_users_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT DISTINCT chat_id FROM users")
        group_ids = [r[0] for r in cur.fetchall() if isinstance(r[0], int) and r[0] < 0]
    finally:
        conn.close()
    for chat_id in group_ids:
        remove_group_keyboard(chat_id)


# -------------------
# Monitoring / alerts
# -------------------

def handle_successful_poll(temp, now_utc):
    # store reading
    conn = get_temp_conn()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO temperature_log (temperature, timestamp) VALUES (?, ?)",
        (temp, now_utc.isoformat()),
    )
    conn.commit()
    conn.close()

    # cache
    cache["temperature"] = temp
    cache["last_success"] = now_utc
    cache["last_update"] = (now_utc + LOCAL_OFFSET).strftime("%Y-%m-%d %H:%M:%S")
    cache["last_error"] = None

    # recovery alert
    was_stale = False
    with state_lock:
        if runtime_state["stale_notified"]:
            was_stale = True
            runtime_state["stale_notified"] = False
    if was_stale:
        set_state_value("stale_notified", "0")
        notify_subscribers(
            f"✅ Связь с датчиком восстановлена.\n"
            f"Температура: {temp:.2f} °C\n"
            f"Время: {cache['last_update']}"
        )

    # sharp change alert
    prev_temp = runtime_state.get("last_change_alert_temp")
    prev_ts = runtime_state.get("last_change_alert_ts")
    if prev_temp is None or prev_ts is None:
        runtime_state["last_change_alert_temp"] = temp
        runtime_state["last_change_alert_ts"] = now_utc
        set_state_value("last_change_alert_temp", temp)
        set_state_value("last_change_alert_ts", now_utc.isoformat())
    else:
        age_minutes = (now_utc - prev_ts).total_seconds() / 60
        if age_minutes <= SHARP_CHANGE_WINDOW_MINUTES:
            delta = temp - prev_temp
            if abs(delta) >= SHARP_CHANGE_DELTA:
                direction = "повысилась" if delta > 0 else "понизилась"
                notify_subscribers(
                    f"⚡ Резкое изменение температуры: {direction} на {abs(delta):.1f} °C за {int(age_minutes)} мин.\n"
                    f"Было: {prev_temp:.2f} °C\nСтало: {temp:.2f} °C"
                )
                runtime_state["last_change_alert_temp"] = temp
                runtime_state["last_change_alert_ts"] = now_utc
                set_state_value("last_change_alert_temp", temp)
                set_state_value("last_change_alert_ts", now_utc.isoformat())
        else:
            # refresh baseline if too old
            runtime_state["last_change_alert_temp"] = temp
            runtime_state["last_change_alert_ts"] = now_utc
            set_state_value("last_change_alert_temp", temp)
            set_state_value("last_change_alert_ts", now_utc.isoformat())

    # cold threshold alert (once per local day)
    local_date = (now_utc + LOCAL_OFFSET).date().isoformat()
    if temp <= COLD_ALERT_THRESHOLD and runtime_state.get("last_cold_alert_date") != local_date:
        runtime_state["last_cold_alert_date"] = local_date
        set_state_value("last_cold_alert_date", local_date)
        notify_subscribers(
            f"🥶 Температура опустилась ниже порога {COLD_ALERT_THRESHOLD:.1f} °C.\n"
            f"Сейчас: {temp:.2f} °C ({cache['last_update']})"
        )


def handle_poll_error(err):
    cache["last_error"] = str(err)
    logger.warning("Poll error: %s", err)
    with state_lock:
        should_notify = is_data_stale() and not runtime_state.get("stale_notified")
        if should_notify:
            runtime_state["stale_notified"] = True
    if should_notify:
        set_state_value("stale_notified", "1")
        last_update = cache.get("last_update") or "нет данных"
        notify_subscribers(
            "⚠️ Данные с датчика устарели.\n"
            f"Последнее успешное обновление: {last_update}\n"
            f"Ошибка: {err}"
        )
    # keep last known temp but mark stale by age; web/api uses is_data_stale()


def poll_sensor_once():
    now_utc = datetime.utcnow()
    cache["last_poll"] = now_utc
    try:
        r = requests.get(NODEMCU_URL, timeout=REQUEST_TIMEOUT_SECONDS)
        if r.status_code != 200:
            raise Exception(f"HTTP {r.status_code}")
        data = r.json()
        temp = data.get("temperature")
        if temp is None:
            raise Exception("temperature missing in response")
        temp = float(temp)
        handle_successful_poll(temp, now_utc)
        logger.info("Poll OK: temp=%.2f", temp)
    except Exception as e:
        handle_poll_error(e)


def maybe_send_daily_report(now_utc):
    """Ежедневные автоотчёты отключены (по запросу пользователя)."""
    return


def monitor_loop():
    logger.info("Monitor loop started")
    last_cleanup_date = None
    while True:
        try:
            now_utc = datetime.utcnow()
            poll_sensor_once()
            maybe_send_daily_report(now_utc)
            local_date = (now_utc + LOCAL_OFFSET).date().isoformat()
            if local_date != last_cleanup_date:
                cleanup_old_data()
                last_cleanup_date = local_date
        except Exception:
            logger.exception("Unexpected monitor loop error")
        time.sleep(POLL_INTERVAL_SECONDS)


# -------------------
# Telegram handlers
# -------------------

def send_temp(update: Update, context: CallbackContext):
    register_user(update)
    temp = cache.get("temperature")
    last_update = cache.get("last_update", "—")
    if temp is None:
        reply(update, "❌ Нет актуальных данных о температуре. Используйте кнопку ‘Статус’ или /status.")
        return
    stale_note = f"\n⚠️ Данные не обновлялись более {DATA_STALE_MINUTES} минут!" if is_data_stale() else ""
    msg = (
        f"🌡 Температура воздуха на {SENSOR_LOCATION}: {temp:.2f} °C\n"
        f"🔟 Датчик установлен на уровне {SENSOR_FLOOR} этажа\n"
        f"🕒 Показания с датчика обновлены в: {last_update}"
        f"{stale_note}"
    )
    reply(update, msg)


def send_status(update: Update, context: CallbackContext):
    register_user(update)
    reply(update, get_status_text())


def send_refresh(update: Update, context: CallbackContext):
    register_user(update)
    reply(update, "🔄 Опрашиваю датчик...")
    poll_sensor_once()
    reply(update, get_status_text())


def send_history(update: Update, context: CallbackContext):
    register_user(update)
    conn = get_temp_conn()
    cur = conn.cursor()
    cur.execute(
        "SELECT temperature, timestamp FROM temperature_log ORDER BY id DESC LIMIT ?",
        (HISTORY_LIMIT,),
    )
    rows = cur.fetchall()
    conn.close()
    if not rows:
        reply(update, "История пока пуста.")
        return
    lines = [f"Последние {len(rows)} измерений:"]
    for temp, ts in rows:
        local_ts = (datetime.fromisoformat(ts) + LOCAL_OFFSET).strftime("%d.%m %H:%M:%S")
        lines.append(f"• {local_ts} — {temp:.2f} °C")
    reply(update, "\n".join(lines))


def send_stats_period(update: Update, context: CallbackContext, period_key="24h"):
    register_user(update)
    period = PERIODS.get(period_key, PERIODS["24h"])
    rows = get_temp_rows_since(period["delta"])
    stats = compute_stats(rows)
    if not stats:
        reply(update, f"Недостаточно данных для статистики за {period['label']}.")
        return
    msg = (
        f"📊 Статистика за {period['label']}\n"
        f"• Мин: {stats['min']:.2f} °C\n"
        f"• Макс: {stats['max']:.2f} °C\n"
        f"• Средняя: {stats['avg']:.2f} °C\n"
        f"• Измерений: {stats['count']}"
    )
    reply(update, msg)


def send_graph_period(update: Update, context: CallbackContext, period_key="24h"):
    register_user(update)
    period = PERIODS.get(period_key, PERIODS["24h"])
    img = generate_graph(period_key)
    chat = update.effective_chat
    chat_id = chat.id
    markup = get_keyboard(chat_id) if chat and chat.type == "private" else None
    if img is None:
        update.message.reply_text(f"Недостаточно данных для графика за {period['label']}.", reply_markup=markup)
        return
    update.message.reply_photo(photo=img, caption=f"График температуры за {period['label']}", reply_markup=markup)


def send_howto(update: Update, context: CallbackContext):
    register_user(update)
    reply(update, SYSTEM_DESCRIPTION)


def send_help(update: Update, context: CallbackContext):
    register_user(update)
    reply(update, HELP_TEXT)


def send_alerts_on(update: Update, context: CallbackContext):
    register_user(update)
    chat_id = update.effective_chat.id
    if chat_id < 0:
        reply(update, "Авто-уведомления отправляются только в личные чаты. Напишите мне в личку и нажмите 🔔 «Вкл. уведомления» или /alerts on.")
        return
    set_subscription(chat_id, True)
    reply(update, "🔔 Уведомления включены (обрыв/восстановление, резкие изменения, мороз).")


def send_alerts_off(update: Update, context: CallbackContext):
    register_user(update)
    chat_id = update.effective_chat.id
    if chat_id < 0:
        reply(update, "В группах уведомления не отправляются. Отключить личную подписку можно в личном чате с ботом.")
        return
    set_subscription(chat_id, False)
    reply(update, "🔕 Уведомления выключены для этого чата. Кнопки и команды продолжат работать.")


def send_admin_summary(update: Update, context: CallbackContext):
    register_user(update)
    if update.effective_chat.id != ADMIN_ID:
        reply(update, "Эта кнопка доступна только администратору.")
        return
    stats = get_user_stats()
    db_size_temp = os.path.getsize(TEMP_DB) if os.path.exists(TEMP_DB) else 0
    db_size_users = os.path.getsize(USERS_DB) if os.path.exists(USERS_DB) else 0
    msg = (
        "🛠 Сервис\n"
        f"• Пользователей всего: {stats['total']}\n"
        f"• Активных за 24ч: {stats['active_24h']}\n"
        f"• Подписаны на уведомления: {stats['subscribed']}\n"
        f"• Размер temperature.db: {db_size_temp/1024/1024:.2f} MB\n"
        f"• Размер users.db: {db_size_users/1024:.1f} KB\n"
        f"• Poll interval: {POLL_INTERVAL_SECONDS}s\n"
        f"• Retention: {RETENTION_DAYS} дней\n"
        f"• Порог холода: {COLD_ALERT_THRESHOLD} °C\n"
        f"• Резкое изменение: {SHARP_CHANGE_DELTA} °C / {SHARP_CHANGE_WINDOW_MINUTES} мин"
    )
    reply(update, msg)


def send_users(update: Update, context: CallbackContext):
    if update.effective_chat.id != ADMIN_ID:
        reply(update, "Эта кнопка доступна только администратору.")
        return
    conn = get_users_conn()
    cur = conn.cursor()
    cur.execute("SELECT chat_id, user_id, first_name, username, last_seen, COALESCE(subscribed,1) FROM users")
    rows = cur.fetchall()
    conn.close()
    if not rows:
        reply(update, "Пользователи отсутствуют")
        return

    today = (datetime.utcnow() + LOCAL_OFFSET).date()
    today_users = []
    older_users = []
    for chat_id, user_id, first_name, username, last_seen, subscribed in rows:
        uname = f"(@{username})" if username else ""
        try:
            dt = datetime.fromisoformat(last_seen) + LOCAL_OFFSET
        except Exception:
            dt = None
        sub = "🔔" if subscribed else "🔕"
        line = f"{sub} {first_name} {uname} — chat_id: {chat_id}, user_id: {user_id}"
        if dt:
            line += f", последний визит: {dt.strftime('%d.%m.%Y %H:%M:%S')}"
            (today_users if dt.date() == today else older_users).append((dt, line))
        else:
            older_users.append((datetime.min, line))

    today_users.sort(reverse=True)
    older_users.sort(reverse=True)
    text = "👥 Пользователи, активные сегодня:\n"
    text += "\n".join([l for _, l in today_users]) if today_users else "Нет активных пользователей сегодня"
    text += "\n\n👥 Пользователи, активные вчера и ранее:\n"
    text += "\n".join([l for _, l in older_users]) if older_users else "Нет пользователей за вчера и ранее"
    # Telegram ограничивает сообщение 4096 символами — делим по строкам при необходимости.
    chunk = ""
    for line in text.split("\n"):
        candidate = (chunk + "\n" + line) if chunk else line
        if len(candidate) > 3800:
            reply(update, chunk)
            chunk = line
        else:
            chunk = candidate
    if chunk:
        reply(update, chunk)


def cmd_start(update: Update, context: CallbackContext):
    register_user(update)
    chat = update.effective_chat
    chat_id = chat.id
    if chat and chat.type == "private":
        update.message.reply_text(
            "Выберите действие кнопкой ниже (или используйте /help):",
            reply_markup=get_keyboard(chat_id),
        )
    else:
        update.message.reply_text(
            "В группах кнопки не показываю, чтобы не раскрывать меню у всех. Используйте команды: /temp /status /graph /stats /history /help",
            reply_markup=ReplyKeyboardRemove(),
        )
        if chat_id < 0:
            with _cleanup_lock:
                cleaned = load_cleaned_groups()
                cleaned.add(chat_id)
                save_cleaned_groups(cleaned)


def handle_text(update: Update, context: CallbackContext):
    if not update.message or not update.message.text:
        return
    text = update.message.text.strip()
    chat = update.effective_chat

    # В группах реагируем только на безопасные кнопки просмотра (если кто-то нажал старую клавиатуру).
    if chat and chat.type != "private":
        if text == BTN_TEMP:
            return send_temp(update, context)
        if text == BTN_STATUS:
            return send_status(update, context)
        if text == BTN_GRAPH_24H:
            return send_graph_period(update, context, "24h")
        if text == BTN_STATS_24H:
            return send_stats_period(update, context, "24h")
        if text == BTN_HISTORY:
            return send_history(update, context)
        if text == BTN_HELP:
            return send_help(update, context)
        register_user(update)
        all_buttons = {
            BTN_TEMP, BTN_STATUS, BTN_REFRESH, BTN_GRAPH_24H, BTN_GRAPH_7D, BTN_GRAPH_30D,
            BTN_STATS_24H, BTN_STATS_7D, BTN_HISTORY, BTN_HOWTO, BTN_HELP,
            BTN_ALERTS_ON, BTN_ALERTS_OFF, BTN_ADMIN, BTN_USERS,
        }
        if text in all_buttons:
            reply(update, "В группах используйте команды: /temp /status /graph /stats /history /help")
        return

    if text == BTN_TEMP:
        return send_temp(update, context)
    if text == BTN_STATUS:
        return send_status(update, context)
    if text == BTN_REFRESH:
        return send_refresh(update, context)
    if text == BTN_GRAPH_24H:
        return send_graph_period(update, context, "24h")
    if text == BTN_GRAPH_7D:
        return send_graph_period(update, context, "7d")
    if text == BTN_GRAPH_30D:
        return send_graph_period(update, context, "30d")
    if text == BTN_STATS_24H:
        return send_stats_period(update, context, "24h")
    if text == BTN_STATS_7D:
        return send_stats_period(update, context, "7d")
    if text == BTN_HISTORY:
        return send_history(update, context)
    if text == BTN_HOWTO:
        return send_howto(update, context)
    if text == BTN_HELP:
        return send_help(update, context)
    if text == BTN_ALERTS_ON:
        return send_alerts_on(update, context)
    if text == BTN_ALERTS_OFF:
        return send_alerts_off(update, context)
    if text == BTN_ADMIN:
        return send_admin_summary(update, context)
    if text == BTN_USERS:
        return send_users(update, context)

    register_user(update)
    # В группах не отвечаем на произвольный текст, чтобы не спамить.
    chat = update.effective_chat
    if chat and chat.type == "private":
        reply(update, "Не понял запрос. Используйте кнопки ниже или /help.")


# Command wrappers (also support args)

def cmd_temp(update: Update, context: CallbackContext):
    return send_temp(update, context)


def cmd_status(update: Update, context: CallbackContext):
    return send_status(update, context)


def cmd_refresh(update: Update, context: CallbackContext):
    return send_refresh(update, context)


def cmd_graph(update: Update, context: CallbackContext):
    period = "24h"
    if context.args:
        arg = context.args[0].lower().strip()
        if arg in ("24", "24h", "1d", "day"):
            period = "24h"
        elif arg in ("7", "7d", "week"):
            period = "7d"
        elif arg in ("30", "30d", "month"):
            period = "30d"
    return send_graph_period(update, context, period)


def cmd_stats(update: Update, context: CallbackContext):
    period = "24h"
    if context.args:
        arg = context.args[0].lower().strip()
        if arg in ("24", "24h", "1d", "day"):
            period = "24h"
        elif arg in ("7", "7d", "week"):
            period = "7d"
        elif arg in ("30", "30d", "month"):
            period = "30d"
    return send_stats_period(update, context, period)


def cmd_history(update: Update, context: CallbackContext):
    return send_history(update, context)


def cmd_help(update: Update, context: CallbackContext):
    return send_help(update, context)


def cmd_howto(update: Update, context: CallbackContext):
    return send_howto(update, context)


def cmd_users(update: Update, context: CallbackContext):
    return send_users(update, context)


def cmd_alerts(update: Update, context: CallbackContext):
    register_user(update)
    arg = (context.args[0].lower().strip() if context.args else "")
    if arg in ("on", "1", "yes", "вкл"):
        return send_alerts_on(update, context)
    if arg in ("off", "0", "no", "выкл"):
        return send_alerts_off(update, context)
    reply(update, "Использование: /alerts on или /alerts off (или кнопки 🔔/🔕).")


# -------------------
# Flask Web Server
# -------------------

def render_index():
    temp = cache.get("temperature")
    last_update = cache.get("last_update") or "—"
    stale = is_data_stale()
    status_color = "#b91c1c" if stale else "#166534"
    status_text = "Данные устарели" if stale else "Данные актуальны"
    temp_text = f"{temp:.2f} °C" if temp is not None else "нет данных"
    stale_note = f"<p style='color:#b91c1c;font-weight:600'>⚠️ Данные не обновлялись более {DATA_STALE_MINUTES} минут</p>" if stale else ""
    return f"""<!doctype html>
<html lang='ru'>
<head>
  <meta charset='utf-8'>
  <meta name='viewport' content='width=device-width, initial-scale=1'>
  <meta http-equiv='refresh' content='60'>
  <title>Температура воздуха</title>
  <style>
    body {{ font-family: Arial, sans-serif; max-width: 900px; margin: 24px auto; padding: 0 16px; line-height: 1.4; }}
    .card {{ border: 1px solid #ddd; border-radius: 10px; padding: 16px; margin-bottom: 16px; }}
    .status {{ color: {status_color}; font-weight: 700; }}
    img {{ max-width: 100%; height: auto; border: 1px solid #eee; border-radius: 8px; }}
    code {{ background: #f6f6f6; padding: 2px 4px; border-radius: 4px; }}
  </style>
</head>
<body>
  <h2>🌡 Температура воздуха</h2>
  <div class='card'>
    <p class='status'>● {status_text}</p>
    <ul>
      <li>Температура: <b>{temp_text}</b></li>
      <li>Локация: {SENSOR_LOCATION}</li>
      <li>Этаж датчика: {SENSOR_FLOOR}</li>
      <li>Последнее обновление: {last_update}</li>
    </ul>
    {stale_note}
  </div>
  <div class='card'>
    <h3>График (24 часа)</h3>
    <img src='/graph.png?period=24h' alt='График температуры за 24 часа'>
    <p><small>Страница автообновляется раз в 60 секунд. Также доступны: <code>/graph.png?period=7d</code>, <code>/graph.png?period=30d</code></small></p>
  </div>
  <div class='card'>
    <h3>API</h3>
    <ul>
      <li><code>/api/info</code> — текущие данные</li>
      <li><code>/api/stats?period=24h|7d|30d</code> — статистика</li>
      <li><code>/api/history?limit=20</code> — последние измерения</li>
      <li><code>/health</code> — healthcheck</li>
    </ul>
  </div>
</body>
</html>"""


@app.route("/")
def index():
    return render_index()


@app.route("/api/info")
def api_info():
    temp = cache.get("temperature")
    last_update = cache.get("last_update")
    return jsonify({
        "temperature": temp,
        "floor": SENSOR_FLOOR,
        "location": SENSOR_LOCATION,
        "last_update": last_update,
        "stale": is_data_stale(),
        "last_error": cache.get("last_error"),
        "last_success_utc": cache["last_success"].isoformat() if cache.get("last_success") else None,
    }), (200 if temp is not None else 503)


@app.route("/api/stats")
def api_stats():
    period = request.args.get("period", "24h")
    if period not in PERIODS:
        period = "24h"
    rows = get_temp_rows_since(PERIODS[period]["delta"])
    stats = compute_stats(rows)
    return jsonify({"period": period, "stats": stats})


@app.route("/api/history")
def api_history():
    try:
        limit = int(request.args.get("limit", "20"))
    except Exception:
        limit = 20
    limit = max(1, min(limit, 500))
    conn = get_temp_conn()
    cur = conn.cursor()
    cur.execute("SELECT temperature, timestamp FROM temperature_log ORDER BY id DESC LIMIT ?", (limit,))
    rows = cur.fetchall()
    conn.close()
    items = []
    for temp, ts in rows:
        items.append({
            "temperature": temp,
            "timestamp_utc": ts,
            "timestamp_local": (datetime.fromisoformat(ts) + LOCAL_OFFSET).strftime("%Y-%m-%d %H:%M:%S"),
        })
    return jsonify({"items": items, "count": len(items)})


@app.route("/health")
def health():
    ok = not is_data_stale() and cache.get("temperature") is not None
    return jsonify({
        "ok": ok,
        "stale": is_data_stale(),
        "temperature": cache.get("temperature"),
        "last_update": cache.get("last_update"),
        "last_error": cache.get("last_error"),
    }), (200 if ok else 503)


@app.route("/graph.png")
def graph_png():
    period = request.args.get("period", "24h")
    if period not in PERIODS:
        period = "24h"
    img = generate_graph(period)
    if img is None:
        plt.figure(figsize=(8, 4))
        plt.text(0.5, 0.5, f"Нет данных для графика ({PERIODS[period]['label']})", ha='center', va='center', fontsize=14)
        plt.axis('off')
        buf = io.BytesIO()
        plt.savefig(buf, format="png")
        plt.close()
        buf.seek(0)
        return send_file(buf, mimetype='image/png')
    return send_file(img, mimetype='image/png')


def run_flask():
    app.run(host=LISTEN_HOST, port=LISTEN_PORT)


# -------------------
# Main
# -------------------

def main():
    global bot_instance
    init_users_db()
    init_temp_db()
    load_last_temp_from_db()
    load_runtime_state()
    cleanup_old_data()

    request_kwargs = {
        "proxy_url": PROXY_URL,
        "connect_timeout": 10,
        "read_timeout": 20,
    }

    updater = Updater(token=TELEGRAM_TOKEN, request_kwargs=request_kwargs, use_context=True)
    with bot_lock:
        bot_instance = updater.bot

    cleanup_group_keyboards()
    threading.Thread(target=monitor_loop, daemon=True, name="sensor-monitor").start()
    threading.Thread(target=run_flask, daemon=True, name="flask-web").start()

    dp = updater.dispatcher
    dp.add_handler(CommandHandler("start", cmd_start))
    dp.add_handler(CommandHandler("temp", cmd_temp))
    dp.add_handler(CommandHandler("status", cmd_status))
    dp.add_handler(CommandHandler("refresh", cmd_refresh))
    dp.add_handler(CommandHandler("howto", cmd_howto))
    dp.add_handler(CommandHandler("stats", cmd_stats))
    dp.add_handler(CommandHandler("graph", cmd_graph))
    dp.add_handler(CommandHandler("history", cmd_history))
    dp.add_handler(CommandHandler("help", cmd_help))
    dp.add_handler(CommandHandler("alerts", cmd_alerts))
    dp.add_handler(CommandHandler("users", cmd_users))
    dp.add_handler(MessageHandler(Filters.text & ~Filters.command, handle_text))

    logger.info("Telegram bot started")
    updater.start_polling(drop_pending_updates=True)
    updater.idle()


if __name__ == "__main__":
    main()


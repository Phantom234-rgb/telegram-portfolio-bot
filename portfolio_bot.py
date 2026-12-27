"""Telegram-портфолио Кирилла. Python 3.10+, без сторонних библиотек."""
import os
import json
import re
import sys
import time
import logging
import sqlite3
import urllib.request
import urllib.error
from getpass import getpass
from pathlib import Path
from urllib.parse import urlsplit

TOKEN = ""
ADMIN_ID = 0
DB = Path(os.environ.get("BOT_DB_PATH", Path(__file__).with_name("portfolio.sqlite3")))
LOG = logging.getLogger("portfolio")
STATES = {}
MENU = [["💼 Портфолио", "💰 Услуги и цены"],
        ["📝 Заказать проект", "📞 Связаться"]]
ADMIN = [["➕ Добавить проект", "✏️ Редактировать проект"], ["🗑 Удалить проект", "📥 Последние заявки"],
         ["✏️ Настройки профиля"], ["⬅️ Главное меню"]]
CANCEL = [["❌ Отмена"]]
DEFAULTS = {
    "prices": "Стоимость и сроки обсуждаются индивидуально после изучения задачи.",
    "contact": "Чтобы связаться со мной, нажмите «Заказать проект» и опишите вашу задачу.\n\nTelegram: @Phantom000000000"
}
FIELDS = {"Услуги и цены": "prices", "Контакты": "contact"}
PORTFOLIO_INTRO = (
    "Я Кирилл, full-stack разработчик. Мои знания охватывают frontend и backend.\n\n"
    "Чем могу помочь\n"
    "• Разрабатываю сайты\n"
    "• Создаю ботов для Telegram\n"
    "• Оформляю карточки товаров"
)

class APIError(Exception):
    pass

def api(method, **params):
    data = json.dumps(params, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(f"https://api.telegram.org/bot{TOKEN}/{method}",
                                 data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=45) as response:
            result = json.load(response)
    except urllib.error.HTTPError as error:
        # Не записываем URL запроса или токен в логи.
        raise APIError(f"{method}: HTTP {error.code}") from None
    except (OSError, ValueError):
        raise APIError(f"{method}: ошибка соединения") from None
    if not result.get("ok"):
        raise APIError(f"{method}: код {result.get('error_code', '?')}")
    return result.get("result")

def keyboard(rows):
    return {"keyboard": [[{"text": b} for b in row] for row in rows],
            "resize_keyboard": True}

def say(chat, text, rows=None):
    args = {"chat_id": chat, "text": text}
    if rows is not None:
        args["reply_markup"] = keyboard(rows)
    return api("sendMessage", **args)

def db():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    DB.parent.mkdir(parents=True, exist_ok=True)
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS projects(
            id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
            description TEXT NOT NULL, url TEXT NOT NULL, photo TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS orders(
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
            name TEXT NOT NULL, username TEXT NOT NULL, task TEXT NOT NULL,
            created TEXT DEFAULT CURRENT_TIMESTAMP);
        """)
        c.executemany("INSERT OR IGNORE INTO settings VALUES (?,?)", DEFAULTS.items())
        previous_contact = DEFAULTS["contact"].replace("@Phantom000000000", "@Phantom0000000")
        c.execute("UPDATE settings SET value=? WHERE key='contact' AND value=?",
                  (DEFAULTS["contact"], previous_contact))

def get_setting(key):
    with db() as c:
        return c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()["value"]

def projects():
    with db() as c:
        return c.execute("SELECT * FROM projects ORDER BY id").fetchall()

def project(pid):
    with db() as c:
        return c.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()

def valid_project_url(url):
    if len(url) > 500 or any(char.isspace() for char in url):
        return False
    try:
        parsed = urlsplit(url)
        return parsed.scheme in ("http", "https") and bool(parsed.hostname)
    except ValueError:
        return False

def catalog(chat, mode="view"):
    items = projects()
    if not items:
        if mode == "view":
            say(chat, PORTFOLIO_INTRO, MENU)
        else:
            say(chat, "В портфолио пока нет проектов.", ADMIN)
        return
    if mode == "view":
        buttons = []
        for p in items:
            button = {"text": p["title"]}
            if valid_project_url(p["url"]):
                button["url"] = p["url"]
            else:
                button["callback_data"] = f"project:{p['id']}"
            buttons.append([button])
        api("sendMessage", chat_id=chat, text=f"{PORTFOLIO_INTRO}\n\nВыберите проект:",
            reply_markup={"inline_keyboard": buttons})
        return
    STATES[chat] = {"step": "select", "mode": mode}
    say(chat, "Выберите проект:", [[f"#{p['id']} · {p['title']}"] for p in items] + CANCEL)

def show_project(chat, p):
    body = f"{p['title']}\n\n{p['description']}"
    if valid_project_url(p["url"]):
        body += f"\n\n🔗 {p['url']}"
    if p["photo"]:
        try:
            api("sendPhoto", chat_id=chat, photo=p["photo"])
        except APIError:
            pass  # Карточка всё равно доступна, если фото удалено.
    say(chat, body)

def project_callback(query):
    api("answerCallbackQuery", callback_query_id=query["id"])
    chat = query.get("message", {}).get("chat", {})
    prefix, _, pid = query.get("data", "").partition(":")
    if chat.get("type") != "private" or prefix != "project" or not pid.isascii() or not pid.isdecimal():
        return
    p = project(int(pid))
    if p:
        show_project(chat["id"], p)
    else:
        say(chat["id"], "Этот проект больше недоступен. Откройте портфолио ещё раз.")

def admin_menu(chat):
    STATES.pop(chat, None)
    say(chat, "Панель администратора", ADMIN)

def home(chat):
    STATES.pop(chat, None)
    say(chat, "Привет! Я Кирилл, веб-разработчик. Выберите, что вас интересует.", MENU)

def save_project(chat, s, photo):
    with db() as c:
        values = (s["title"], s["description"], s["url"], photo)
        if s.get("pid"):
            c.execute("UPDATE projects SET title=?,description=?,url=?,photo=? WHERE id=?", (*values, s["pid"]))
        else:
            c.execute("INSERT INTO projects(title,description,url,photo) VALUES(?,?,?,?)", values)
    say(chat, "✅ Проект сохранён.", ADMIN)
    STATES.pop(chat, None)

def message(m):
    chat = m["chat"]["id"]
    if m["chat"]["type"] != "private":
        return
    user = m.get("from", {})
    uid = user.get("id")
    is_admin = ADMIN_ID > 0 and uid == ADMIN_ID and chat == ADMIN_ID
    t = m.get("text", "").strip()
    cmd = t.split()[0].split("@")[0] if t.startswith("/") else ""
    if cmd == "/id":
        say(chat, f"Ваш Telegram ID: {uid}")
        return
    if cmd == "/start" or t == "⬅️ Главное меню":
        home(chat)
        return
    if cmd == "/admin":
        if is_admin:
            admin_menu(chat)
        else:
            say(chat, "Этот раздел доступен только владельцу.")
        return
    if cmd == "/cancel" or t == "❌ Отмена":
        home(chat)
        return

    s = STATES.get(chat)
    if s:
        step = s["step"]
        if step == "order":
            if not t or len(t) > 2500:
                say(chat, "Введите описание задачи текстом, до 2500 символов.", CANCEL)
                return
            name = " ".join(filter(None, [user.get("first_name"), user.get("last_name")]))
            username = user.get("username", "")
            with db() as c:
                oid = c.execute("INSERT INTO orders(user_id,name,username,task) VALUES(?,?,?,?)",
                                (uid, name, username, t)).lastrowid
            STATES.pop(chat, None)
            contact = f"@{username}" if username else f"ID: {uid}"
            try:
                api("sendMessage", chat_id=ADMIN_ID,
                    text=f"🆕 Заявка №{oid}\nОт: {name}\nКонтакт: {contact}\n\n{t}",
                    reply_markup={"inline_keyboard": [[{"text": "Открыть профиль", "url": f"tg://user?id={uid}"}]]})
            except APIError as error:
                LOG.warning("Заявка %s сохранена; уведомление не отправлено: %s", oid, error)
            say(chat, f"✅ Заявка №{oid} сохранена. Кирилл свяжется с вами для обсуждения.", MENU)
            return
        if step == "select":
            mode = s["mode"]
            if not is_admin:
                home(chat)
                return
            try:
                pid = int(t.split(" · ")[0].lstrip("#"))
                p = project(pid)
            except ValueError:
                p = None
            if not p:
                say(chat, "Выберите проект кнопкой или нажмите «Отмена».")
                return
            if mode == "delete":
                STATES[chat] = {"step": "confirm_delete", "pid": pid}
                say(chat, f"Удалить «{p['title']}»?", [["Да, удалить"], ["❌ Отмена"]])
                return
            STATES[chat] = {"step": "title", "pid": pid, "old_photo": p["photo"]}
            say(chat, f"Текущее название: {p['title']}\nВведите новое название:", CANCEL)
            return
        if not is_admin:
            home(chat)
            return
        if step == "confirm_delete":
            if t != "Да, удалить":
                say(chat, "Подтвердите удаление или нажмите «Отмена».")
                return
            with db() as c:
                c.execute("DELETE FROM projects WHERE id=?", (s["pid"],))
            say(chat, "Проект удалён.", ADMIN)
            STATES.pop(chat, None)
            return
        if step == "title":
            if not t or len(t) > 80:
                say(chat, "Название: от 1 до 80 символов.")
                return
            s.update(title=t, step="description")
            say(chat, "Введите описание проекта (до 2500 символов):", CANCEL)
            return
        if step == "description":
            if not t or len(t) > 2500:
                say(chat, "Введите описание от 1 до 2500 символов.")
                return
            s.update(description=t, step="url")
            say(chat, "Введите ссылку https://… или «Пропустить».", [["Пропустить"], ["❌ Отмена"]])
            return
        if step == "url":
            if t != "Пропустить" and not valid_project_url(t):
                say(chat, "Нужна корректная ссылка или кнопка «Пропустить».")
                return
            s.update(url="" if t == "Пропустить" else t, step="photo")
            rows = [["Без фото"], ["❌ Отмена"]]
            if s.get("old_photo"):
                rows.insert(0, ["Оставить прежнее фото"])
            say(chat, "Пришлите скриншот проекта как фотографию или выберите кнопку.", rows)
            return
        if step == "photo":
            if m.get("photo"):
                save_project(chat, s, m["photo"][-1]["file_id"])
            elif t == "Без фото":
                save_project(chat, s, "")
            elif t == "Оставить прежнее фото" and s.get("old_photo"):
                save_project(chat, s, s["old_photo"])
            else:
                say(chat, "Пришлите фотографию или нажмите «Без фото».")
            return
        if step == "field":
            if t not in FIELDS:
                say(chat, "Выберите раздел кнопкой.")
                return
            s.update(step="value", key=FIELDS[t])
            say(chat, f"Сейчас:\n{get_setting(s['key'])}\n\nВведите новый текст (до 3000 символов):", CANCEL)
            return
        if step == "value":
            if not t or len(t) > 3000:
                say(chat, "Введите текст от 1 до 3000 символов.")
                return
            with db() as c:
                c.execute("UPDATE settings SET value=? WHERE key=?", (t, s["key"]))
            STATES.pop(chat, None)
            say(chat, "✅ Изменения сохранены.", ADMIN)
            return

    public = {"💰 Услуги и цены": "prices", "📞 Связаться": "contact"}
    if t in public:
        say(chat, get_setting(public[t]), MENU)
    elif t == "💼 Портфолио":
        catalog(chat)
    elif t == "📝 Заказать проект":
        STATES[chat] = {"step": "order"}
        say(chat, "Расскажите о проекте: что нужно сделать, желаемые сроки и бюджет (если известен).\n"
                  "Заявка и ваш Telegram-профиль будут переданы Кириллу. Не отправляйте пароли или платёжные данные.", CANCEL)
    elif is_admin and t == "➕ Добавить проект":
        STATES[chat] = {"step": "title"}
        say(chat, "Введите название нового проекта:", CANCEL)
    elif is_admin and t == "✏️ Редактировать проект":
        catalog(chat, "edit")
    elif is_admin and t == "🗑 Удалить проект":
        catalog(chat, "delete")
    elif is_admin and t == "✏️ Настройки профиля":
        STATES[chat] = {"step": "field"}
        say(chat, "Какой раздел изменить?", [[k] for k in FIELDS] + CANCEL)
    elif is_admin and t == "📥 Последние заявки":
        with db() as c:
            orders = c.execute("SELECT * FROM orders ORDER BY id DESC LIMIT 10").fetchall()
        if not orders:
            say(chat, "Заявок пока нет.", ADMIN)
        for o in orders:
            contact = "@" + o["username"] if o["username"] else f"ID: {o['user_id']}"
            say(chat, f"Заявка №{o['id']} · {o['created']} UTC\n{o['name']} · {contact}\n\n{o['task']}", ADMIN)
    else:
        say(chat, "Выберите действие в меню. Для владельца: /admin.", MENU)

def main():
    global TOKEN, ADMIN_ID
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    interactive = sys.stdin.isatty()
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token and interactive:
        token = getpass("Токен бота (ввод скрыт): ").strip()
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise SystemExit("Укажите действующий токен в переменной BOT_TOKEN.")
    admin_id = os.getenv("ADMIN_ID", "").strip()
    if not admin_id and interactive:
        admin_id = input("Ваш числовой Telegram ID (0 — режим определения ID): ").strip()
    if not re.fullmatch(r"[0-9]{1,16}", admin_id):
        raise SystemExit("Укажите числовой Telegram ID владельца в переменной ADMIN_ID.")
    TOKEN, ADMIN_ID = token, int(admin_id)
    if os.name == "posix":
        os.umask(0o077)
    init_db()
    try:
        me = api("getMe")
        # Для нового кода используем polling; старый webhook отключается.
        api("deleteWebhook", drop_pending_updates=False)
        api("setMyCommands", commands=[{"command": "start", "description": "Главное меню"},
            {"command": "id", "description": "Мой Telegram ID"}, {"command": "cancel", "description": "Отмена"}])
    except APIError as error:
        LOG.error("Не удалось запустить бота: %s", error)
        raise SystemExit(1) from None
    LOG.info("Запущен @%s", me["username"])
    offset = None
    while True:
        try:
            params = {"timeout": 25, "allowed_updates": ["message", "callback_query"]}
            if offset is not None:
                params["offset"] = offset
            for update in api("getUpdates", **params):
                try:
                    if "message" in update:
                        if ADMIN_ID == 0:
                            m = update["message"]
                            if m["chat"]["type"] == "private":
                                say(m["chat"]["id"], f"Ваш Telegram ID: {m['from']['id']}. Бот ещё настраивается.")
                        else:
                            message(update["message"])
                    elif ADMIN_ID and "callback_query" in update:
                        project_callback(update["callback_query"])
                except (APIError, sqlite3.Error) as error:
                    LOG.warning("Обработка сообщения: %s", error)
                offset = update["update_id"] + 1
        except APIError as error:
            LOG.warning("%s; повтор через 5 секунд. HTTP 409: проверьте, не запущена ли другая копия бота.", error)
            time.sleep(5)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nБот остановлен.")


import asyncio
import os
import re
import time
from datetime import datetime

import aiosqlite

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    ReplyKeyboardMarkup,
    KeyboardButton,
    BotCommand,
)
from aiogram.exceptions import TelegramAPIError


# ==================================================
# НАСТРОЙКИ
# ==================================================

TOKEN = os.getenv("BOT_TOKEN")
DB_PATH = os.getenv("DB_PATH", "promo_bot.db")

CREATOR_IDS = {
    1538418594,
    920955264,
}

INITIAL_ADMINS = set(CREATOR_IDS)
ADMIN_IDS = set(INITIAL_ADMINS)

COOLDOWN_SECONDS = 60

if not TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN в Railway Variables")

bot = Bot(token=TOKEN)
dp = Dispatcher(storage=MemoryStorage())


# ==================================================
# СЕРВЕРЫ GTA 5 RP
# ==================================================

SERVERS = [
    "BLAINE",
    "MIRROR",
    "CHILIAD",
    "MURRIETA",
    "REDWOOD",
    "ROCKFORD",
    "ECLIPSE",
    "DOWNTOWN",
]


def servers_keyboard():
    buttons = []

    for i in range(0, len(SERVERS), 2):
        buttons.append([
            InlineKeyboardButton(
                text=f"🟣 {SERVERS[i]}",
                callback_data=f"server:{SERVERS[i]}"
            ),
            InlineKeyboardButton(
                text=f"🟣 {SERVERS[i + 1]}",
                callback_data=f"server:{SERVERS[i + 1]}"
            )
        ])

    buttons.append([
        InlineKeyboardButton(
            text="✖️ ОТМЕНА",
            callback_data="server_cancel"
        )
    ])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


# ==================================================
# СОСТОЯНИЯ
# ==================================================

class ApplicationForm(StatesGroup):
    photo = State()
    static = State()
    server = State()


class AdminForm(StatesGroup):
    reason = State()
    search = State()


# ==================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# ==================================================

def is_creator(user_id: int) -> bool:
    return user_id in CREATOR_IDS


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS or is_creator(user_id)


def now():
    return datetime.now().strftime("%d.%m.%Y %H:%M:%S")


def user_label(username, user_id):
    return f"@{username}" if username else f"ID: {user_id}"


async def get_admin_name(user_id):
    try:
        chat = await bot.get_chat(user_id)

        if chat.username:
            return f"@{chat.username}"

        full_name = " ".join(
            part for part in (
                getattr(chat, "first_name", None),
                getattr(chat, "last_name", None),
            )
            if part
        )

        if full_name:
            return full_name

    except TelegramAPIError:
        pass

    return str(user_id)


async def update_admins():
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("SELECT user_id FROM admins")
        rows = await cursor.fetchall()

    ADMIN_IDS.clear()
    ADMIN_IDS.update(INITIAL_ADMINS)
    ADMIN_IDS.update(row[0] for row in rows)


async def notify_creator(text):
    for creator_id in CREATOR_IDS:
        try:
            await bot.send_message(creator_id, text)
        except TelegramAPIError:
            pass


# ==================================================
# АНТИСПАМ И ЗАЩИТА ОТ ПОВТОРНЫХ ЗАЯВОК
# ==================================================

async def has_pending_application(user_id):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            SELECT id
            FROM applications
            WHERE user_id = ? AND status = ?
            LIMIT 1
            """,
            (user_id, "На рассмотрении")
        )

        return await cursor.fetchone() is not None


async def check_cooldown(user_id):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            SELECT last_attempt
            FROM user_cooldowns
            WHERE user_id = ?
            """,
            (user_id,)
        )

        row = await cursor.fetchone()

    if row is None:
        return True, 0

    remaining = COOLDOWN_SECONDS - (time.time() - row[0])

    if remaining > 0:
        return False, int(remaining) + 1

    return True, 0


async def set_cooldown(user_id):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT OR REPLACE INTO user_cooldowns
            (user_id, last_attempt)
            VALUES (?, ?)
            """,
            (user_id, time.time())
        )

        await db.commit()


# ==================================================
# НАСТРОЙКИ ПРИЁМА ЗАЯВОК
# ==================================================

async def get_applications_enabled():
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT value FROM settings WHERE key = ?",
            ("applications_enabled",)
        )
        row = await cursor.fetchone()

    return row is None or row[0] == "1"


async def set_applications_enabled(enabled: bool):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT OR REPLACE INTO settings (key, value)
            VALUES (?, ?)
            """,
            ("applications_enabled", "1" if enabled else "0")
        )

        await db.commit()


# ==================================================
# РАБОТА С ЗАЯВКАМИ
# ==================================================

async def get_application(app_id):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row

        cursor = await db.execute(
            "SELECT * FROM applications WHERE id = ?",
            (app_id,)
        )

        return await cursor.fetchone()


async def log_action(admin_id, app_id, action, reason=None):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO action_logs
            (admin_id, app_id, action, reason, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (admin_id, app_id, action, reason, now())
        )

        await db.commit()


# ==================================================
# ГЛАВНОЕ МЕНЮ
# ==================================================

def get_main_keyboard(user_id):
    keyboard = []

    if is_creator(user_id):
        keyboard.append([
            KeyboardButton(text="👑 Панель создателя")
        ])
    elif is_admin(user_id):
        keyboard.append([
            KeyboardButton(text="🛠 Панель администратора")
        ])

    keyboard.extend([
        [KeyboardButton(text="🎟 Новая заявка")],
        [KeyboardButton(text="📋 Мои заявки")],
        [KeyboardButton(text="❌ Отмена")],
    ])

    return ReplyKeyboardMarkup(
        keyboard=keyboard,
        resize_keyboard=True
    )


# ==================================================
# ПОДТВЕРЖДЕНИЕ ДЕЙСТВИЙ
# ==================================================

def confirm_action_keyboard(action, app_id):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Да, подтвердить",
                    callback_data=f"confirm_{action}:{app_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    text="✖️ Отмена",
                    callback_data=f"cancel_confirm:{app_id}"
                )
            ]
        ]
    )


# ==================================================
# ПАНЕЛИ
# ==================================================

def admin_panel_keyboard():
    buttons = [
        [InlineKeyboardButton(
            text="🟣 Заявки на рассмотрении",
            callback_data="panel_applications"
        )],
        [InlineKeyboardButton(
            text="📊 Статистика",
            callback_data="panel_stats"
        )],
        [InlineKeyboardButton(
            text="🔎 Поиск заявок",
            callback_data="panel_search"
        )],
        [InlineKeyboardButton(
            text="📜 История действий",
            callback_data="panel_history"
        )],
        [InlineKeyboardButton(
            text="👮 Администраторы",
            callback_data="panel_admins"
        )],
        [InlineKeyboardButton(
            text="⬅️ Закрыть панель",
            callback_data="panel_close"
        )]
    ]

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def creator_panel_keyboard():
    buttons = [
        [InlineKeyboardButton(
            text="🟣 Заявки на рассмотрении",
            callback_data="panel_applications"
        )],
        [InlineKeyboardButton(
            text="📊 Статистика",
            callback_data="panel_stats"
        )],
        [InlineKeyboardButton(
            text="🔎 Поиск заявок",
            callback_data="panel_search"
        )],
        [InlineKeyboardButton(
            text="📜 История действий",
            callback_data="panel_history"
        )],
        [InlineKeyboardButton(
            text="👮 Администраторы",
            callback_data="panel_admins"
        )],
        [InlineKeyboardButton(
            text="⚙️ Управление администраторами",
            callback_data="panel_manage"
        )],
        [InlineKeyboardButton(
            text="⚙️ Приём заявок",
            callback_data="applications_control"
        )],
        [InlineKeyboardButton(
            text="⬅️ Закрыть панель",
            callback_data="panel_close"
        )]
    ]

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def get_panel_keyboard(user_id):
    if is_creator(user_id):
        return creator_panel_keyboard()

    return admin_panel_keyboard()


def admin_keyboard(app_id):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="👁 Посмотреть заявку",
                    callback_data=f"view:{app_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    text="✅ Одобрить",
                    callback_data=f"approve:{app_id}"
                ),
                InlineKeyboardButton(
                    text="❌ Отказать",
                    callback_data=f"reject:{app_id}"
                )
            ]
        ]
    )


def applications_control_keyboard(enabled):
    button_text = (
        "🔴 Отключить приём заявок"
        if enabled
        else "🟢 Включить приём заявок"
    )

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=button_text,
                    callback_data="toggle_applications"
                )
            ],
            [
                InlineKeyboardButton(
                    text="⬅️ Назад",
                    callback_data="back_admin_panel"
                )
            ]
        ]
    )


# ==================================================
# БАЗА ДАННЫХ
# ==================================================

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS applications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                username TEXT,
                static TEXT,
                server TEXT,
                media_type TEXT,
                file_id TEXT,
                status TEXT DEFAULT 'На рассмотрении',
                reason TEXT,
                created_at TEXT
            )
            """
        )

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS admins (
                user_id INTEGER PRIMARY KEY
            )
            """
        )

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS action_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_id INTEGER NOT NULL,
                app_id INTEGER,
                action TEXT NOT NULL,
                reason TEXT,
                created_at TEXT
            )
            """
        )

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS user_cooldowns (
                user_id INTEGER PRIMARY KEY,
                last_attempt REAL NOT NULL
            )
            """
        )

        await db.execute(
            """
            INSERT OR IGNORE INTO settings (key, value)
            VALUES ('applications_enabled', '1')
            """
        )

        for admin_id in INITIAL_ADMINS:
            await db.execute(
                "INSERT OR IGNORE INTO admins (user_id) VALUES (?)",
                (admin_id,)
            )

        await db.commit()

    await update_admins()


# ==================================================
# СТАРТ
# ==================================================

@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()

    await message.answer(
        "🟣 GTA 5 RP | PROMO PAYMENTS\n\n"
        "Добро пожаловать!\n\n"
        "💰 Здесь можно отправить заявку на выплату "
        "за свой промокод и отслеживать её статус.\n\n"
        "⬛ Выберите нужный пункт меню:",
        reply_markup=get_main_keyboard(message.from_user.id)
    )


@dp.message(Command("help"))
async def help_command(message: Message):
    text = (
        "🟣 ПОМОЩЬ\n\n"
        "/start — главное меню\n"
        "/new — новая заявка\n"
        "/my — мои заявки\n"
        "/cancel — отменить действие\n"
        "/myid — узнать Telegram ID\n"
        "/help — помощь"
    )

    if is_admin(message.from_user.id):
        text += (
            "\n\n🛠 КОМАНДЫ АДМИНИСТРАТОРА\n"
            "/admin — панель администратора\n"
            "/admins — список администраторов\n"
            "/search — поиск заявок\n"
            "/history — история действий"
        )

    if is_creator(message.from_user.id):
        text += (
            "\n\n👑 КОМАНДЫ СОЗДАТЕЛЯ\n"
            "/addadmin ID — добавить администратора\n"
            "/removeadmin ID — удалить администратора"
        )

    await message.answer(text)


@dp.message(Command("myid"))
async def myid(message: Message):
    await message.answer(
        f"🟣 Твой Telegram ID: {message.from_user.id}"
    )


# ==================================================
# ОТМЕНА
# ==================================================

@dp.message(Command("cancel"))
@dp.message(F.text == "❌ Отмена")
async def cancel(message: Message, state: FSMContext):
    await state.clear()

    await message.answer(
        "⬛ 🟣 Действие отменено.",
        reply_markup=get_main_keyboard(message.from_user.id)
    )


# ==================================================
# ОТКРЫТИЕ ПАНЕЛЕЙ
# ==================================================

@dp.message(F.text == "👑 Панель создателя")
async def open_creator_panel(message: Message, state: FSMContext):
    if not is_creator(message.from_user.id):
        await message.answer("⛔ Нет доступа.")
        return

    await state.clear()

    await message.answer(
        "⬛ 🟣 ПАНЕЛЬ СОЗДАТЕЛЯ\n\n"
        "Полное управление ботом:",
        reply_markup=creator_panel_keyboard()
    )


@dp.message(F.text == "🛠 Панель администратора")
async def open_admin_panel_button(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Нет доступа.")
        return

    await state.clear()

    title = (
        "👑 ПАНЕЛЬ СОЗДАТЕЛЯ"
        if is_creator(message.from_user.id)
        else "🛠 ПАНЕЛЬ АДМИНИСТРАТОРА"
    )

    await message.answer(
        "⬛ 🟣 " + title + "\n\nВыбери нужный раздел:",
        reply_markup=get_panel_keyboard(message.from_user.id)
    )


@dp.message(Command("admin"))
async def admin_panel_command(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ У тебя нет доступа к панели.")
        return

    await state.clear()

    title = (
        "👑 ПАНЕЛЬ СОЗДАТЕЛЯ"
        if is_creator(message.from_user.id)
        else "🛠 ПАНЕЛЬ АДМИНИСТРАТОРА"
    )

    await message.answer(
        "⬛ 🟣 " + title + "\n\nВыбери нужный раздел:",
        reply_markup=get_panel_keyboard(message.from_user.id)
    )


@dp.callback_query(F.data == "panel_close")
async def close_admin_panel(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await callback.message.delete()
    await callback.answer("Панель закрыта.")


@dp.callback_query(F.data == "back_admin_panel")
async def back_admin_panel(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    title = (
        "👑 ПАНЕЛЬ СОЗДАТЕЛЯ"
        if is_creator(callback.from_user.id)
        else "🛠 ПАНЕЛЬ АДМИНИСТРАТОРА"
    )

    await callback.message.edit_text(
        "⬛ 🟣 " + title,
        reply_markup=get_panel_keyboard(callback.from_user.id)
    )

    await callback.answer()


# ==================================================
# ПРИЁМ ЗАЯВОК
# ==================================================

@dp.callback_query(F.data == "applications_control")
async def applications_control(callback: CallbackQuery):
    if not is_creator(callback.from_user.id):
        await callback.answer("⛔ Только создатели.", show_alert=True)
        return

    enabled = await get_applications_enabled()

    text = (
        "🟢 ПРИЁМ ЗАЯВОК ВКЛЮЧЁН\n\n"
        "Пользователи могут отправлять заявки."
        if enabled
        else
        "🔴 ПРИЁМ ЗАЯВОК ОТКЛЮЧЁН\n\n"
        "Новые заявки временно не принимаются."
    )

    await callback.message.edit_text(
        text,
        reply_markup=applications_control_keyboard(enabled)
    )

    await callback.answer()


@dp.callback_query(F.data == "toggle_applications")
async def toggle_applications(callback: CallbackQuery):
    if not is_creator(callback.from_user.id):
        await callback.answer("⛔ Нет доступа.", show_alert=True)
        return

    enabled = await get_applications_enabled()
    new_status = not enabled

    await set_applications_enabled(new_status)

    text = (
        "🟢 ПРИЁМ ЗАЯВОК ВКЛЮЧЁН"
        if new_status
        else "🔴 ПРИЁМ ЗАЯВОК ОТКЛЮЧЁН"
    )

    await callback.message.edit_text(
        text,
        reply_markup=applications_control_keyboard(new_status)
    )

    await callback.answer("Настройки сохранены.")
    await notify_creator(text)


# ==================================================
# АДМИНИСТРАТОРЫ
# ==================================================

@dp.callback_query(F.data == "panel_manage")
async def panel_manage(callback: CallbackQuery):
    if not is_creator(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await callback.message.answer(
        "⬛ 🟣 УПРАВЛЕНИЕ АДМИНИСТРАТОРАМИ\n\n"
        "/addadmin ID — добавить администратора\n"
        "/removeadmin ID — удалить администратора\n"
        "/admins — список администраторов"
    )

    await callback.answer()


async def send_admin_list(message):
    lines = ["🟣 АДМИНИСТРАТОРЫ БОТА:\n"]

    for admin_id in sorted(ADMIN_IDS):
        name = await get_admin_name(admin_id)

        if is_creator(admin_id):
            lines.append(f"👑 {name} — создатель")
        else:
            lines.append(f"🛡 {name}")

    await message.answer("\n".join(lines))


@dp.callback_query(F.data == "panel_admins")
async def panel_admins(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await send_admin_list(callback.message)
    await callback.answer()


@dp.message(Command("admins"))
async def admins_list(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Нет доступа.")
        return

    await send_admin_list(message)


@dp.message(Command("addadmin"))
async def add_admin(message: Message):
    if not is_creator(message.from_user.id):
        await message.answer(
            "⛔ Только создатели могут добавлять администраторов."
        )
        return

    parts = (message.text or "").split()

    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Использование: /addadmin ID")
        return

    new_id = int(parts[1])

    if new_id in ADMIN_IDS:
        await message.answer("Этот пользователь уже администратор.")
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO admins (user_id) VALUES (?)",
            (new_id,)
        )
        await db.commit()

    await update_admins()

    await message.answer(f"🟣 Администратор {new_id} добавлен.")

    try:
        await bot.send_message(
            new_id,
            "🛡 Тебя добавили в администраторы бота. Напиши /start."
        )
    except TelegramAPIError:
        await message.answer(
            "Пользователь должен сначала открыть бота и нажать /start."
        )

    await log_action(
        message.from_user.id,
        None,
        f"Добавлен администратор {new_id}"
    )


@dp.message(Command("removeadmin"))
async def remove_admin(message: Message):
    if not is_creator(message.from_user.id):
        await message.answer(
            "⛔ Только создатели могут удалять администраторов."
        )
        return

    parts = (message.text or "").split()

    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Использование: /removeadmin ID")
        return

    remove_id = int(parts[1])

    if is_creator(remove_id):
        await message.answer("Нельзя удалить создателя.")
        return

    if remove_id not in ADMIN_IDS:
        await message.answer("Этот пользователь не администратор.")
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "DELETE FROM admins WHERE user_id = ?",
            (remove_id,)
        )
        await db.commit()

    await update_admins()

    await message.answer(f"🟣 Администратор {remove_id} удалён.")

    try:
        await bot.send_message(
            remove_id,
            "Твои права администратора были сняты."
        )
    except TelegramAPIError:
        pass

    await log_action(
        message.from_user.id,
        None,
        f"Удалён администратор {remove_id}"
    )


# ==================================================
# СТАТИСТИКА
# ==================================================

async def get_statistics():
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            SELECT status, COUNT(*)
            FROM applications
            GROUP BY status
            """
        )
        rows = await cursor.fetchall()

        cursor = await db.execute(
            "SELECT COUNT(*) FROM applications"
        )
        total = (await cursor.fetchone())[0]

    stats = {status: count for status, count in rows}

    return (
        total,
        stats.get("На рассмотрении", 0),
        stats.get("Одобрена", 0),
        stats.get("Отклонена", 0)
    )


@dp.callback_query(F.data == "panel_stats")
async def panel_stats(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    total, pending, approved, rejected = await get_statistics()

    await callback.message.answer(
        "⬛ 🟣 СТАТИСТИКА\n\n"
        f"📨 Всего заявок: {total}\n"
        f"⏳ На рассмотрении: {pending}\n"
        f"✅ Одобрено: {approved}\n"
        f"❌ Отклонено: {rejected}"
    )

    await callback.answer()


# ==================================================
# ЗАЯВКИ НА РАССМОТРЕНИИ
# ==================================================

@dp.callback_query(F.data == "panel_applications")
async def panel_applications(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row

        cursor = await db.execute(
            """
            SELECT *
            FROM applications
            WHERE status = ?
            ORDER BY id DESC
            LIMIT 10
            """,
            ("На рассмотрении",)
        )

        rows = await cursor.fetchall()

    if not rows:
        await callback.message.answer("📭 Нет заявок на рассмотрении.")
        await callback.answer()
        return

    await callback.message.answer(
        f"🟣 Заявки на рассмотрении: {len(rows)}"
    )

    for row in rows:
        caption = (
            f"🟣 ЗАЯВКА №{row['id']}\n\n"
            f"👤 Пользователь: {user_label(row['username'], row['user_id'])}\n"
            f"🔢 Статик: {row['static']}\n"
            f"🌐 Сервер: {row['server']}\n"
            f"📅 Дата: {row['created_at']}\n"
            f"📌 Статус: {row['status']}"
        )

        try:
            if row["media_type"] == "photo":
                await bot.send_photo(
                    callback.from_user.id,
                    row["file_id"],
                    caption=caption,
                    reply_markup=admin_keyboard(row["id"])
                )
            else:
                await bot.send_video(
                    callback.from_user.id,
                    row["file_id"],
                    caption=caption,
                    reply_markup=admin_keyboard(row["id"])
                )

        except TelegramAPIError:
            pass

    await callback.answer()


# ==================================================
# ПОИСК
# ==================================================

@dp.callback_query(F.data == "panel_search")
async def panel_search(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await state.clear()
    await state.set_state(AdminForm.search)

    await callback.message.answer(
        "🔎 Введи номер заявки, статик или Telegram ID.\n"
        "Для отмены отправь /cancel."
    )

    await callback.answer()


@dp.message(Command("search"))
async def search_start(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Нет доступа.")
        return

    await state.clear()
    await state.set_state(AdminForm.search)

    await message.answer(
        "🔎 Введи номер заявки, статик или Telegram ID.\n"
        "Для отмены отправь /cancel."
    )


@dp.message(AdminForm.search)
async def search_application(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    query = message.text.strip() if message.text else ""

    if not query:
        await message.answer("Введи текст для поиска.")
        return

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row

        if query.isdigit():
            cursor = await db.execute(
                """
                SELECT *
                FROM applications
                WHERE id = ? OR static = ? OR user_id = ?
                ORDER BY id DESC
                LIMIT 10
                """,
                (int(query), query, int(query))
            )
        else:
            cursor = await db.execute(
                """
                SELECT *
                FROM applications
                WHERE static = ?
                ORDER BY id DESC
                LIMIT 10
                """,
                (query,)
            )

        rows = await cursor.fetchall()

    await state.clear()

    if not rows:
        await message.answer("Ничего не найдено.")
        return

    for row in rows:
        await message.answer(
            f"🟣 Заявка №{row['id']}\n"
            f"Пользователь: {row['user_id']}\n"
            f"Статик: {row['static']}\n"
            f"Сервер: {row['server']}\n"
            f"Статус: {row['status']}",
            reply_markup=(
                admin_keyboard(row["id"])
                if row["status"] == "На рассмотрении"
                else None
            )
        )


# ==================================================
# ИСТОРИЯ ДЕЙСТВИЙ
# ==================================================

async def get_action_history():
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            SELECT admin_id, app_id, action, reason, created_at
            FROM action_logs
            ORDER BY id DESC
            LIMIT 20
            """
        )

        return await cursor.fetchall()


def format_history(rows):
    if not rows:
        return "📜 История действий пока пуста."

    text = "⬛ 🟣 ИСТОРИЯ ДЕЙСТВИЙ\n\n"

    for admin_id, app_id, action, reason, created_at in rows:
        text += (
            f"👮 Администратор: {admin_id}\n"
            f"📋 Заявка: {app_id if app_id else '—'}\n"
            f"Действие: {action}\n"
            f"📅 Дата: {created_at}\n"
        )

        if reason:
            text += f"Причина: {reason}\n"

        text += "\n"

    return text


@dp.callback_query(F.data == "panel_history")
async def panel_history(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    rows = await get_action_history()
    await callback.message.answer(format_history(rows))
    await callback.answer()


@dp.message(Command("history"))
async def action_history(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Нет доступа.")
        return

    rows = await get_action_history()
    await message.answer(format_history(rows))


# ==================================================
# НОВАЯ ЗАЯВКА
# ==================================================

@dp.message(Command("new"))
@dp.message(F.text == "🎟 Новая заявка")
async def new_application(message: Message, state: FSMContext):
    user_id = message.from_user.id

    enabled = await get_applications_enabled()

    if not enabled:
        await message.answer(
            "🔴 Приём заявок временно отключён.\n\n"
            "Попробуй позже."
        )
        return

    if await has_pending_application(user_id):
        await message.answer(
            "🟣 У тебя уже есть заявка на рассмотрении.\n\n"
            "Дождись решения администрации. "
            "Отправить ещё одну заявку пока нельзя."
        )
        return

    allowed, remaining = await check_cooldown(user_id)

    if not allowed:
        await message.answer(
            f"🚫 Не так быстро!\n\n"
            f"Повтори попытку через {remaining} сек."
        )
        return

    await set_cooldown(user_id)

    await state.clear()
    await state.set_state(ApplicationForm.photo)

    await message.answer(
        "⬛ 🟣 НОВАЯ ЗАЯВКА\n\n"
        "📷 Отправь фото или видео подтверждения."
    )


@dp.message(ApplicationForm.photo, F.photo)
async def receive_photo(message: Message, state: FSMContext):
    await state.update_data(
        media_type="photo",
        file_id=message.photo[-1].file_id
    )

    await state.set_state(ApplicationForm.static)

    await message.answer(
        "🟣 Фото получено!\n\n"
        "🔢 Введи свой статик (только цифры)."
    )


@dp.message(ApplicationForm.photo, F.video)
async def receive_video(message: Message, state: FSMContext):
    await state.update_data(
        media_type="video",
        file_id=message.video.file_id
    )

    await state.set_state(ApplicationForm.static)

    await message.answer(
        "🟣 Видео получено!\n\n"
        "🔢 Введи свой статик (только цифры)."
    )


@dp.message(ApplicationForm.photo)
async def invalid_media(message: Message):
    await message.answer("Отправь именно фото или видео.")


@dp.message(ApplicationForm.static)
async def receive_static(message: Message, state: FSMContext):
    static = message.text.strip() if message.text else ""

    if not re.fullmatch(r"\d+", static):
        await message.answer(
            "🟣 Статик должен содержать только цифры."
        )
        return

    await state.update_data(static=static)
    await state.set_state(ApplicationForm.server)

    await message.answer(
        "⬛ 🟣 GTA 5 RP\n\n"
        "╔══════════════════╗\n"
        "      ВЫБОР СЕРВЕРА\n"
        "╚══════════════════╝\n\n"
        "🌐 Выбери сервер для своей заявки:",
        reply_markup=servers_keyboard()
    )


@dp.message(ApplicationForm.server)
async def invalid_server_input(message: Message):
    await message.answer("🟣 Выбери сервер кнопкой ниже.")


# ==================================================
# ВЫБОР СЕРВЕРА И СОХРАНЕНИЕ ЗАЯВКИ
# ==================================================

@dp.callback_query(
    ApplicationForm.server,
    F.data.startswith("server:")
)
async def receive_server(callback: CallbackQuery, state: FSMContext):
    server = callback.data.split(":", 1)[1]

    if server not in SERVERS:
        await callback.answer("Неизвестный сервер.", show_alert=True)
        return

    enabled = await get_applications_enabled()

    if not enabled:
        await state.clear()
        await callback.message.edit_text(
            "🔴 Приём заявок временно отключён."
        )
        await callback.answer()
        return

    data = await state.get_data()

    if not all(key in data for key in ("static", "media_type", "file_id")):
        await state.clear()
        await callback.message.edit_text(
            "⚠️ Данные заявки потеряны. Начни заново через /new."
        )
        await callback.answer()
        return

    user_id = callback.from_user.id
    username = callback.from_user.username
    created_at = now()

    # Повторная проверка непосредственно перед сохранением.
    # BEGIN IMMEDIATE защищает от двух одновременных INSERT.
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("BEGIN IMMEDIATE")

        cursor = await db.execute(
            """
            SELECT id
            FROM applications
            WHERE user_id = ? AND status = ?
            LIMIT 1
            """,
            (user_id, "На рассмотрении")
        )

        existing = await cursor.fetchone()

        if existing:
            await db.rollback()
            await state.clear()

            await callback.message.edit_text(
                "🟣 У тебя уже есть заявка на рассмотрении.\n"
                "Дождись решения администрации."
            )

            await callback.answer(
                "Заявка уже существует.",
                show_alert=True
            )
            return

        cursor = await db.execute(
            """
            INSERT INTO applications
            (
                user_id, username, static, server,
                media_type, file_id, status, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                username,
                data["static"],
                server,
                data["media_type"],
                data["file_id"],
                "На рассмотрении",
                created_at
            )
        )

        app_id = cursor.lastrowid
        await db.commit()

    await state.clear()
    await callback.answer("Сервер выбран!")

    await callback.message.edit_text(
        "⬛ 🟣 ЗАЯВКА СОЗДАНА\n\n"
        f"🌐 Сервер: {server}\n"
        f"🔢 Статик: {data['static']}\n\n"
        f"📋 Номер заявки: №{app_id}\n"
        "⏳ Заявка отправлена администрации."
    )

    await callback.message.answer(
        "🟣 Возвращайся в главное меню:",
        reply_markup=get_main_keyboard(user_id)
    )

    caption = (
        f"🟣 НОВАЯ ЗАЯВКА №{app_id}\n\n"
        f"👤 Пользователь: {user_label(username, user_id)}\n"
        f"🔢 Статик: {data['static']}\n"
        f"🌐 Сервер: {server}\n"
        f"📅 Дата: {created_at}\n"
        f"📌 Статус: На рассмотрении"
    )

    for admin_id in list(ADMIN_IDS):
        try:
            if data["media_type"] == "photo":
                await bot.send_photo(
                    admin_id,
                    data["file_id"],
                    caption=caption,
                    reply_markup=admin_keyboard(app_id)
                )
            else:
                await bot.send_video(
                    admin_id,
                    data["file_id"],
                    caption=caption,
                    reply_markup=admin_keyboard(app_id)
                )

        except TelegramAPIError:
            pass

    await notify_creator(
        f"🟣 Создана новая заявка №{app_id}\n"
        f"Пользователь: {user_label(username, user_id)}\n"
        f"Статик: {data['static']}\n"
        f"Сервер: {server}"
    )


@dp.callback_query(F.data == "server_cancel")
async def cancel_server(callback: CallbackQuery, state: FSMContext):
    if await state.get_state() != ApplicationForm.server.state:
        await callback.answer("Выбор сервера уже завершён.")
        return

    await state.clear()

    await callback.message.edit_text(
        "⬛ 🟣 СОЗДАНИЕ ЗАЯВКИ ОТМЕНЕНО"
    )

    await callback.message.answer(
        "Ты вернулся в главное меню.",
        reply_markup=get_main_keyboard(callback.from_user.id)
    )

    await callback.answer("Заявка отменена.")


# ==================================================
# МОИ ЗАЯВКИ
# ==================================================

@dp.message(Command("my"))
@dp.message(F.text == "📋 Мои заявки")
async def my_applications(message: Message):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row

        cursor = await db.execute(
            """
            SELECT *
            FROM applications
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT 10
            """,
            (message.from_user.id,)
        )

        rows = await cursor.fetchall()

    if not rows:
        await message.answer("📭 У тебя пока нет заявок.")
        return

    text = "⬛ 🟣 ТВОИ ПОСЛЕДНИЕ ЗАЯВКИ\n\n"

    for row in rows:
        text += (
            f"📋 Заявка №{row['id']}\n"
            f"🔢 Статик: {row['static']}\n"
            f"🌐 Сервер: {row['server']}\n"
            f"📌 Статус: {row['status']}\n"
        )

        if row["reason"]:
            text += f"Причина отказа: {row['reason']}\n"

        text += "\n"

    await message.answer(text)


# ==================================================
# ПРОСМОТР ЗАЯВКИ
# ==================================================

@dp.callback_query(F.data.startswith("view:"))
async def view_application(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    try:
        app_id = int(callback.data.split(":")[1])
    except (ValueError, IndexError):
        await callback.answer("Неверный номер заявки.", show_alert=True)
        return

    row = await get_application(app_id)

    if not row:
        await callback.answer("Заявка не найдена.", show_alert=True)
        return

    text = (
        f"⬛ 🟣 ЗАЯВКА №{row['id']}\n\n"
        f"Пользователь: {user_label(row['username'], row['user_id'])}\n"
        f"Статик: {row['static']}\n"
        f"Сервер: {row['server']}\n"
        f"Статус: {row['status']}\n"
        f"Создана: {row['created_at']}"
    )

    if row["reason"]:
        text += f"\nПричина отказа: {row['reason']}"

    await callback.message.answer(text)
    await callback.answer()


# ==================================================
# ЗАПРОС ПОДТВЕРЖДЕНИЯ ОДОБРЕНИЯ
# ==================================================

@dp.callback_query(F.data.startswith("approve:"))
async def approve_application(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    try:
        app_id = int(callback.data.split(":")[1])
    except (ValueError, IndexError):
        await callback.answer("Неверный номер заявки.", show_alert=True)
        return

    row = await get_application(app_id)

    if not row or row["status"] != "На рассмотрении":
        await callback.answer(
            "Заявка уже обработана или не найдена.",
            show_alert=True
        )
        return

    await callback.message.answer(
        f"🟣 Подтвердить одобрение заявки №{app_id}?",
        reply_markup=confirm_action_keyboard("approve", app_id)
    )

    await callback.answer()


# ==================================================
# ПОДТВЕРЖДЁННОЕ ОДОБРЕНИЕ
# ==================================================

@dp.callback_query(F.data.startswith("confirm_approve:"))
async def confirm_approve_application(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    try:
        app_id = int(callback.data.split(":")[1])
    except (ValueError, IndexError):
        await callback.answer("Неверный номер заявки.", show_alert=True)
        return

    row = await get_application(app_id)

    if not row or row["status"] != "На рассмотрении":
        await callback.answer("Заявка уже обработана.", show_alert=True)
        return

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            UPDATE applications
            SET status = ?, reason = NULL
            WHERE id = ? AND status = ?
            """,
            ("Одобрена", app_id, "На рассмотрении")
        )

        await db.commit()

        if cursor.rowcount == 0:
            await callback.answer("Заявка уже обработана.", show_alert=True)
            return

    await log_action(callback.from_user.id, app_id, "Одобрена")

    admin_name = await get_admin_name(callback.from_user.id)

    try:
        await bot.send_message(
            row["user_id"],
            f"🟢 Твоя заявка №{app_id} одобрена администрацией!"
        )
    except TelegramAPIError:
        pass

    await notify_creator(
        f"🟢 Заявка №{app_id} одобрена.\n"
        f"Администратор: {admin_name}\n"
        f"Пользователь: {row['user_id']}"
    )

    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.answer("Заявка одобрена.")


# ==================================================
# ОТМЕНА ПОДТВЕРЖДЕНИЯ
# ==================================================

@dp.callback_query(F.data.startswith("cancel_confirm:"))
async def cancel_confirmation(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.answer("Действие отменено.")


# ==================================================
# ЗАПРОС ПОДТВЕРЖДЕНИЯ ОТКАЗА
# ==================================================

@dp.callback_query(F.data.startswith("reject:"))
async def reject_application(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    try:
        app_id = int(callback.data.split(":")[1])
    except (ValueError, IndexError):
        await callback.answer("Неверный номер заявки.", show_alert=True)
        return

    row = await get_application(app_id)

    if not row or row["status"] != "На рассмотрении":
        await callback.answer(
            "Заявка уже обработана или не найдена.",
            show_alert=True
        )
        return

    await callback.message.answer(
        f"🟣 Ты действительно хочешь отклонить заявку №{app_id}?",
        reply_markup=confirm_action_keyboard("reject", app_id)
    )

    await callback.answer()


# ==================================================
# ПОДТВЕРЖДЁННЫЙ ОТКАЗ
# ==================================================

@dp.callback_query(F.data.startswith("confirm_reject:"))
async def confirm_reject_application(
    callback: CallbackQuery,
    state: FSMContext
):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    try:
        app_id = int(callback.data.split(":")[1])
    except (ValueError, IndexError):
        await callback.answer("Неверный номер заявки.", show_alert=True)
        return

    row = await get_application(app_id)

    if not row or row["status"] != "На рассмотрении":
        await callback.answer("Заявка уже обработана.", show_alert=True)
        return

    await state.clear()
    await state.update_data(app_id=app_id)
    await state.set_state(AdminForm.reason)

    await callback.message.answer(
        f"🟣 Подтверждение получено.\n\n"
        f"Напиши причину отказа для заявки №{app_id}.\n\n"
        "Для отмены отправь /cancel."
    )

    await callback.answer("Подтверждено.")


# ==================================================
# СОХРАНЕНИЕ ПРИЧИНЫ ОТКАЗА
# ==================================================

@dp.message(AdminForm.reason)
async def reject_reason(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    reason = message.text.strip() if message.text else ""

    if not reason:
        await message.answer("Напиши причину текстом.")
        return

    data = await state.get_data()
    app_id = data.get("app_id")

    if not app_id:
        await state.clear()
        await message.answer("Не удалось определить заявку.")
        return

    row = await get_application(app_id)

    if not row or row["status"] != "На рассмотрении":
        await state.clear()
        await message.answer("Заявка уже обработана или не найдена.")
        return

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            UPDATE applications
            SET status = ?, reason = ?
            WHERE id = ? AND status = ?
            """,
            ("Отклонена", reason, app_id, "На рассмотрении")
        )

        await db.commit()

        if cursor.rowcount == 0:
            await state.clear()
            await message.answer("Заявка уже обработана.")
            return

    await log_action(
        message.from_user.id,
        app_id,
        "Отклонена",
        reason
    )

    admin_name = await get_admin_name(message.from_user.id)

    try:
        await bot.send_message(
            row["user_id"],
            f"❌ Твоя заявка №{app_id} отклонена.\n\n"
            f"Причина: {reason}\n\n"
            "Ты можешь отправить новую заявку."
        )
    except TelegramAPIError:
        pass

    await notify_creator(
        f"❌ Заявка №{app_id} отклонена.\n"
        f"Администратор: {admin_name}\n"
        f"Причина: {reason}"
    )

    await message.answer(
        f"🟣 Заявка №{app_id} отклонена."
    )

    await state.clear()


# ==================================================
# КОМАНДЫ TELEGRAM
# ==================================================

async def setup_commands():
    await bot.set_my_commands([
        BotCommand(command="start", description="Главное меню"),
        BotCommand(command="new", description="Новая заявка"),
        BotCommand(command="my", description="Мои заявки"),
        BotCommand(command="cancel", description="Отменить действие"),
        BotCommand(command="myid", description="Мой Telegram ID"),
        BotCommand(command="help", description="Помощь"),
    ])


# ==================================================
# ЗАПУСК
# ==================================================

async def main():
    await init_db()
    await setup_commands()

    print("GTA 5 RP Promo Bot запущен!")

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

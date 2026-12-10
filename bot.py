
import asyncio
import os
import re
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

CREATOR_ID = 1538418594

INITIAL_ADMINS = {
    1538418594,
    920955264,
}

DB_PATH = os.getenv("DB_PATH", "promo_bot.db")

if not TOKEN:
    raise RuntimeError(
        "Не задан BOT_TOKEN в Railway Variables"
    )

bot = Bot(token=TOKEN)

dp = Dispatcher(
    storage=MemoryStorage()
)

ADMIN_IDS = set(INITIAL_ADMINS)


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

def is_admin(user_id):
    return user_id in ADMIN_IDS


def now():
    return datetime.now().strftime(
        "%d.%m.%Y %H:%M:%S"
    )


def user_label(username, user_id):
    return (
        f"@{username}"
        if username
        else f"ID: {user_id}"
    )


async def get_applications_enabled():
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            SELECT value
            FROM settings
            WHERE key = ?
            """,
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
            (
                "applications_enabled",
                "1" if enabled else "0"
            )
        )

        await db.commit()


async def notify_creator(text):
    if CREATOR_ID not in ADMIN_IDS:
        return

    try:
        await bot.send_message(
            CREATOR_ID,
            text
        )
    except TelegramAPIError:
        pass


async def log_action(
    admin_id,
    app_id,
    action,
    reason=None,
):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO action_logs
            (admin_id, app_id, action, reason, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                admin_id,
                app_id,
                action,
                reason,
                now(),
            ),
        )

        await db.commit()


async def get_application(app_id):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row

        cursor = await db.execute(
            """
            SELECT *
            FROM applications
            WHERE id = ?
            """,
            (app_id,),
        )

        return await cursor.fetchone()


async def get_admin_name(user_id):
    try:
        chat = await bot.get_chat(user_id)

        if chat.username:
            return f"@{chat.username}"

        first_name = getattr(
            chat,
            "first_name",
            None,
        )

        last_name = getattr(
            chat,
            "last_name",
            None,
        )

        full_name = " ".join(
            part for part in (first_name, last_name)
            if part
        )

        if full_name:
            return full_name

    except TelegramAPIError:
        pass

    return str(user_id)


async def update_admins():
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT user_id FROM admins"
        )

        rows = await cursor.fetchall()

    ADMIN_IDS.clear()

    ADMIN_IDS.update(INITIAL_ADMINS)

    ADMIN_IDS.update(
        row[0] for row in rows
    )


# ==================================================
# КЛАВИАТУРЫ
# ==================================================

def get_main_keyboard(user_id):
    keyboard = [
        [
            KeyboardButton(
                text="🎟 Новая заявка"
            )
        ],
        [
            KeyboardButton(
                text="📋 Мои заявки"
            )
        ],
        [
            KeyboardButton(
                text="❌ Отмена"
            )
        ],
    ]

    if is_admin(user_id):
        keyboard.insert(
            0,
            [
                KeyboardButton(
                    text="🛠 Панель администратора"
                )
            ],
        )

    return ReplyKeyboardMarkup(
        keyboard=keyboard,
        resize_keyboard=True,
    )


def admin_keyboard(app_id):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Посмотреть заявку",
                    callback_data=f"view:{app_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="✅ Выдать",
                    callback_data=f"approve:{app_id}",
                ),
                InlineKeyboardButton(
                    text="❌ Отказать",
                    callback_data=f"reject:{app_id}",
                ),
            ],
        ]
    )


def applications_control_keyboard(enabled):
    if enabled:
        button_text = "🔴 Отключить приём заявок"
    else:
        button_text = "🟢 Включить приём заявок"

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
                    text="⬅️ Назад в панель",
                    callback_data="back_admin_panel"
                )
            ]
        ]
    )


def admin_panel_keyboard(user_id):
    buttons = [
        [
            InlineKeyboardButton(
                text="📨 Заявки на рассмотрении",
                callback_data="panel_applications",
            )
        ],
        [
            InlineKeyboardButton(
                text="📊 Статистика",
                callback_data="panel_stats",
            )
        ],
        [
            InlineKeyboardButton(
                text="🔎 Поиск заявок",
                callback_data="panel_search",
            )
        ],
        [
            InlineKeyboardButton(
                text="📜 История действий",
                callback_data="panel_history",
            )
        ],
        [
            InlineKeyboardButton(
                text="👮 Администраторы",
                callback_data="panel_admins",
            )
        ],
    ]

    if user_id == CREATOR_ID:
        buttons.append(
            [
                InlineKeyboardButton(
                    text="⚙️ Управление администраторами",
                    callback_data="panel_manage",
                )
            ]
        )

        buttons.append(
            [
                InlineKeyboardButton(
                    text="⚙️ Управление приёмом заявок",
                    callback_data="applications_control",
                )
            ]
        )

    buttons.append(
        [
            InlineKeyboardButton(
                text="⬅️ Закрыть панель",
                callback_data="panel_close",
            )
        ]
    )

    return InlineKeyboardMarkup(
        inline_keyboard=buttons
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

        # Настройки бота
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )

        # По умолчанию приём заявок включён.
        # INSERT OR IGNORE не перезаписывает
        # уже сохранённую настройку.
        await db.execute(
            """
            INSERT OR IGNORE INTO settings (key, value)
            VALUES ('applications_enabled', '1')
            """
        )

        for admin_id in INITIAL_ADMINS:
            await db.execute(
                """
                INSERT OR IGNORE INTO admins (user_id)
                VALUES (?)
                """,
                (admin_id,),
            )

        await db.commit()

    await update_admins()


# ==================================================
# СТАРТ И СПРАВКА
# ==================================================

@dp.message(CommandStart())
async def start(
    message: Message,
    state: FSMContext,
):
    await state.clear()

    await message.answer(
        "👋 Добро пожаловать!\n\n"
        "Рады видеть тебя в нашем боте! 🎟\n\n"
        "Здесь ты можешь подать заявку на получение выплаты "
        "за промокод, отправить подтверждение и следить "
        "за статусом своей заявки.\n\n"
        "📋 Как это работает:\n"
        "1. Нажми «Новая заявка».\n"
        "2. Отправь фото или видео подтверждения.\n"
        "3. Укажи статик и название сервера.\n"
        "4. Дождись решения администратора.\n\n"
        "⏳ Заявки обрабатываются администрацией.\n\n"
        "Удачи! 🍀",
        reply_markup=get_main_keyboard(
            message.from_user.id
        ),
    )


@dp.message(Command("help"))
async def help_command(message: Message):
    text = (
        "📚 КОМАНДЫ БОТА\n\n"
        "/start — главное меню\n"
        "/new — новая заявка\n"
        "/my — мои заявки\n"
        "/cancel — отменить действие\n"
        "/help — список команд"
    )

    if is_admin(message.from_user.id):
        text += (
            "\n\n🛠 КОМАНДЫ АДМИНИСТРАТОРА\n"
            "/admin — панель администратора\n"
            "/admins — список администраторов\n"
            "/search — поиск заявок\n"
            "/history — история действий"
        )

    if message.from_user.id == CREATOR_ID:
        text += (
            "\n\n👑 КОМАНДЫ СОЗДАТЕЛЯ\n"
            "/addadmin ID — добавить администратора\n"
            "/removeadmin ID — удалить администратора"
        )

    await message.answer(text)


# ==================================================
# ОТМЕНА
# ==================================================

@dp.message(Command("cancel"))
@dp.message(F.text == "❌ Отмена")
async def cancel(
    message: Message,
    state: FSMContext,
):
    await state.clear()

    await message.answer(
        "Действие отменено.",
        reply_markup=get_main_keyboard(
            message.from_user.id
        ),
    )


# ==================================================
# ОТКРЫТИЕ ПАНЕЛИ
# ==================================================

@dp.message(F.text == "🛠 Панель администратора")
async def open_admin_panel_button(
    message: Message,
    state: FSMContext,
):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Нет доступа.")
        return

    await state.clear()

    await message.answer(
        "🛠 ПАНЕЛЬ АДМИНИСТРАТОРА\n\n"
        "Выбери нужный раздел:",
        reply_markup=admin_panel_keyboard(
            message.from_user.id
        ),
    )


@dp.message(Command("admin"))
async def admin_panel_command(
    message: Message,
    state: FSMContext,
):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Нет доступа.")
        return

    await state.clear()

    await message.answer(
        "🛠 ПАНЕЛЬ АДМИНИСТРАТОРА\n\n"
        "Выбери нужный раздел:",
        reply_markup=admin_panel_keyboard(
            message.from_user.id
        ),
    )


@dp.callback_query(F.data == "panel_close")
async def close_admin_panel(
    callback: CallbackQuery,
):
    if not is_admin(callback.from_user.id):
        await callback.answer(
            "Нет доступа.",
            show_alert=True,
        )
        return

    await callback.message.delete()
    await callback.answer("Панель закрыта.")


# ==================================================
# УПРАВЛЕНИЕ ПРИЁМОМ ЗАЯВОК
# ==================================================

@dp.callback_query(F.data == "applications_control")
async def applications_control(
    callback: CallbackQuery,
):
    if callback.from_user.id != CREATOR_ID:
        await callback.answer(
            "⛔ Только создатель может управлять приёмом заявок.",
            show_alert=True,
        )
        return

    enabled = await get_applications_enabled()

    if enabled:
        text = (
            "🟢 ПРИЁМ ЗАЯВОК ВКЛЮЧЁН\n\n"
            "Пользователи могут отправлять новые заявки."
        )
    else:
        text = (
            "🔴 ПРИЁМ ЗАЯВОК ОТКЛЮЧЁН\n\n"
            "Пользователи не могут отправлять новые заявки."
        )

    await callback.message.edit_text(
        text,
        reply_markup=applications_control_keyboard(enabled)
    )

    await callback.answer()


@dp.callback_query(F.data == "toggle_applications")
async def toggle_applications(
    callback: CallbackQuery,
):
    if callback.from_user.id != CREATOR_ID:
        await callback.answer(
            "⛔ Нет доступа.",
            show_alert=True,
        )
        return

    enabled = await get_applications_enabled()
    new_status = not enabled

    await set_applications_enabled(new_status)

    if new_status:
        text = (
            "🟢 ПРИЁМ ЗАЯВОК ВКЛЮЧЁН\n\n"
            "Пользователи снова могут отправлять заявки."
        )

        answer_text = "Приём заявок включён."
    else:
        text = (
            "🔴 ПРИЁМ ЗАЯВОК ОТКЛЮЧЁН\n\n"
            "Новые заявки временно не принимаются."
        )

        answer_text = "Приём заявок отключён."

    await callback.message.edit_text(
        text,
        reply_markup=applications_control_keyboard(new_status)
    )

    await callback.answer(answer_text)

    await notify_creator(
        answer_text
    )


@dp.callback_query(F.data == "back_admin_panel")
async def back_admin_panel(
    callback: CallbackQuery,
):
    if not is_admin(callback.from_user.id):
        await callback.answer(
            "Нет доступа.",
            show_alert=True,
        )
        return

    await callback.message.edit_text(
        "🛠 ПАНЕЛЬ АДМИНИСТРАТОРА\n\n"
        "Выбери нужный раздел:",
        reply_markup=admin_panel_keyboard(
            callback.from_user.id
        )
    )

    await callback.answer()


# ==================================================
# ПАНЕЛЬ: УПРАВЛЕНИЕ АДМИНАМИ
# ==================================================

@dp.callback_query(F.data == "panel_manage")
async def panel_manage(
    callback: CallbackQuery,
):
    if callback.from_user.id != CREATOR_ID:
        await callback.answer(
            "Нет доступа.",
            show_alert=True,
        )
        return

    await callback.message.answer(
        "⚙️ УПРАВЛЕНИЕ АДМИНИСТРАТОРАМИ\n\n"
        "Добавить администратора:\n"
        "/addadmin ID\n\n"
        "Удалить администратора:\n"
        "/removeadmin ID\n\n"
        "Посмотреть список:\n"
        "/admins"
    )

    await callback.answer()


# ==================================================
# ПАНЕЛЬ: СПИСОК АДМИНОВ
# ==================================================

@dp.callback_query(F.data == "panel_admins")
async def panel_admins(
    callback: CallbackQuery,
):
    if not is_admin(callback.from_user.id):
        await callback.answer(
            "Нет доступа.",
            show_alert=True,
        )
        return

    lines = [
        "👮 АДМИНИСТРАТОРЫ БОТА:\n"
    ]

    for admin_id in sorted(ADMIN_IDS):
        name = await get_admin_name(admin_id)

        if admin_id == CREATOR_ID:
            lines.append(
                f"👑 {name} — создатель"
            )
        else:
            lines.append(
                f"🛡 {name}"
            )

    await callback.message.answer(
        "\n".join(lines)
    )

    await callback.answer()


# ==================================================
# ПАНЕЛЬ: СТАТИСТИКА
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

        total = (
            await cursor.fetchone()
        )[0]

    stats = {
        status: count
        for status, count in rows
    }

    return (
        total,
        stats.get("На рассмотрении", 0),
        stats.get("Одобрена", 0),
        stats.get("Отклонена", 0),
    )


@dp.callback_query(F.data == "panel_stats")
async def panel_stats(
    callback: CallbackQuery,
):
    if not is_admin(callback.from_user.id):
        await callback.answer(
            "Нет доступа.",
            show_alert=True,
        )
        return

    total, pending, approved, rejected = (
        await get_statistics()
    )

    await callback.message.answer(
        "📊 СТАТИСТИКА\n\n"
        f"📨 Всего заявок: {total}\n"
        f"⏳ На рассмотрении: {pending}\n"
        f"✅ Одобрено: {approved}\n"
        f"❌ Отклонено: {rejected}"
    )

    await callback.answer()


# ==================================================
# ПАНЕЛЬ: ЗАЯВКИ
# ==================================================

@dp.callback_query(F.data == "panel_applications")
async def panel_applications(
    callback: CallbackQuery,
):
    if not is_admin(callback.from_user.id):
        await callback.answer(
            "Нет доступа.",
            show_alert=True,
        )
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
            ("На рассмотрении",),
        )

        rows = await cursor.fetchall()

    if not rows:
        await callback.message.answer(
            "📭 Нет заявок на рассмотрении."
        )

        await callback.answer()
        return

    await callback.message.answer(
        f"📨 Заявки на рассмотрении: {len(rows)}"
    )

    for row in rows:
        caption = (
            f"📋 Заявка №{row['id']}\n\n"
            f"👤 Пользователь: "
            f"{user_label(row['username'], row['user_id'])}\n"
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
                    reply_markup=admin_keyboard(
                        row["id"]
                    ),
                )
            else:
                await bot.send_video(
                    callback.from_user.id,
                    row["file_id"],
                    caption=caption,
                    reply_markup=admin_keyboard(
                        row["id"]
                    ),
                )

        except TelegramAPIError:
            await callback.message.answer(
                f"Не удалось отправить заявку №{row['id']}."
            )

    await callback.answer()


# ==================================================
# ПАНЕЛЬ: ПОИСК
# ==================================================

@dp.callback_query(F.data == "panel_search")
async def panel_search(
    callback: CallbackQuery,
    state: FSMContext,
):
    if not is_admin(callback.from_user.id):
        await callback.answer(
            "Нет доступа.",
            show_alert=True,
        )
        return

    await state.clear()
    await state.set_state(AdminForm.search)

    await callback.message.answer(
        "🔎 Введи номер заявки, статик "
        "или Telegram ID пользователя.\n\n"
        "Для отмены отправь /cancel."
    )

    await callback.answer()


# ==================================================
# ПАНЕЛЬ: ИСТОРИЯ
# ==================================================

@dp.callback_query(F.data == "panel_history")
async def panel_history(
    callback: CallbackQuery,
):
    if not is_admin(callback.from_user.id):
        await callback.answer(
            "Нет доступа.",
            show_alert=True,
        )
        return

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            SELECT admin_id, app_id, action, reason, created_at
            FROM action_logs
            ORDER BY id DESC
            LIMIT 20
            """
        )

        rows = await cursor.fetchall()

    if not rows:
        await callback.message.answer(
            "📜 История действий пока пуста."
        )

        await callback.answer()
        return

    text = "📜 ИСТОРИЯ ДЕЙСТВИЙ\n\n"

    for (
        admin_id,
        app_id,
        action,
        reason,
        created_at,
    ) in rows:

        text += (
            f"👮 Администратор: {admin_id}\n"
            f"📋 Заявка: {app_id if app_id else '—'}\n"
            f"Действие: {action}\n"
            f"📅 Дата: {created_at}\n"
        )

        if reason:
            text += f"Причина: {reason}\n"

        text += "\n"

    await callback.message.answer(text)
    await callback.answer()


# ==================================================
# НОВАЯ ЗАЯВКА
# ==================================================

@dp.message(Command("new"))
@dp.message(F.text == "🎟 Новая заявка")
async def new_application(
    message: Message,
    state: FSMContext,
):
    enabled = await get_applications_enabled()

    if not enabled:
        await message.answer(
            "⛔ Приём заявок временно отключён.\n\n"
            "Попробуй отправить заявку позже."
        )
        return

    await state.clear()
    await state.set_state(ApplicationForm.photo)

    await message.answer(
        "📷 Отправь фото или видео подтверждения."
    )


@dp.message(
    ApplicationForm.photo,
    F.photo,
)
async def receive_photo(
    message: Message,
    state: FSMContext,
):
    await state.update_data(
        media_type="photo",
        file_id=message.photo[-1].file_id,
    )

    await state.set_state(
        ApplicationForm.static
    )

    await message.answer(
        "🔢 Введи свой статик (только цифры)."
    )


@dp.message(
    ApplicationForm.photo,
    F.video,
)
async def receive_video(
    message: Message,
    state: FSMContext,
):
    await state.update_data(
        media_type="video",
        file_id=message.video.file_id,
    )

    await state.set_state(
        ApplicationForm.static
    )

    await message.answer(
        "🔢 Введи свой статик (только цифры)."
    )


@dp.message(ApplicationForm.photo)
async def invalid_media(message: Message):
    await message.answer(
        "Отправь именно фото или видео."
    )


@dp.message(ApplicationForm.static)
async def receive_static(
    message: Message,
    state: FSMContext,
):
    static = (
        message.text.strip()
        if message.text
        else ""
    )

    if not re.fullmatch(r"\d+", static):
        await message.answer(
            "Статик должен содержать только цифры."
        )
        return

    await state.update_data(
        static=static
    )

    await state.set_state(
        ApplicationForm.server
    )

    await message.answer(
        "🌐 Напиши название сервера."
    )


@dp.message(ApplicationForm.server)
async def receive_server(
    message: Message,
    state: FSMContext,
):
    # Повторная проверка: если приём закрыли,
    # пока пользователь заполнял форму,
    # заявка не будет сохранена.
    enabled = await get_applications_enabled()

    if not enabled:
        await state.clear()

        await message.answer(
            "⛔ Приём заявок отключён.\n\n"
            "Твоя незавершённая заявка отменена. "
            "Попробуй позже."
        )
        return

    server = (
        message.text.strip()
        if message.text
        else ""
    )

    if not server:
        await message.answer(
            "Напиши название сервера."
        )
        return

    data = await state.get_data()

    user_id = message.from_user.id
    username = message.from_user.username

    async with aiosqlite.connect(DB_PATH) as db:

        cursor = await db.execute(
            """
            INSERT INTO applications
            (
                user_id,
                username,
                static,
                server,
                media_type,
                file_id,
                status,
                created_at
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
                now(),
            ),
        )

        app_id = cursor.lastrowid

        await db.commit()

    await state.clear()

    await message.answer(
        f"✅ Заявка №{app_id} отправлена администрации!\n\n"
        "Ожидай решения.",
        reply_markup=get_main_keyboard(user_id),
    )

    caption = (
        f"📨 НОВАЯ ЗАЯВКА №{app_id}\n\n"
        f"👤 Пользователь: "
        f"{user_label(username, user_id)}\n"
        f"🔢 Статик: {data['static']}\n"
        f"🌐 Сервер: {server}\n"
        f"📅 Дата: {now()}\n"
        f"📌 Статус: На рассмотрении"
    )

    for admin_id in list(ADMIN_IDS):
        try:
            if data["media_type"] == "photo":
                await bot.send_photo(
                    admin_id,
                    data["file_id"],
                    caption=caption,
                    reply_markup=admin_keyboard(app_id),
                )
            else:
                await bot.send_video(
                    admin_id,
                    data["file_id"],
                    caption=caption,
                    reply_markup=admin_keyboard(app_id),
                )

        except TelegramAPIError:
            pass

    await notify_creator(
        f"📨 Создана новая заявка №{app_id}\n"
        f"Пользователь: {user_label(username, user_id)}\n"
        f"Статик: {data['static']}\n"
        f"Сервер: {server}"
    )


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
            (message.from_user.id,),
        )

        rows = await cursor.fetchall()

    if not rows:
        await message.answer(
            "У тебя пока нет заявок."
        )
        return

    text = "📋 Твои последние заявки:\n\n"

    for row in rows:
        text += (
            f"Заявка №{row['id']}\n"
            f"Статик: {row['static']}\n"
            f"Сервер: {row['server']}\n"
            f"Статус: {row['status']}\n"
        )

        if row["reason"]:
            text += (
                f"Причина отказа: {row['reason']}\n"
            )

        text += "\n"

    await message.answer(text)


# ==================================================
# СПИСОК АДМИНИСТРАТОРОВ
# ==================================================

@dp.message(Command("admins"))
async def admins_list(message: Message):
    if not is_admin(message.from_user.id):
        return

    lines = [
        "👮 Администраторы бота:\n"
    ]

    for admin_id in sorted(ADMIN_IDS):
        name = await get_admin_name(admin_id)

        if admin_id == CREATOR_ID:
            lines.append(
                f"👑 {name} — создатель"
            )
        else:
            lines.append(
                f"🛡 {name}"
            )

    await message.answer(
        "\n".join(lines)
    )


# ==================================================
# ДОБАВЛЕНИЕ АДМИНИСТРАТОРА
# ==================================================

@dp.message(Command("addadmin"))
async def add_admin(message: Message):
    if message.from_user.id != CREATOR_ID:
        await message.answer(
            "⛔ Команда доступна только создателю."
        )
        return

    parts = message.text.split()

    if (
        len(parts) != 2
        or not parts[1].isdigit()
    ):
        await message.answer(
            "Использование:\n"
            "/addadmin ID\n\n"
            "Пример: /addadmin 123456789"
        )
        return

    new_id = int(parts[1])

    if new_id in ADMIN_IDS:
        await message.answer(
            "Этот пользователь уже администратор."
        )
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT OR IGNORE INTO admins (user_id)
            VALUES (?)
            """,
            (new_id,),
        )

        await db.commit()

    await update_admins()

    await message.answer(
        f"✅ Администратор {new_id} добавлен."
    )

    try:
        await bot.send_message(
            new_id,
            "🛡 Тебя добавили в администраторы бота.\n"
            "Напиши /start, чтобы получать уведомления.",
        )

    except TelegramAPIError:
        await message.answer(
            "Пользователь должен сначала открыть бота "
            "и нажать /start."
        )

    await log_action(
        CREATOR_ID,
        None,
        f"Добавлен администратор {new_id}",
    )


# ==================================================
# УДАЛЕНИЕ АДМИНИСТРАТОРА
# ==================================================

@dp.message(Command("removeadmin"))
async def remove_admin(message: Message):
    if message.from_user.id != CREATOR_ID:
        await message.answer(
            "⛔ Команда доступна только создателю."
        )
        return

    parts = message.text.split()

    if (
        len(parts) != 2
        or not parts[1].isdigit()
    ):
        await message.answer(
            "Использование:\n"
            "/removeadmin ID\n\n"
            "Пример: /removeadmin 123456789"
        )
        return

    remove_id = int(parts[1])

    if remove_id == CREATOR_ID:
        await message.answer(
            "Нельзя удалить создателя бота."
        )
        return

    if remove_id not in ADMIN_IDS:
        await message.answer(
            "Этот пользователь не является администратором."
        )
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            DELETE FROM admins
            WHERE user_id = ?
            """,
            (remove_id,),
        )

        await db.commit()

    await update_admins()

    await message.answer(
        f"✅ Администратор {remove_id} удалён."
    )

    try:
        await bot.send_message(
            remove_id,
            "ℹ️ Твои права администратора бота были сняты.",
        )
    except TelegramAPIError:
        pass

    await log_action(
        CREATOR_ID,
        None,
        f"Удалён администратор {remove_id}",
    )


# ==================================================
# ПРОСМОТР ЗАЯВКИ
# ==================================================

@dp.callback_query(
    F.data.startswith("view:")
)
async def view_application(
    callback: CallbackQuery,
):
    if not is_admin(callback.from_user.id):
        await callback.answer(
            "Нет доступа.",
            show_alert=True,
        )
        return

    app_id = int(
        callback.data.split(":")[1]
    )

    row = await get_application(app_id)

    if not row:
        await callback.answer(
            "Заявка не найдена.",
            show_alert=True,
        )
        return

    text = (
        f"📋 Заявка №{row['id']}\n\n"
        f"Пользователь: "
        f"{user_label(row['username'], row['user_id'])}\n"
        f"Статик: {row['static']}\n"
        f"Сервер: {row['server']}\n"
        f"Статус: {row['status']}\n"
        f"Создана: {row['created_at']}"
    )

    if row["reason"]:
        text += (
            f"\nПричина отказа: {row['reason']}"
        )

    await callback.message.answer(text)
    await callback.answer()


# ==================================================
# ОДОБРЕНИЕ ЗАЯВКИ
# ==================================================

@dp.callback_query(
    F.data.startswith("approve:")
)
async def approve_application(
    callback: CallbackQuery,
):
    if not is_admin(callback.from_user.id):
        await callback.answer(
            "Нет доступа.",
            show_alert=True,
        )
        return

    app_id = int(
        callback.data.split(":")[1]
    )

    row = await get_application(app_id)

    if not row:
        await callback.answer(
            "Заявка не найдена.",
            show_alert=True,
        )
        return

    if row["status"] != "На рассмотрении":
        await callback.answer(
            "Заявка уже обработана.",
            show_alert=True,
        )
        return

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            UPDATE applications
            SET status = ?, reason = NULL
            WHERE id = ? AND status = ?
            """,
            (
                "Одобрена",
                app_id,
                "На рассмотрении",
            ),
        )

        await db.commit()

        if cursor.rowcount == 0:
            await callback.answer(
                "Заявка уже обработана.",
                show_alert=True,
            )
            return

    await log_action(
        callback.from_user.id,
        app_id,
        "Одобрена",
    )

    admin_name = await get_admin_name(
        callback.from_user.id
    )

    try:
        await bot.send_message(
            row["user_id"],
            f"✅ Твоя заявка №{app_id} "
            "одобрена администрацией!",
        )
    except TelegramAPIError:
        pass

    await notify_creator(
        f"✅ Заявка №{app_id} одобрена.\n"
        f"Администратор: {admin_name}\n"
        f"Пользователь: {row['user_id']}"
    )

    await callback.message.edit_reply_markup(
        reply_markup=None
    )

    await callback.answer(
        "Заявка одобрена."
    )


# ==================================================
# ОТКАЗ ОТ ЗАЯВКИ
# ==================================================

@dp.callback_query(
    F.data.startswith("reject:")
)
async def reject_application(
    callback: CallbackQuery,
    state: FSMContext,
):
    if not is_admin(callback.from_user.id):
        await callback.answer(
            "Нет доступа.",
            show_alert=True,
        )
        return

    app_id = int(
        callback.data.split(":")[1]
    )

    row = await get_application(app_id)

    if not row:
        await callback.answer(
            "Заявка не найдена.",
            show_alert=True,
        )
        return

    if row["status"] != "На рассмотрении":
        await callback.answer(
            "Заявка уже обработана.",
            show_alert=True,
        )
        return

    await state.clear()

    await state.update_data(
        app_id=app_id
    )

    await state.set_state(
        AdminForm.reason
    )

    await callback.message.answer(
        f"Напиши причину отказа для заявки №{app_id}.\n\n"
        "Для отмены отправь /cancel."
    )

    await callback.answer()


@dp.message(AdminForm.reason)
async def reject_reason(
    message: Message,
    state: FSMContext,
):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    reason = (
        message.text.strip()
        if message.text
        else ""
    )

    if not reason:
        await message.answer(
            "Напиши причину текстом."
        )
        return

    data = await state.get_data()

    app_id = data["app_id"]

    row = await get_application(app_id)

    if (
        not row
        or row["status"] != "На рассмотрении"
    ):
        await state.clear()

        await message.answer(
            "Заявка уже обработана или не найдена."
        )
        return

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            UPDATE applications
            SET status = ?, reason = ?
            WHERE id = ? AND status = ?
            """,
            (
                "Отклонена",
                reason,
                app_id,
                "На рассмотрении",
            ),
        )

        await db.commit()

        if cursor.rowcount == 0:
            await state.clear()

            await message.answer(
                "Заявка уже обработана."
            )
            return

    await log_action(
        message.from_user.id,
        app_id,
        "Отклонена",
        reason,
    )

    admin_name = await get_admin_name(
        message.from_user.id
    )

    try:
        await bot.send_message(
            row["user_id"],
            f"❌ Твоя заявка №{app_id} отклонена.\n\n"
            f"Причина: {reason}\n\n"
            "Ты можешь отправить новую заявку.",
        )
    except TelegramAPIError:
        pass

    await notify_creator(
        f"❌ Заявка №{app_id} отклонена.\n"
        f"Администратор: {admin_name}\n"
        f"Причина: {reason}"
    )

    await message.answer(
        f"Заявка №{app_id} отклонена."
    )

    await state.clear()


# ==================================================
# ПОИСК ЗАЯВОК
# ==================================================

@dp.message(Command("search"))
async def search_start(
    message: Message,
    state: FSMContext,
):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Нет доступа.")
        return

    await state.clear()

    await state.set_state(
        AdminForm.search
    )

    await message.answer(
        "🔎 Введи номер заявки, статик "
        "или Telegram ID пользователя.\n\n"
        "Для отмены отправь /cancel."
    )


@dp.message(AdminForm.search)
async def search_application(
    message: Message,
    state: FSMContext,
):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    query = (
        message.text.strip()
        if message.text
        else ""
    )

    if not query:
        await message.answer(
            "Введи текст для поиска."
        )
        return

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row

        if query.isdigit():
            cursor = await db.execute(
                """
                SELECT *
                FROM applications
                WHERE id = ?
                   OR static = ?
                   OR user_id = ?
                ORDER BY id DESC
                LIMIT 10
                """,
                (
                    int(query),
                    query,
                    int(query),
                ),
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
                (query,),
            )

        rows = await cursor.fetchall()

    await state.clear()

    if not rows:
        await message.answer(
            "Ничего не найдено."
        )
        return

    for row in rows:
        await message.answer(
            f"📋 Заявка №{row['id']}\n"
            f"Пользователь: {row['user_id']}\n"
            f"Статик: {row['static']}\n"
            f"Сервер: {row['server']}\n"
            f"Статус: {row['status']}",
            reply_markup=(
                admin_keyboard(row["id"])
                if row["status"] == "На рассмотрении"
                else None
            ),
        )


# ==================================================
# ИСТОРИЯ ДЕЙСТВИЙ
# ==================================================

@dp.message(Command("history"))
async def action_history(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Нет доступа.")
        return

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            SELECT
                admin_id,
                app_id,
                action,
                reason,
                created_at
            FROM action_logs
            ORDER BY id DESC
            LIMIT 20
            """
        )

        rows = await cursor.fetchall()

    if not rows:
        await message.answer(
            "История действий пока пуста."
        )
        return

    text = "📜 ПОСЛЕДНИЕ ДЕЙСТВИЯ\n\n"

    for (
        admin_id,
        app_id,
        action,
        reason,
        created_at,
    ) in rows:

        text += (
            f"👮 Администратор: {admin_id}\n"
            f"📋 Заявка: {app_id if app_id else '—'}\n"
            f"Действие: {action}\n"
            f"Дата: {created_at}\n"
        )

        if reason:
            text += (
                f"Причина: {reason}\n"
            )

        text += "\n"

    await message.answer(text)


# ==================================================
# КОМАНДЫ TELEGRAM
# ==================================================

async def setup_commands():
    await bot.set_my_commands(
        [
            BotCommand(
                command="start",
                description="Главное меню",
            ),
            BotCommand(
                command="new",
                description="Новая заявка",
            ),
            BotCommand(
                command="my",
                description="Мои заявки",
            ),
            BotCommand(
                command="cancel",
                description="Отменить действие",
            ),
            BotCommand(
                command="help",
                description="Помощь",
            ),
        ]
    )


# ==================================================
# ЗАПУСК
# ==================================================

async def main():
    await init_db()

    await setup_commands()

    print("Бот запущен!")

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

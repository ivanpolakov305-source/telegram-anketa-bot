
import asyncio
import logging
import os
from datetime import datetime

import aiosqlite

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command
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
)
from aiogram.utils.keyboard import InlineKeyboardBuilder


# ==================================================
# НАСТРОЙКИ
# ==================================================

TOKEN = os.getenv("BOT_TOKEN")
DB_PATH = os.getenv("DB_PATH", "promo_bot.db")

if not TOKEN:
    raise RuntimeError("Не задана переменная BOT_TOKEN")

# Два создателя бота
CREATOR_IDS = {1538418594, 920955264}

ADMIN_IDS = set()

logging.basicConfig(level=logging.INFO)

bot = Bot(
    token=TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)

dp = Dispatcher(storage=MemoryStorage())


# ==================================================
# СОСТОЯНИЯ
# ==================================================

class ApplicationForm(StatesGroup):
    media = State()
    static = State()
    server = State()


class RejectForm(StatesGroup):
    reason = State()


# ==================================================
# ПРОВЕРКА ПРАВ
# ==================================================

def is_creator(user_id: int) -> bool:
    return user_id in CREATOR_IDS


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS or is_creator(user_id)


# ==================================================
# БАЗА ДАННЫХ
# ==================================================

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:

        await db.execute("""
            CREATE TABLE IF NOT EXISTS applications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                username TEXT,
                media_type TEXT,
                file_id TEXT,
                static TEXT,
                server TEXT,
                status TEXT DEFAULT 'На рассмотрении',
                reason TEXT,
                created_at TEXT,
                updated_at TEXT
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS admins (
                user_id INTEGER PRIMARY KEY
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS action_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_id INTEGER,
                application_id INTEGER,
                action TEXT,
                reason TEXT,
                created_at TEXT
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)

        await db.execute("""
            INSERT OR IGNORE INTO settings (key, value)
            VALUES ('applications_enabled', '1')
        """)

        for creator_id in CREATOR_IDS:
            await db.execute(
                "INSERT OR IGNORE INTO admins (user_id) VALUES (?)",
                (creator_id,)
            )

        await db.commit()

    await update_admins()


async def update_admins():
    global ADMIN_IDS

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("SELECT user_id FROM admins")
        rows = await cursor.fetchall()

    ADMIN_IDS = {row[0] for row in rows}
    ADMIN_IDS.update(CREATOR_IDS)


async def applications_enabled() -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT value FROM settings
            WHERE key = 'applications_enabled'
        """)
        row = await cursor.fetchone()

    return bool(row and row[0] == "1")


async def set_applications_enabled(enabled: bool):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT OR REPLACE INTO settings (key, value)
            VALUES ('applications_enabled', ?)
        """, ("1" if enabled else "0",))
        await db.commit()


async def log_action(admin_id, app_id, action, reason=None):
    now = datetime.now().strftime("%d.%m.%Y %H:%M:%S")

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO action_logs
            (admin_id, application_id, action, reason, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (admin_id, app_id, action, reason, now))
        await db.commit()


# ==================================================
# КЛАВИАТУРЫ
# ==================================================

def user_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🎟 Новая заявка")],
            [KeyboardButton(text="📋 Мои заявки")],
            [KeyboardButton(text="❌ Отмена")]
        ],
        resize_keyboard=True
    )


def admin_keyboard(app_id: int):
    builder = InlineKeyboardBuilder()

    builder.button(
        text="👁 Посмотреть",
        callback_data=f"app:view:{app_id}"
    )

    builder.button(
        text="✅ Одобрить",
        callback_data=f"app:approve:{app_id}"
    )

    builder.button(
        text="❌ Отказать",
        callback_data=f"app:reject:{app_id}"
    )

    builder.adjust(1, 2)
    return builder.as_markup()


def admin_panel_keyboard(user_id: int, enabled: bool):
    builder = InlineKeyboardBuilder()

    builder.button(
        text="📥 Заявки",
        callback_data="menu:applications"
    )

    builder.button(
        text="📊 Статистика",
        callback_data="menu:stats"
    )

    builder.button(
        text="🔍 Поиск заявок",
        callback_data="menu:search"
    )

    builder.button(
        text="📜 История",
        callback_data="menu:history"
    )

    if is_creator(user_id):
        builder.button(
            text="👥 Администраторы",
            callback_data="menu:admins"
        )

        builder.button(
            text="🔴 Выключить заявки"
            if enabled else "🟢 Включить заявки",
            callback_data="menu:disable"
            if enabled else "menu:enable"
        )

    builder.adjust(1)
    return builder.as_markup()


def application_list_keyboard(rows):
    builder = InlineKeyboardBuilder()

    for app_id, status in rows:
        builder.button(
            text=f"Заявка №{app_id} — {status}",
            callback_data=f"app:view:{app_id}"
        )

    builder.adjust(1)
    return builder.as_markup()


# ==================================================
# УВЕДОМЛЕНИЯ
# ==================================================

async def notify_creators(text: str):
    for creator_id in CREATOR_IDS:
        try:
            await bot.send_message(creator_id, text)
        except Exception as error:
            logging.warning(
                "Не удалось уведомить создателя %s: %s",
                creator_id,
                error
            )


async def send_application_to_admin(admin_id, app_id, user_id,
                                    username, media_type, file_id,
                                    static, server, created_at):
    username_text = f"@{username}" if username else "не указан"

    caption = (
        f"📥 <b>Новая заявка №{app_id}</b>\n\n"
        f"👤 Пользователь: {username_text}\n"
        f"🆔 ID: <code>{user_id}</code>\n"
        f"🔢 Статик: <code>{static}</code>\n"
        f"🌐 Сервер: {server}\n"
        f"📅 Дата: {created_at}\n\n"
        f"📌 Статус: На рассмотрении"
    )

    if media_type == "photo":
        await bot.send_photo(
            admin_id,
            photo=file_id,
            caption=caption,
            reply_markup=admin_keyboard(app_id)
        )
    else:
        await bot.send_video(
            admin_id,
            video=file_id,
            caption=caption,
            reply_markup=admin_keyboard(app_id)
        )


# ==================================================
# START И ID
# ==================================================

@dp.message(Command("start"))
async def start(message: Message, state: FSMContext):
    await state.clear()

    await message.answer(
        "👋 Добро пожаловать!\n\n"
        "💰 Этот бот предназначен для получения выплаты за промокод.\n\n"
        "🎟 Здесь вы можете отправить заявку на выплату "
        "за свой промокод и отслеживать её статус.\n\n"
        "📋 Выберите нужный пункт в меню ниже.",
        reply_markup=user_keyboard()
    )


@dp.message(Command("myid"))
async def myid(message: Message):
    await message.answer(
        f"Твой Telegram ID: <code>{message.from_user.id}</code>"
    )


# ==================================================
# НОВАЯ ЗАЯВКА
# ==================================================

@dp.message(F.text == "🎟 Новая заявка")
async def new_application(message: Message, state: FSMContext):
    if not await applications_enabled():
        await message.answer(
            "⛔ Приём заявок временно отключён."
        )
        return

    await state.set_state(ApplicationForm.media)

    await message.answer(
        "📸 Отправь фотографию или видео, подтверждающее промокод."
    )


@dp.message(Command("cancel"))
@dp.message(F.text == "❌ Отмена")
async def cancel(message: Message, state: FSMContext):
    await state.clear()

    await message.answer(
        "❌ Действие отменено.",
        reply_markup=user_keyboard()
    )


@dp.message(ApplicationForm.media)
async def receive_media(message: Message, state: FSMContext):
    if message.photo:
        media_type = "photo"
        file_id = message.photo[-1].file_id

    elif message.video:
        media_type = "video"
        file_id = message.video.file_id

    else:
        await message.answer(
            "❗ Отправь фотографию или видео."
        )
        return

    await state.update_data(
        media_type=media_type,
        file_id=file_id
    )

    await state.set_state(ApplicationForm.static)

    await message.answer(
        "🔢 Отправь свой статик. Только цифры."
    )


@dp.message(ApplicationForm.static)
async def receive_static(message: Message, state: FSMContext):
    static = (message.text or "").strip()

    if not static.isdigit():
        await message.answer(
            "❗ Статик должен содержать только цифры."
        )
        return

    await state.update_data(static=static)
    await state.set_state(ApplicationForm.server)

    await message.answer(
        "🌐 Напиши название своего сервера."
    )


@dp.message(ApplicationForm.server)
async def receive_server(message: Message, state: FSMContext):
    server = (message.text or "").strip()

    if not server:
        await message.answer("❗ Напиши название сервера.")
        return

    if not await applications_enabled():
        await state.clear()
        await message.answer(
            "⛔ Приём заявок отключён.",
            reply_markup=user_keyboard()
        )
        return

    data = await state.get_data()

    user_id = message.from_user.id
    username = message.from_user.username or ""
    now = datetime.now().strftime("%d.%m.%Y %H:%M:%S")

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            INSERT INTO applications (
                user_id, username, media_type, file_id,
                static, server, status, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            user_id,
            username,
            data["media_type"],
            data["file_id"],
            data["static"],
            server,
            "На рассмотрении",
            now,
            now
        ))

        app_id = cursor.lastrowid
        await db.commit()

    await state.clear()

    await message.answer(
        f"✅ Заявка №{app_id} отправлена!\n\n"
        "Ожидай решения администратора.",
        reply_markup=user_keyboard()
    )

    for admin_id in sorted(ADMIN_IDS):
        try:
            await send_application_to_admin(
                admin_id,
                app_id,
                user_id,
                username,
                data["media_type"],
                data["file_id"],
                data["static"],
                server,
                now
            )
        except Exception as error:
            logging.warning(
                "Ошибка отправки заявки админу %s: %s",
                admin_id,
                error
            )

    await notify_creators(
        f"📥 Поступила новая заявка №{app_id}."
    )


# ==================================================
# МОИ ЗАЯВКИ
# ==================================================

@dp.message(F.text == "📋 Мои заявки")
async def my_applications(message: Message):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT id, static, server, status, reason, created_at
            FROM applications
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT 20
        """, (message.from_user.id,))

        rows = await cursor.fetchall()

    if not rows:
        await message.answer("📋 У тебя пока нет заявок.")
        return

    text = "📋 <b>Твои заявки:</b>\n\n"

    for app_id, static, server, status, reason, created_at in rows:
        text += (
            f"🆔 Заявка №{app_id}\n"
            f"🔢 Статик: <code>{static}</code>\n"
            f"🌐 Сервер: {server}\n"
            f"📌 Статус: {status}\n"
            f"📅 Дата: {created_at}\n"
        )

        if reason:
            text += f"💬 Причина отказа: {reason}\n"

        text += "\n"

    await message.answer(text)


# ==================================================
# АДМИН-ПАНЕЛЬ
# ==================================================

@dp.message(Command("admin"))
async def admin_panel(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer(
            "⛔ У тебя нет доступа к админ-панели."
        )
        return

    enabled = await applications_enabled()

    role = (
        "👑 Создатель"
        if is_creator(message.from_user.id)
        else "🛡 Администратор"
    )

    await message.answer(
        "⚙️ <b>ПАНЕЛЬ УПРАВЛЕНИЯ</b>\n\n"
        f"{role}\n"
        f"📥 Приём заявок: "
        f"{'🟢 Включён' if enabled else '🔴 Выключен'}\n\n"
        "Выбери нужный раздел:",
        reply_markup=admin_panel_keyboard(
            message.from_user.id,
            enabled
        )
    )


# ==================================================
# КНОПКИ АДМИН-ПАНЕЛИ
# ==================================================

@dp.callback_query(F.data.startswith("menu:"))
async def admin_menu_callback(callback: CallbackQuery):
    user_id = callback.from_user.id

    if not is_admin(user_id):
        await callback.answer("Нет доступа!", show_alert=True)
        return

    action = callback.data.split(":")[1]

    if action in ("enable", "disable"):
        if not is_creator(user_id):
            await callback.answer(
                "Только создатель может менять настройки.",
                show_alert=True
            )
            return

        enabled = action == "enable"
        await set_applications_enabled(enabled)

        await callback.message.edit_reply_markup(
            reply_markup=admin_panel_keyboard(user_id, enabled)
        )

        await callback.answer(
            "Приём заявок включён."
            if enabled else "Приём заявок выключен."
        )

        await callback.message.answer(
            "🟢 Приём заявок включён."
            if enabled else "🔴 Приём заявок выключен."
        )

    elif action == "stats":
        async with aiosqlite.connect(DB_PATH) as db:
            cursor = await db.execute("""
                SELECT
                    COUNT(*),
                    SUM(CASE WHEN status = 'На рассмотрении' THEN 1 ELSE 0 END),
                    SUM(CASE WHEN status = 'Одобрена' THEN 1 ELSE 0 END),
                    SUM(CASE WHEN status = 'Отклонена' THEN 1 ELSE 0 END)
                FROM applications
            """)
            total, pending, approved, rejected = await cursor.fetchone()

        await callback.message.answer(
            "📊 <b>СТАТИСТИКА</b>\n\n"
            f"Всего: {total or 0}\n"
            f"На рассмотрении: {pending or 0}\n"
            f"Одобрено: {approved or 0}\n"
            f"Отклонено: {rejected or 0}"
        )

    elif action == "admins":
        if not is_creator(user_id):
            await callback.answer(
                "Раздел доступен только создателям.",
                show_alert=True
            )
            return

        await update_admins()

        text = "👥 <b>АДМИНИСТРАТОРЫ</b>\n\n"

        for admin_id in sorted(ADMIN_IDS):
            role = (
                "👑 Создатель"
                if is_creator(admin_id)
                else "🛡 Администратор"
            )

            text += (
                f"{role}\n"
                f"ID: <code>{admin_id}</code>\n\n"
            )

        text += (
            "Добавить: /addadmin ID\n"
            "Удалить: /removeadmin ID"
        )

        await callback.message.answer(text)

    elif action == "history":
        await send_history(callback.message)

    elif action == "search":
        await callback.message.answer(
            "🔍 Поиск заявок:\n\n"
            "/search ID_заявки\n"
            "/search статик\n"
            "/search Telegram_ID"
        )

    elif action == "applications":
        async with aiosqlite.connect(DB_PATH) as db:
            cursor = await db.execute("""
                SELECT id, status
                FROM applications
                ORDER BY id DESC
                LIMIT 20
            """)
            rows = await cursor.fetchall()

        if not rows:
            await callback.message.answer("📥 Заявок пока нет.")
        else:
            await callback.message.answer(
                "📥 <b>Последние заявки:</b>\nВыбери заявку:",
                reply_markup=application_list_keyboard(rows)
            )

    await callback.answer()


# ==================================================
# ПРОСМОТР ЗАЯВКИ
# ==================================================

@dp.callback_query(F.data.startswith("app:view:"))
async def view_application(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    try:
        app_id = int(callback.data.split(":")[2])
    except ValueError:
        await callback.answer("Некорректный номер заявки.")
        return

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT user_id, username, media_type, file_id,
                   static, server, status, reason, created_at
            FROM applications
            WHERE id = ?
        """, (app_id,))
        row = await cursor.fetchone()

    if not row:
        await callback.answer("Заявка не найдена.", show_alert=True)
        return

    user_id, username, media_type, file_id, static, server, status, reason, created_at = row

    username_text = f"@{username}" if username else "не указан"

    text = (
        f"📄 <b>Заявка №{app_id}</b>\n\n"
        f"👤 Пользователь: {username_text}\n"
        f"🆔 ID: <code>{user_id}</code>\n"
        f"🔢 Статик: <code>{static}</code>\n"
        f"🌐 Сервер: {server}\n"
        f"📌 Статус: {status}\n"
        f"📅 Дата: {created_at}\n"
    )

    if reason:
        text += f"💬 Причина: {reason}\n"

    await callback.message.answer(text)

    if media_type == "photo":
        await callback.message.answer_photo(file_id)
    else:
        await callback.message.answer_video(file_id)

    if status == "На рассмотрении":
        await callback.message.answer(
            "Управление заявкой:",
            reply_markup=admin_keyboard(app_id)
        )

    await callback.answer()


# ==================================================
# ОДОБРЕНИЕ ЗАЯВКИ
# ==================================================

@dp.callback_query(F.data.startswith("app:approve:"))
async def approve_application(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    try:
        app_id = int(callback.data.split(":")[2])
    except ValueError:
        await callback.answer("Некорректный номер заявки.")
        return

    now = datetime.now().strftime("%d.%m.%Y %H:%M:%S")

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT user_id, status
            FROM applications
            WHERE id = ?
        """, (app_id,))
        row = await cursor.fetchone()

        if not row:
            await callback.answer("Заявка не найдена.", show_alert=True)
            return

        user_id, status = row

        if status != "На рассмотрении":
            await callback.answer(
                "Заявка уже обработана.",
                show_alert=True
            )
            return

        cursor = await db.execute("""
            UPDATE applications
            SET status = 'Одобрена', updated_at = ?
            WHERE id = ? AND status = 'На рассмотрении'
        """, (now, app_id))

        if cursor.rowcount == 0:
            await callback.answer("Заявка уже обработана.", show_alert=True)
            return

        await db.commit()

    await log_action(
        callback.from_user.id,
        app_id,
        "Одобрена"
    )

    try:
        await bot.send_message(
            user_id,
            f"✅ Твоя заявка №{app_id} одобрена!\n\n"
            "Ожидай дальнейших инструкций по выплате."
        )
    except Exception as error:
        logging.warning("Не удалось уведомить пользователя: %s", error)

    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass

    await callback.answer("Заявка одобрена.")
    await callback.message.answer(
        f"✅ Заявка №{app_id} одобрена."
    )

    await notify_creators(
        f"✅ Заявка №{app_id} одобрена администратором "
        f"{callback.from_user.id}."
    )


# ==================================================
# ОТКАЗ ОТ ЗАЯВКИ
# ==================================================

@dp.callback_query(F.data.startswith("app:reject:"))
async def reject_application_start(
    callback: CallbackQuery,
    state: FSMContext
):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    try:
        app_id = int(callback.data.split(":")[2])
    except ValueError:
        await callback.answer("Некорректный номер заявки.")
        return

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT status FROM applications WHERE id = ?",
            (app_id,)
        )
        row = await cursor.fetchone()

    if not row:
        await callback.answer("Заявка не найдена.", show_alert=True)
        return

    if row[0] != "На рассмотрении":
        await callback.answer(
            "Заявка уже обработана.",
            show_alert=True
        )
        return

    await state.update_data(app_id=app_id)
    await state.set_state(RejectForm.reason)

    await callback.message.answer(
        f"✍️ Напиши причину отказа для заявки №{app_id}.\n"
        "Для отмены напиши /cancel."
    )

    await callback.answer()


@dp.message(RejectForm.reason)
async def reject_application_finish(
    message: Message,
    state: FSMContext
):
    if not is_admin(message.from_user.id):
        await state.clear()
        await message.answer("⛔ Нет доступа.")
        return

    reason = (message.text or "").strip()

    if not reason:
        await message.answer("Напиши текстовую причину отказа.")
        return

    data = await state.get_data()
    app_id = data["app_id"]

    now = datetime.now().strftime("%d.%m.%Y %H:%M:%S")

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT user_id, status
            FROM applications
            WHERE id = ?
        """, (app_id,))
        row = await cursor.fetchone()

        if not row:
            await state.clear()
            await message.answer("Заявка не найдена.")
            return

        user_id, status = row

        if status != "На рассмотрении":
            await state.clear()
            await message.answer("Заявка уже обработана.")
            return

        cursor = await db.execute("""
            UPDATE applications
            SET status = 'Отклонена',
                reason = ?,
                updated_at = ?
            WHERE id = ? AND status = 'На рассмотрении'
        """, (reason, now, app_id))

        if cursor.rowcount == 0:
            await state.clear()
            await message.answer("Заявка уже обработана.")
            return

        await db.commit()

    await log_action(
        message.from_user.id,
        app_id,
        "Отклонена",
        reason
    )

    await state.clear()

    try:
        await bot.send_message(
            user_id,
            f"❌ Твоя заявка №{app_id} отклонена.\n\n"
            f"Причина: {reason}\n\n"
            "Ты можешь отправить новую заявку."
        )
    except Exception as error:
        logging.warning("Не удалось уведомить пользователя: %s", error)

    await message.answer(
        f"❌ Заявка №{app_id} отклонена."
    )

    await notify_creators(
        f"❌ Заявка №{app_id} отклонена.\n"
        f"Администратор: {message.from_user.id}\n"
        f"Причина: {reason}"
    )


# ==================================================
# АДМИНИСТРАТОРЫ
# ==================================================

@dp.message(Command("admins"))
async def list_admins(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Нет доступа.")
        return

    await update_admins()

    text = "👥 <b>АДМИНИСТРАТОРЫ</b>\n\n"

    for admin_id in sorted(ADMIN_IDS):
        role = (
            "👑 Создатель"
            if is_creator(admin_id)
            else "🛡 Администратор"
        )

        text += f"{role}\nID: <code>{admin_id}</code>\n\n"

    await message.answer(text)


@dp.message(Command("addadmin"))
async def add_admin(message: Message):
    if not is_creator(message.from_user.id):
        await message.answer("⛔ Только создатель может добавлять администраторов.")
        return

    args = (message.text or "").split()

    if len(args) != 2 or not args[1].isdigit():
        await message.answer("Использование: /addadmin ID")
        return

    new_admin_id = int(args[1])

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO admins (user_id) VALUES (?)",
            (new_admin_id,)
        )
        await db.commit()

    await update_admins()

    await message.answer(
        f"✅ ID <code>{new_admin_id}</code> добавлен в администраторы."
    )

    try:
        await bot.send_message(
            new_admin_id,
            "🛡 Тебя добавили в администраторы. Напиши /start."
        )
    except Exception:
        pass


@dp.message(Command("removeadmin"))
async def remove_admin(message: Message):
    if not is_creator(message.from_user.id):
        await message.answer("⛔ Только создатель может удалять администраторов.")
        return

    args = (message.text or "").split()

    if len(args) != 2 or not args[1].isdigit():
        await message.answer("Использование: /removeadmin ID")
        return

    admin_id = int(args[1])

    if admin_id in CREATOR_IDS:
        await message.answer("⛔ Нельзя удалить создателя.")
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "DELETE FROM admins WHERE user_id = ?",
            (admin_id,)
        )
        await db.commit()

    await update_admins()

    await message.answer(
        f"✅ Администратор <code>{admin_id}</code> удалён."
    )

    try:
        await bot.send_message(
            admin_id,
            "ℹ️ Твои права администратора сняты."
        )
    except Exception:
        pass


# ==================================================
# ПОИСК
# ==================================================

@dp.message(Command("search"))
async def search_application(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Нет доступа.")
        return

    args = (message.text or "").split(maxsplit=1)

    if len(args) != 2:
        await message.answer(
            "Использование:\n"
            "/search ID_заявки\n"
            "/search статик\n"
            "/search Telegram_ID"
        )
        return

    query = args[1].strip()

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT id, user_id, username, static, server,
                   status, reason, created_at
            FROM applications
            WHERE CAST(id AS TEXT) = ?
               OR CAST(user_id AS TEXT) = ?
               OR static = ?
            ORDER BY id DESC
            LIMIT 20
        """, (query, query, query))

        rows = await cursor.fetchall()

    if not rows:
        await message.answer("🔍 Ничего не найдено.")
        return

    text = "🔍 <b>Результаты поиска:</b>\n\n"

    for row in rows:
        app_id, user_id, username, static, server, status, reason, created_at = row

        text += (
            f"🆔 Заявка №{app_id}\n"
            f"👤 Пользователь: @{username or 'не указан'}\n"
            f"Telegram ID: <code>{user_id}</code>\n"
            f"🔢 Статик: <code>{static}</code>\n"
            f"🌐 Сервер: {server}\n"
            f"📌 Статус: {status}\n"
            f"📅 Дата: {created_at}\n"
        )

        if reason:
            text += f"💬 Причина: {reason}\n"

        text += "\n"

    await message.answer(text)


# ==================================================
# ИСТОРИЯ
# ==================================================

async def send_history(message: Message):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT admin_id, application_id, action, reason, created_at
            FROM action_logs
            ORDER BY id DESC
            LIMIT 20
        """)
        rows = await cursor.fetchall()

    if not rows:
        await message.answer("📜 История пока пуста.")
        return

    text = "📜 <b>ИСТОРИЯ ДЕЙСТВИЙ</b>\n\n"

    for admin_id, app_id, action, reason, created_at in rows:
        text += (
            f"👤 Администратор: <code>{admin_id}</code>\n"
            f"🆔 Заявка: №{app_id}\n"
            f"⚙️ Действие: {action}\n"
            f"📅 Дата: {created_at}\n"
        )

        if reason:
            text += f"💬 Причина: {reason}\n"

        text += "\n"

    await message.answer(text)


@dp.message(Command("history"))
async def history_command(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Нет доступа.")
        return

    await send_history(message)


# ==================================================
# ЗАПУСК
# ==================================================

async def main():
    await init_db()

    logging.info("Бот запущен.")
    logging.info("Создатели: %s", sorted(CREATOR_IDS))

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

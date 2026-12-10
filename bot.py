
import asyncio
import logging
import os
from datetime import datetime

import aiosqlite
from aiogram import Bot, Dispatcher, F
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

# =====================================================
# НАСТРОЙКИ
# =====================================================

BOT_TOKEN = os.getenv("BOT_TOKEN")
DB_PATH = os.getenv("DB_PATH", "promo_bot.db")

# ДВА СОЗДАТЕЛЯ
CREATOR_IDS = {1538418594, 920955264}

# Начальные администраторы
INITIAL_ADMINS = CREATOR_IDS.copy()

if not BOT_TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN в переменных окружения Railway")

logging.basicConfig(level=logging.INFO)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

ADMIN_IDS = set()


def is_creator(user_id: int) -> bool:
    return user_id in CREATOR_IDS


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


# =====================================================
# СОСТОЯНИЯ
# =====================================================

class ApplicationForm(StatesGroup):
    waiting_media = State()
    waiting_static = State()
    waiting_server = State()


class RejectForm(StatesGroup):
    waiting_reason = State()


# =====================================================
# БАЗА ДАННЫХ
# =====================================================

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:

        await db.execute("""
            CREATE TABLE IF NOT EXISTS applications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                username TEXT,
                media_type TEXT,
                media_id TEXT,
                static TEXT,
                server TEXT,
                status TEXT DEFAULT 'На рассмотрении',
                reject_reason TEXT,
                created_at TEXT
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

        for admin_id in INITIAL_ADMINS:
            await db.execute(
                "INSERT OR IGNORE INTO admins (user_id) VALUES (?)",
                (admin_id,)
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
        await db.execute("""
            INSERT OR REPLACE INTO settings (key, value)
            VALUES (?, ?)
        """, ("applications_enabled", "1" if enabled else "0"))

        await db.commit()


async def log_action(admin_id, app_id, action, reason=None):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO action_logs
            (admin_id, application_id, action, reason, created_at)
            VALUES (?, ?, ?, ?, ?)
        """, (
            admin_id,
            app_id,
            action,
            reason,
            datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        ))
        await db.commit()


# =====================================================
# КЛАВИАТУРЫ
# =====================================================

def main_keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🎟 Новая заявка")],
            [KeyboardButton(text="📋 Мои заявки")],
            [KeyboardButton(text="❌ Отмена")]
        ],
        resize_keyboard=True
    )


def admin_keyboard(app_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="👁 Посмотреть заявку",
                callback_data=f"view_{app_id}"
            )
        ],
        [
            InlineKeyboardButton(
                text="✅ Выдать",
                callback_data=f"approve_{app_id}"
            ),
            InlineKeyboardButton(
                text="❌ Отказать",
                callback_data=f"reject_{app_id}"
            )
        ]
    ])


def admin_panel_keyboard(user_id):
    buttons = [
        [InlineKeyboardButton(
            text="📊 Статистика",
            callback_data="statistics"
        )],
        [InlineKeyboardButton(
            text="👥 Администраторы",
            callback_data="panel_admins"
        )],
        [InlineKeyboardButton(
            text="🔎 Поиск заявки",
            callback_data="search_help"
        )],
        [InlineKeyboardButton(
            text="📜 История действий",
            callback_data="history"
        )]
    ]

    if is_creator(user_id):
        buttons.append([
            InlineKeyboardButton(
                text="⚙️ Управление приёмом заявок",
                callback_data="applications_control"
            )
        ])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def applications_control_keyboard(enabled):
    if enabled:
        button = InlineKeyboardButton(
            text="🔴 Отключить приём заявок",
            callback_data="toggle_applications"
        )
    else:
        button = InlineKeyboardButton(
            text="🟢 Включить приём заявок",
            callback_data="toggle_applications"
        )

    return InlineKeyboardMarkup(inline_keyboard=[
        [button],
        [InlineKeyboardButton(
            text="⬅️ Назад",
            callback_data="back_admin_panel"
        )]
    ])


# =====================================================
# УВЕДОМЛЕНИЯ СОЗДАТЕЛЯМ
# =====================================================

async def notify_creators(text):
    for creator_id in CREATOR_IDS:
        try:
            await bot.send_message(creator_id, text)
        except Exception as error:
            logging.warning(
                "Не удалось отправить уведомление создателю %s: %s",
                creator_id,
                error
            )


# =====================================================
# СТАРТ И ПОМОЩЬ
# =====================================================

@dp.message(Command("start"))
async def start(message: Message, state: FSMContext):
    await state.clear()

    text = (
        "👋 Добро пожаловать!\n\n"
        "Здесь можно отправить заявку на получение промокода.\n"
        "Выберите нужный пункт в меню."
    )

    await message.answer(text, reply_markup=main_keyboard())


@dp.message(Command("help"))
async def help_command(message: Message):
    text = (
        "📖 Доступные команды:\n\n"
        "/start — главное меню\n"
        "/cancel — отменить действие\n"
    )

    if is_admin(message.from_user.id):
        text += (
            "\nАдминистраторские команды:\n"
            "/admin — панель администратора\n"
            "/admins — список администраторов\n"
            "/search ID — поиск заявки\n"
            "/history — история действий\n"
        )

    if is_creator(message.from_user.id):
        text += (
            "\nКоманды создателя:\n"
            "/addadmin ID — добавить администратора\n"
            "/removeadmin ID — удалить администратора\n"
        )

    await message.answer(text)


@dp.message(Command("cancel"))
@dp.message(F.text == "❌ Отмена")
async def cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "❌ Действие отменено.",
        reply_markup=main_keyboard()
    )


# =====================================================
# СОЗДАНИЕ ЗАЯВКИ
# =====================================================

@dp.message(F.text == "🎟 Новая заявка")
async def new_application(message: Message, state: FSMContext):
    if not await get_applications_enabled():
        await message.answer("⛔ Приём заявок временно отключён.")
        return

    await state.set_state(ApplicationForm.waiting_media)

    await message.answer(
        "📸 Отправьте фотографию или видео для заявки."
    )


@dp.message(ApplicationForm.waiting_media, F.photo)
async def receive_photo(message: Message, state: FSMContext):
    await state.update_data(
        media_type="photo",
        media_id=message.photo[-1].file_id
    )

    await state.set_state(ApplicationForm.waiting_static)

    await message.answer(
        "🔢 Теперь отправьте статик.\n"
        "Можно вводить только цифры."
    )


@dp.message(ApplicationForm.waiting_media, F.video)
async def receive_video(message: Message, state: FSMContext):
    await state.update_data(
        media_type="video",
        media_id=message.video.file_id
    )

    await state.set_state(ApplicationForm.waiting_static)

    await message.answer(
        "🔢 Теперь отправьте статик.\n"
        "Можно вводить только цифры."
    )


@dp.message(ApplicationForm.waiting_media)
async def wrong_media(message: Message):
    await message.answer("❗ Пожалуйста, отправьте фотографию или видео.")


@dp.message(ApplicationForm.waiting_static)
async def receive_static(message: Message, state: FSMContext):
    if not message.text or not message.text.isdigit():
        await message.answer("❗ Статик должен содержать только цифры.")
        return

    await state.update_data(static=message.text)
    await state.set_state(ApplicationForm.waiting_server)

    await message.answer("🌐 Напишите название сервера.")


@dp.message(ApplicationForm.waiting_server)
async def receive_server(message: Message, state: FSMContext):
    if not message.text or not message.text.strip():
        await message.answer("❗ Напишите название сервера.")
        return

    if not await get_applications_enabled():
        await state.clear()
        await message.answer(
            "⛔ Приём заявок отключён. Ваша заявка не была отправлена."
        )
        return

    data = await state.get_data()

    user_id = message.from_user.id
    username = message.from_user.username or "Без username"

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            INSERT INTO applications (
                user_id,
                username,
                media_type,
                media_id,
                static,
                server,
                status,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            user_id,
            username,
            data["media_type"],
            data["media_id"],
            data["static"],
            message.text.strip(),
            "На рассмотрении",
            datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        ))

        app_id = cursor.lastrowid
        await db.commit()

    await state.clear()

    await message.answer(
        f"✅ Заявка №{app_id} успешно отправлена!\n"
        "Ожидайте решения администратора.",
        reply_markup=main_keyboard()
    )

    caption = (
        f"📨 НОВАЯ ЗАЯВКА №{app_id}\n\n"
        f"👤 Пользователь: {username}\n"
        f"🆔 Telegram ID: {user_id}\n"
        f"🔢 Статик: {data['static']}\n"
        f"🌐 Сервер: {message.text.strip()}\n"
        f"📅 Дата: {datetime.now().strftime('%d.%m.%Y %H:%M:%S')}\n"
        f"📌 Статус: На рассмотрении"
    )

    for admin_id in list(ADMIN_IDS):
        try:
            if data["media_type"] == "photo":
                await bot.send_photo(
                    admin_id,
                    data["media_id"],
                    caption=caption,
                    reply_markup=admin_keyboard(app_id)
                )
            else:
                await bot.send_video(
                    admin_id,
                    data["media_id"],
                    caption=caption,
                    reply_markup=admin_keyboard(app_id)
                )
        except Exception as error:
            logging.warning(
                "Не удалось отправить заявку админу %s: %s",
                admin_id,
                error
            )

    await notify_creators(
        f"📨 Поступила новая заявка №{app_id}."
    )


# =====================================================
# МОИ ЗАЯВКИ
# =====================================================

@dp.message(F.text == "📋 Мои заявки")
async def my_applications(message: Message):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT id, static, server, status, reject_reason, created_at
            FROM applications
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT 20
        """, (message.from_user.id,))

        rows = await cursor.fetchall()

    if not rows:
        await message.answer("У вас пока нет заявок.")
        return

    for row in rows:
        app_id, static, server, status, reason, created_at = row

        text = (
            f"📋 Заявка №{app_id}\n\n"
            f"🔢 Статик: {static}\n"
            f"🌐 Сервер: {server}\n"
            f"📌 Статус: {status}\n"
            f"📅 Дата: {created_at}"
        )

        if reason:
            text += f"\n\n📝 Причина отказа: {reason}"

        await message.answer(text)


# =====================================================
# ПРОСМОТР ЗАЯВКИ
# =====================================================

@dp.callback_query(F.data.startswith("view_"))
async def view_application(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    app_id = int(callback.data.split("_")[1])

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT user_id, username, media_type, media_id,
                   static, server, status, created_at
            FROM applications
            WHERE id = ?
        """, (app_id,))

        row = await cursor.fetchone()

    if not row:
        await callback.answer("Заявка не найдена.", show_alert=True)
        return

    user_id, username, media_type, media_id, static, server, status, created_at = row

    caption = (
        f"📋 ЗАЯВКА №{app_id}\n\n"
        f"👤 Пользователь: {username}\n"
        f"🆔 ID: {user_id}\n"
        f"🔢 Статик: {static}\n"
        f"🌐 Сервер: {server}\n"
        f"📌 Статус: {status}\n"
        f"📅 Дата: {created_at}"
    )

    if media_type == "photo":
        await callback.message.answer_photo(media_id, caption=caption)
    else:
        await callback.message.answer_video(media_id, caption=caption)

    await callback.answer()


# =====================================================
# ОДОБРЕНИЕ ЗАЯВКИ
# =====================================================

@dp.callback_query(F.data.startswith("approve_"))
async def approve_application(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    app_id = int(callback.data.split("_")[1])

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
            SET status = 'Одобрена'
            WHERE id = ? AND status = 'На рассмотрении'
        """, (app_id,))

        if cursor.rowcount == 0:
            await callback.answer(
                "Заявка уже обработана.",
                show_alert=True
            )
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
            f"✅ Ваша заявка №{app_id} одобрена!"
        )
    except Exception:
        pass

    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.answer("Заявка одобрена.")

    await notify_creators(
        f"✅ Заявка №{app_id} одобрена администратором "
        f"{callback.from_user.id}."
    )


# =====================================================
# ОТКАЗ ОТ ЗАЯВКИ
# =====================================================

@dp.callback_query(F.data.startswith("reject_"))
async def reject_application(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    app_id = int(callback.data.split("_")[1])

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
        await callback.answer("Заявка уже обработана.", show_alert=True)
        return

    await state.set_state(RejectForm.waiting_reason)
    await state.update_data(
        app_id=app_id,
        admin_message_id=callback.message.message_id,
        admin_chat_id=callback.message.chat.id
    )

    await callback.message.answer(
        f"📝 Напишите причину отказа для заявки №{app_id}."
    )

    await callback.answer()


@dp.message(RejectForm.waiting_reason)
async def reject_reason(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    if not message.text or not message.text.strip():
        await message.answer("❗ Напишите причину отказа текстом.")
        return

    data = await state.get_data()
    app_id = data["app_id"]
    reason = message.text.strip()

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
            SET status = 'Отклонена', reject_reason = ?
            WHERE id = ? AND status = 'На рассмотрении'
        """, (reason, app_id))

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
            f"❌ Ваша заявка №{app_id} отклонена.\n\n"
            f"📝 Причина: {reason}\n\n"
            "Вы можете отправить новую заявку."
        )
    except Exception:
        pass

    try:
        await bot.edit_message_reply_markup(
            chat_id=data["admin_chat_id"],
            message_id=data["admin_message_id"],
            reply_markup=None
        )
    except Exception:
        pass

    await message.answer(f"❌ Заявка №{app_id} отклонена.")

    await notify_creators(
        f"❌ Заявка №{app_id} отклонена администратором "
        f"{message.from_user.id}.\nПричина: {reason}"
    )


# =====================================================
# ПАНЕЛЬ АДМИНИСТРАТОРА
# =====================================================

@dp.message(Command("admin"))
async def admin_panel(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ У вас нет доступа.")
        return

    await message.answer(
        "⚙️ Панель администратора",
        reply_markup=admin_panel_keyboard(message.from_user.id)
    )


@dp.callback_query(F.data == "statistics")
async def statistics(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT COUNT(*) FROM applications"
        )
        total = (await cursor.fetchone())[0]

        cursor = await db.execute("""
            SELECT COUNT(*) FROM applications
            WHERE status = 'На рассмотрении'
        """)
        pending = (await cursor.fetchone())[0]

        cursor = await db.execute("""
            SELECT COUNT(*) FROM applications
            WHERE status = 'Одобрена'
        """)
        approved = (await cursor.fetchone())[0]

        cursor = await db.execute("""
            SELECT COUNT(*) FROM applications
            WHERE status = 'Отклонена'
        """)
        rejected = (await cursor.fetchone())[0]

    await callback.message.answer(
        "📊 Статистика бота\n\n"
        f"📨 Всего заявок: {total}\n"
        f"⏳ На рассмотрении: {pending}\n"
        f"✅ Одобрено: {approved}\n"
        f"❌ Отклонено: {rejected}"
    )

    await callback.answer()


# =====================================================
# УПРАВЛЕНИЕ ПРИЁМОМ ЗАЯВОК
# =====================================================

@dp.callback_query(F.data == "applications_control")
async def applications_control(callback: CallbackQuery):
    if not is_creator(callback.from_user.id):
        await callback.answer("Только для создателей.", show_alert=True)
        return

    enabled = await get_applications_enabled()

    status = "🟢 Включён" if enabled else "🔴 Отключён"

    await callback.message.answer(
        f"⚙️ Управление приёмом заявок\n\n"
        f"Текущий статус: {status}",
        reply_markup=applications_control_keyboard(enabled)
    )

    await callback.answer()


@dp.callback_query(F.data == "toggle_applications")
async def toggle_applications(callback: CallbackQuery):
    if not is_creator(callback.from_user.id):
        await callback.answer("Только для создателей.", show_alert=True)
        return

    current = await get_applications_enabled()
    new_value = not current

    await set_applications_enabled(new_value)

    status = "🟢 Включён" if new_value else "🔴 Отключён"

    await callback.message.edit_text(
        f"⚙️ Управление приёмом заявок\n\n"
        f"Текущий статус: {status}",
        reply_markup=applications_control_keyboard(new_value)
    )

    await callback.answer("Настройки сохранены.")


@dp.callback_query(F.data == "back_admin_panel")
async def back_admin_panel(callback: CallbackQuery):
    if not is_creator(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await callback.message.edit_text(
        "⚙️ Панель администратора",
        reply_markup=admin_panel_keyboard(callback.from_user.id)
    )

    await callback.answer()


# =====================================================
# АДМИНИСТРАТОРЫ
# =====================================================

@dp.message(Command("admins"))
async def admins_list(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Нет доступа.")
        return

    await update_admins()

    lines = ["👥 Список администраторов:\n"]

    for admin_id in sorted(ADMIN_IDS):
        try:
            chat = await bot.get_chat(admin_id)
            username = (
                f"@{chat.username}"
                if chat.username
                else "Без username"
            )
        except Exception:
            username = "Без username"

        role = "👑 Создатель" if is_creator(admin_id) else "🛡 Администратор"

        lines.append(
            f"{role}\n"
            f"ID: {admin_id}\n"
            f"Имя: {username}\n"
        )

    await message.answer("\n".join(lines))


@dp.callback_query(F.data == "panel_admins")
async def panel_admins(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await update_admins()

    lines = ["👥 Администраторы:\n"]

    for admin_id in sorted(ADMIN_IDS):
        role = "👑 Создатель" if is_creator(admin_id) else "🛡 Администратор"
        lines.append(f"{role}: {admin_id}")

    await callback.message.answer("\n".join(lines))
    await callback.answer()


@dp.message(Command("addadmin"))
async def add_admin(message: Message):
    if not is_creator(message.from_user.id):
        await message.answer("⛔ Только создатели могут добавлять администраторов.")
        return

    parts = message.text.split()

    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Использование: /addadmin ID")
        return

    new_id = int(parts[1])

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO admins (user_id) VALUES (?)",
            (new_id,)
        )
        await db.commit()

    await update_admins()

    await message.answer(
        f"✅ Пользователь {new_id} добавлен в администраторы."
    )

    try:
        await bot.send_message(
            new_id,
            "🛡 Вы назначены администратором бота.\n"
            "Нажмите /start, чтобы получать уведомления."
        )
    except Exception:
        pass

    await log_action(
        message.from_user.id,
        None,
        f"Добавлен администратор {new_id}"
    )


@dp.message(Command("removeadmin"))
async def remove_admin(message: Message):
    if not is_creator(message.from_user.id):
        await message.answer("⛔ Только создатели могут удалять администраторов.")
        return

    parts = message.text.split()

    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Использование: /removeadmin ID")
        return

    remove_id = int(parts[1])

    if is_creator(remove_id):
        await message.answer("❌ Нельзя удалить создателя бота.")
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "DELETE FROM admins WHERE user_id = ?",
            (remove_id,)
        )
        await db.commit()

    await update_admins()

    await message.answer(
        f"✅ Администратор {remove_id} удалён."
    )

    try:
        await bot.send_message(
            remove_id,
            "ℹ️ Ваши права администратора были сняты."
        )
    except Exception:
        pass

    await log_action(
        message.from_user.id,
        None,
        f"Удалён администратор {remove_id}"
    )


# =====================================================
# ПОИСК ЗАЯВОК
# =====================================================

@dp.message(Command("search"))
async def search_application(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Нет доступа.")
        return

    parts = message.text.split(maxsplit=1)

    if len(parts) < 2:
        await message.answer(
            "Использование: /search ID\n"
            "Можно искать по номеру заявки, статику или Telegram ID."
        )
        return

    query = parts[1].strip()

    async with aiosqlite.connect(DB_PATH) as db:
        if query.isdigit():
            cursor = await db.execute("""
                SELECT id, user_id, username, static, server,
                       status, created_at
                FROM applications
                WHERE id = ? OR user_id = ? OR static = ?
                ORDER BY id DESC
                LIMIT 20
            """, (int(query), int(query), query))
        else:
            cursor = await db.execute("""
                SELECT id, user_id, username, static, server,
                       status, created_at
                FROM applications
                WHERE static LIKE ? OR server LIKE ?
                ORDER BY id DESC
                LIMIT 20
            """, (f"%{query}%", f"%{query}%"))

        rows = await cursor.fetchall()

    if not rows:
        await message.answer("Заявки не найдены.")
        return

    for row in rows:
        app_id, user_id, username, static, server, status, created_at = row

        await message.answer(
            f"📋 Заявка №{app_id}\n\n"
            f"👤 Пользователь: {username}\n"
            f"🆔 Telegram ID: {user_id}\n"
            f"🔢 Статик: {static}\n"
            f"🌐 Сервер: {server}\n"
            f"📌 Статус: {status}\n"
            f"📅 Дата: {created_at}",
            reply_markup=admin_keyboard(app_id)
            if status == "На рассмотрении" else None
        )


@dp.callback_query(F.data == "search_help")
async def search_help(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await callback.message.answer(
        "🔎 Для поиска отправьте команду:\n\n"
        "/search ID\n\n"
        "Можно указать номер заявки, статик или Telegram ID."
    )

    await callback.answer()


# =====================================================
# ИСТОРИЯ ДЕЙСТВИЙ
# =====================================================

@dp.message(Command("history"))
async def history_command(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Нет доступа.")
        return

    await send_history(message)


@dp.callback_query(F.data == "history")
async def history_callback(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    await send_history(callback.message)
    await callback.answer()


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
        await message.answer("История действий пока пуста.")
        return

    for row in rows:
        admin_id, app_id, action, reason, created_at = row

        text = (
            f"📜 Действие: {action}\n"
            f"👤 Администратор: {admin_id}\n"
            f"📋 Заявка: {app_id if app_id else '—'}\n"
            f"📅 Дата: {created_at}"
        )

        if reason:
            text += f"\n📝 Причина: {reason}"

        await message.answer(text)


# =====================================================
# ЗАПУСК
# =====================================================

async def main():
    await init_db()

    logging.info("Бот запущен.")
    await dp.start_polling(bot)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    finally:
        logging.info("Бот остановлен.")

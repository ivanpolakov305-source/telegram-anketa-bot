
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
)
from aiogram.exceptions import TelegramAPIError


# =========================
# НАСТРОЙКИ
# =========================

TOKEN = os.getenv("BOT_TOKEN")

CREATOR_ID = 1538418594

INITIAL_ADMINS = {1538418594, 920955264}

DB_PATH = os.getenv("DB_PATH", "promo_bot.db")

if not TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN в Railway Variables")

bot = Bot(token=TOKEN)
dp = Dispatcher(storage=MemoryStorage())

ADMIN_IDS = set(INITIAL_ADMINS)


# =========================
# СОСТОЯНИЯ
# =========================

class ApplicationForm(StatesGroup):
    photo = State()
    static = State()
    server = State()


class AdminForm(StatesGroup):
    reason = State()
    search = State()


# =========================
# КЛАВИАТУРЫ
# =========================

main_keyboard = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="🎟 Новая заявка")],
        [KeyboardButton(text="📋 Мои заявки")],
        [KeyboardButton(text="❌ Отмена")],
    ],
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


# =========================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# =========================

def is_admin(user_id):
    return user_id in ADMIN_IDS


def now():
    return datetime.now().strftime("%d.%m.%Y %H:%M:%S")


def user_label(username, user_id):
    return f"@{username}" if username else f"ID: {user_id}"


async def notify_creator(text):
    if CREATOR_ID not in ADMIN_IDS:
        return

    try:
        await bot.send_message(CREATOR_ID, text)
    except TelegramAPIError:
        pass


async def log_action(admin_id, app_id, action, reason=None):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO action_logs
            (admin_id, app_id, action, reason, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (admin_id, app_id, action, reason, now()),
        )
        await db.commit()


async def get_application(app_id):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row

        cursor = await db.execute(
            "SELECT * FROM applications WHERE id = ?",
            (app_id,),
        )
        return await cursor.fetchone()


async def get_admin_name(user_id):
    try:
        chat = await bot.get_chat(user_id)
        if chat.username:
            return f"@{chat.username}"
        if chat.full_name:
            return chat.full_name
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


# =========================
# БАЗА ДАННЫХ
# =========================

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:

        await db.execute("""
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
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS admins (
                user_id INTEGER PRIMARY KEY
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS action_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_id INTEGER NOT NULL,
                app_id INTEGER,
                action TEXT NOT NULL,
                reason TEXT,
                created_at TEXT
            )
        """)

        for admin_id in INITIAL_ADMINS:
            await db.execute(
                "INSERT OR IGNORE INTO admins (user_id) VALUES (?)",
                (admin_id,),
            )

        await db.commit()

    await update_admins()


# =========================
# СТАРТ
# =========================

@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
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
        reply_markup=main_keyboard,
    )


# =========================
# ОТМЕНА
# =========================

@dp.message(Command("cancel"))
@dp.message(F.text == "❌ Отмена")
async def cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Действие отменено.",
        reply_markup=main_keyboard,
    )


# =========================
# НОВАЯ ЗАЯВКА
# =========================

@dp.message(Command("new"))
@dp.message(F.text == "🎟 Новая заявка")
async def new_application(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(ApplicationForm.photo)

    await message.answer(
        "📷 Отправь фото или видео подтверждения.",
        reply_markup=main_keyboard,
    )


@dp.message(ApplicationForm.photo, F.photo)
async def receive_photo(message: Message, state: FSMContext):
    await state.update_data(
        media_type="photo",
        file_id=message.photo[-1].file_id,
    )

    await state.set_state(ApplicationForm.static)
    await message.answer("🔢 Введи свой статик (только цифры).")


@dp.message(ApplicationForm.photo, F.video)
async def receive_video(message: Message, state: FSMContext):
    await state.update_data(
        media_type="video",
        file_id=message.video.file_id,
    )

    await state.set_state(ApplicationForm.static)
    await message.answer("🔢 Введи свой статик (только цифры).")


@dp.message(ApplicationForm.photo)
async def invalid_media(message: Message):
    await message.answer("Отправь именно фото или видео.")


@dp.message(ApplicationForm.static)
async def receive_static(message: Message, state: FSMContext):
    static = message.text.strip() if message.text else ""

    if not re.fullmatch(r"\d+", static):
        await message.answer("Статик должен содержать только цифры.")
        return

    await state.update_data(static=static)
    await state.set_state(ApplicationForm.server)

    await message.answer("🌐 Напиши название сервера.")


@dp.message(ApplicationForm.server)
async def receive_server(message: Message, state: FSMContext):
    server = message.text.strip() if message.text else ""

    if not server:
        await message.answer("Напиши название сервера.")
        return

    data = await state.get_data()

    user_id = message.from_user.id
    username = message.from_user.username

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            INSERT INTO applications
            (user_id, username, static, server, media_type,
             file_id, status, created_at)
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
        reply_markup=main_keyboard,
    )

    caption = (
        f"📨 НОВАЯ ЗАЯВКА №{app_id}\n\n"
        f"👤 Пользователь: {user_label(username, user_id)}\n"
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


# =========================
# МОИ ЗАЯВКИ
# =========================

@dp.message(Command("my"))
@dp.message(F.text == "📋 Мои заявки")
async def my_applications(message: Message):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row

        cursor = await db.execute(
            """
            SELECT * FROM applications
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT 10
            """,
            (message.from_user.id,),
        )

        rows = await cursor.fetchall()

    if not rows:
        await message.answer("У тебя пока нет заявок.")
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
            text += f"Причина отказа: {row['reason']}\n"

        text += "\n"

    await message.answer(text)


# =========================
# СПИСОК АДМИНОВ
# =========================

@dp.message(Command("admins"))
async def admins_list(message: Message):
    if not is_admin(message.from_user.id):
        return

    lines = ["👮 Администраторы бота:\n"]

    for admin_id in sorted(ADMIN_IDS):
        name = await get_admin_name(admin_id)

        if admin_id == CREATOR_ID:
            lines.append(f"👑 {name} — создатель")
        else:
            lines.append(f"🛡 {name}")

    await message.answer("\n".join(lines))


# =========================
# ДОБАВЛЕНИЕ АДМИНА
# =========================

@dp.message(Command("addadmin"))
async def add_admin(message: Message):
    if message.from_user.id != CREATOR_ID:
        await message.answer("⛔ Команда доступна только создателю.")
        return

    parts = message.text.split()

    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer(
            "Использование:\n/addadmin ID\n\n"
            "Пример: /addadmin 123456789"
        )
        return

    new_id = int(parts[1])

    if new_id in ADMIN_IDS:
        await message.answer("Этот пользователь уже администратор.")
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO admins (user_id) VALUES (?)",
            (new_id,),
        )
        await db.commit()

    await update_admins()

    await message.answer(f"✅ Администратор {new_id} добавлен.")

    try:
        await bot.send_message(
            new_id,
            "🛡 Тебя добавили в администраторы бота.\n"
            "Напиши /start, чтобы получать уведомления.",
        )
    except TelegramAPIError:
        await message.answer(
            "Пользователь должен сначала открыть бота и нажать /start."
        )

    await log_action(
        CREATOR_ID,
        None,
        f"Добавлен администратор {new_id}",
    )


# =========================
# УДАЛЕНИЕ АДМИНА
# =========================

@dp.message(Command("removeadmin"))
async def remove_admin(message: Message):
    if message.from_user.id != CREATOR_ID:
        await message.answer("⛔ Команда доступна только создателю.")
        return

    parts = message.text.split()

    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer(
            "Использование:\n/removeadmin ID\n\n"
            "Пример: /removeadmin 123456789"
        )
        return

    remove_id = int(parts[1])

    if remove_id == CREATOR_ID:
        await message.answer("Нельзя удалить создателя бота.")
        return

    if remove_id not in ADMIN_IDS:
        await message.answer("Этот пользователь не является администратором.")
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "DELETE FROM admins WHERE user_id = ?",
            (remove_id,),
        )
        await db.commit()

    await update_admins()

    await message.answer(f"✅ Администратор {remove_id} удалён.")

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


# =========================
# ПРОСМОТР ЗАЯВКИ
# =========================

@dp.callback_query(F.data.startswith("view:"))
async def view_application(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    app_id = int(callback.data.split(":")[1])
    row = await get_application(app_id)

    if not row:
        await callback.answer("Заявка не найдена.", show_alert=True)
        return

    text = (
        f"📋 Заявка №{row['id']}\n\n"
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


# =========================
# ВЫДАЧА ЗАЯВКИ
# =========================

@dp.callback_query(F.data.startswith("approve:"))
async def approve_application(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    app_id = int(callback.data.split(":")[1])
    row = await get_application(app_id)

    if not row:
        await callback.answer("Заявка не найдена.", show_alert=True)
        return

    if row["status"] != "На рассмотрении":
        await callback.answer("Заявка уже обработана.", show_alert=True)
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            UPDATE applications
            SET status = ?, reason = NULL
            WHERE id = ?
            """,
            ("Одобрена", app_id),
        )
        await db.commit()

    await log_action(
        callback.from_user.id,
        app_id,
        "Одобрена",
    )

    admin_name = await get_admin_name(callback.from_user.id)

    try:
        await bot.send_message(
            row["user_id"],
            f"✅ Твоя заявка №{app_id} одобрена администрацией!",
        )
    except TelegramAPIError:
        pass

    await notify_creator(
        f"✅ Заявка №{app_id} одобрена.\n"
        f"Администратор: {admin_name}\n"
        f"Пользователь: {row['user_id']}"
    )

    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.answer("Заявка одобрена.")


# =========================
# ОТКАЗ — ЗАПРОС ПРИЧИНЫ
# =========================

@dp.callback_query(F.data.startswith("reject:"))
async def reject_application(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа.", show_alert=True)
        return

    app_id = int(callback.data.split(":")[1])
    row = await get_application(app_id)

    if not row:
        await callback.answer("Заявка не найдена.", show_alert=True)
        return

    if row["status"] != "На рассмотрении":
        await callback.answer("Заявка уже обработана.", show_alert=True)
        return

    await state.clear()
    await state.update_data(app_id=app_id)
    await state.set_state(AdminForm.reason)

    await callback.message.answer(
        f"Напиши причину отказа для заявки №{app_id}."
    )

    await callback.answer()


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
    app_id = data["app_id"]

    row = await get_application(app_id)

    if not row or row["status"] != "На рассмотрении":
        await state.clear()
        await message.answer("Заявка уже обработана или не найдена.")
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            UPDATE applications
            SET status = ?, reason = ?
            WHERE id = ?
            """,
            ("Отклонена", reason, app_id),
        )
        await db.commit()

    await log_action(
        message.from_user.id,
        app_id,
        "Отклонена",
        reason,
    )

    admin_name = await get_admin_name(message.from_user.id)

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

    await message.answer(f"Заявка №{app_id} отклонена.")
    await state.clear()


# =========================
# ПАНЕЛЬ АДМИНА
# =========================

@dp.message(Command("admin"))
async def admin_panel(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Нет доступа.")
        return

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            SELECT status, COUNT(*)
            FROM applications
            GROUP BY status
            """
        )
        rows = await cursor.fetchall()

        total_cursor = await db.execute(
            "SELECT COUNT(*) FROM applications"
        )
        total = (await total_cursor.fetchone())[0]

    stats = {status: count for status, count in rows}

    await message.answer(
        "🛠 ПАНЕЛЬ АДМИНИСТРАТОРА\n\n"
        f"📨 Всего заявок: {total}\n"
        f"⏳ На рассмотрении: {stats.get('На рассмотрении', 0)}\n"
        f"✅ Одобрено: {stats.get('Одобрена', 0)}\n"
        f"❌ Отклонено: {stats.get('Отклонена', 0)}\n\n"
        "🔎 Поиск: /search\n"
        "📜 История: /history\n"
        "👮 Администраторы: /admins"
    )


# =========================
# ПОИСК
# =========================

@dp.message(Command("search"))
async def search_start(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    await state.set_state(AdminForm.search)
    await message.answer(
        "Введи номер заявки, статик или Telegram ID пользователя."
    )


@dp.message(AdminForm.search)
async def search_application(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    query = message.text.strip() if message.text else ""

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row

        if query.isdigit():
            cursor = await db.execute(
                """
                SELECT * FROM applications
                WHERE id = ? OR static = ? OR user_id = ?
                ORDER BY id DESC LIMIT 10
                """,
                (int(query), query, int(query)),
            )
        else:
            cursor = await db.execute(
                """
                SELECT * FROM applications
                WHERE static = ?
                ORDER BY id DESC LIMIT 10
                """,
                (query,),
            )

        rows = await cursor.fetchall()

    await state.clear()

    if not rows:
        await message.answer("Ничего не найдено.")
        return

    for row in rows:
        await message.answer(
            f"Заявка №{row['id']}\n"
            f"Пользователь: {row['user_id']}\n"
            f"Статик: {row['static']}\n"
            f"Сервер: {row['server']}\n"
            f"Статус: {row['status']}",
            reply_markup=admin_keyboard(row["id"])
            if row["status"] == "На рассмотрении"
            else None,
        )


# =========================
# ИСТОРИЯ ДЕЙСТВИЙ
# =========================

@dp.message(Command("history"))
async def action_history(message: Message):
    if not is_admin(message.from_user.id):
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
        await message.answer("История действий пока пуста.")
        return

    text = "📜 ПОСЛЕДНИЕ ДЕЙСТВИЯ\n\n"

    for admin_id, app_id, action, reason, created_at in rows:
        text += (
            f"👮 Администратор: {admin_id}\n"
            f"📋 Заявка: {app_id if app_id else '—'}\n"
            f"Действие: {action}\n"
            f"Дата: {created_at}\n"
        )

        if reason:
            text += f"Причина: {reason}\n"

        text += "\n"

    await message.answer(text)


# =========================
# ЗАПУСК
# =========================

async def main():
    await init_db()

    print("Бот запущен!")

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())


import asyncio
import os
import re
import aiosqlite

from datetime import datetime
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message, CallbackQuery,
    ReplyKeyboardMarkup, KeyboardButton,
    InlineKeyboardMarkup, InlineKeyboardButton
)

TOKEN = os.getenv("BOT_TOKEN")

ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "1538418594").split(",")
    if x.strip().isdigit()
}

CREATOR_ID = 1538418594
DB_PATH = os.getenv("DB_PATH", "promo_bot.db")

if not TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN в Railway.")

bot = Bot(token=TOKEN)
dp = Dispatcher(storage=MemoryStorage())


# ---------- СОСТОЯНИЯ ----------

class Form(StatesGroup):
    photo = State()
    static = State()
    server = State()


class AdminForm(StatesGroup):
    reason = State()
    search = State()


# ---------- КНОПКИ ----------

BTN_NEW = "🎟 Новая заявка"
BTN_MY = "📋 Мои заявки"
BTN_CANCEL = "❌ Отмена"

main_keyboard = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text=BTN_NEW)],
        [KeyboardButton(text=BTN_MY)],
        [KeyboardButton(text=BTN_CANCEL)]
    ],
    resize_keyboard=True
)


def admin_keyboard(app_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="✅ Выдать",
                callback_data=f"approve:{app_id}"
            ),
            InlineKeyboardButton(
                text="❌ Отказать",
                callback_data=f"reject:{app_id}"
            )
        ],
        [
            InlineKeyboardButton(
                text="👁 Посмотреть заявку",
                callback_data=f"view:{app_id}"
            )
        ]
    ])


def admin_panel_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="📊 Статистика",
            callback_data="stats"
        )],
        [InlineKeyboardButton(
            text="🔎 Поиск пользователя",
            callback_data="search"
        )]
    ])


def username_text(username):
    return f"@{username}" if username else "не указан"


# ---------- БАЗА ДАННЫХ ----------

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS applications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                username TEXT,
                static TEXT NOT NULL,
                server TEXT NOT NULL,
                media_type TEXT NOT NULL,
                file_id TEXT NOT NULL,
                status TEXT DEFAULT 'На рассмотрении',
                reason TEXT,
                created_at TEXT NOT NULL
            )
        """)
        await db.commit()


async def get_application(app_id):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row

        cursor = await db.execute(
            "SELECT * FROM applications WHERE id = ?",
            (app_id,)
        )

        return await cursor.fetchone()


# ---------- СТАРТ И МЕНЮ ----------

@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()

    await message.answer(
        "👋 Добро пожаловать!\n\n"
        "Рады видеть тебя в нашем боте! 🎟\n\n"
        "Здесь ты можешь подать заявку на получение "
        "выплаты за промокод, отправить подтверждение "
        "и следить за статусом своей заявки.\n\n"
        "📋 Как это работает:\n"
        "1. Нажми «Новая заявка».\n"
        "2. Отправь фото или видео подтверждения.\n"
        "3. Укажи статик и название сервера.\n"
        "4. Дождись решения администратора.\n\n"
        "⏳ Заявки обрабатываются администрацией.\n\n"
        "Удачи! 🍀",
        reply_markup=main_keyboard
    )


@dp.message(Command("cancel"))
@dp.message(F.text == BTN_CANCEL)
async def cancel(message: Message, state: FSMContext):
    await state.clear()

    await message.answer(
        "Действие отменено. Вы вернулись в меню.",
        reply_markup=main_keyboard
    )


# ---------- КОМАНДА СПИСКА АДМИНИСТРАТОРОВ ----------

@dp.message(Command("admins"))
async def show_admins(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        await message.answer(
            "⛔ У тебя нет доступа к этой команде."
        )
        return

    lines = ["👮 <b>Список администраторов:</b>\n"]

    for admin_id in sorted(ADMIN_IDS):
        try:
            chat = await bot.get_chat(admin_id)

            if chat.username:
                name = f"@{chat.username}"
            else:
                name = str(admin_id)

        except Exception as error:
            print(
                f"Не удалось получить данные администратора "
                f"{admin_id}: {error}"
            )
            name = str(admin_id)

        if admin_id == CREATOR_ID:
            lines.append(f"👑 <b>Создатель:</b> {name}")
        else:
            lines.append(f"🛡 <b>Администратор:</b> {name}")

    lines.append(
        f"\nВсего администраторов: <b>{len(ADMIN_IDS)}</b>"
    )

    await message.answer(
        "\n".join(lines),
        parse_mode="HTML"
    )


# ---------- АДМИН-ПАНЕЛЬ ----------

@dp.message(Command("admin"))
async def admin_panel(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        await message.answer("⛔ Нет доступа.")
        return

    await message.answer(
        "🛠 Панель администратора",
        reply_markup=admin_panel_keyboard()
    )


# ---------- НОВАЯ ЗАЯВКА ----------

@dp.message(F.text == BTN_NEW)
async def new_application(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(Form.photo)

    await message.answer(
        "📸 Отправьте фото или видео подтверждения."
    )


@dp.message(Form.photo, F.photo | F.video)
async def get_photo(message: Message, state: FSMContext):
    if message.photo:
        media_type = "photo"
        file_id = message.photo[-1].file_id
    else:
        media_type = "video"
        file_id = message.video.file_id

    await state.update_data(
        media_type=media_type,
        file_id=file_id
    )

    await state.set_state(Form.static)

    await message.answer(
        "🔢 Теперь отправьте статик (только цифры)."
    )


@dp.message(Form.photo)
async def wrong_media(message: Message):
    await message.answer(
        "Пожалуйста, отправьте фото или видео."
    )


# ---------- СТАТИК ----------

@dp.message(Form.static)
async def get_static(message: Message, state: FSMContext):
    if not message.text or not re.fullmatch(
        r"\d+", message.text.strip()
    ):
        await message.answer(
            "❗ Статик должен содержать только цифры."
        )
        return

    await state.update_data(
        static=message.text.strip()
    )

    await state.set_state(Form.server)

    await message.answer(
        "🌐 Укажите название сервера."
    )


# ---------- СЕРВЕР И СОЗДАНИЕ ЗАЯВКИ ----------

@dp.message(Form.server)
async def get_server(message: Message, state: FSMContext):
    if not message.text or not message.text.strip():
        await message.answer(
            "Укажите название сервера текстом."
        )
        return

    data = await state.get_data()

    user_id = message.from_user.id
    username = message.from_user.username
    server = message.text.strip()
    created_at = datetime.now().strftime("%d.%m.%Y %H:%M")

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            INSERT INTO applications
            (user_id, username, static, server, media_type,
             file_id, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            user_id,
            username,
            data["static"],
            server,
            data["media_type"],
            data["file_id"],
            "На рассмотрении",
            created_at
        ))

        app_id = cursor.lastrowid
        await db.commit()

    caption = (
        f"📨 Новая заявка №{app_id}\n\n"
        f"👤 Пользователь: {username_text(username)}\n"
        f"🔢 Статик: {data['static']}\n"
        f"🌐 Сервер: {server}\n"
        f"📅 Дата: {created_at}\n"
        f"📌 Статус: На рассмотрении"
    )

    sent = 0

    for admin_id in ADMIN_IDS:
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

            sent += 1

        except Exception as error:
            print(
                f"Не удалось отправить заявку админу "
                f"{admin_id}: {error}"
            )

    await state.clear()

    if sent:
        await message.answer(
            "✅ Заявка отправлена администраторам!\n"
            "Ожидайте решения.",
            reply_markup=main_keyboard
        )
    else:
        await message.answer(
            "⚠️ Заявка сохранена, но не удалось "
            "отправить её администраторам.",
            reply_markup=main_keyboard
        )


# ---------- МОИ ЗАЯВКИ ----------

@dp.message(F.text == BTN_MY)
async def my_applications(message: Message):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT id, status, created_at, reason
            FROM applications
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT 10
        """, (message.from_user.id,))

        rows = await cursor.fetchall()

    if not rows:
        await message.answer(
            "У вас пока нет заявок."
        )
        return

    text = "📋 Ваши последние заявки:\n\n"

    for app_id, status, created_at, reason in rows:
        text += (
            f"Заявка №{app_id}\n"
            f"📅 {created_at}\n"
            f"📌 Статус: {status}\n"
        )

        if reason:
            text += f"💬 Причина отказа: {reason}\n"

        text += "\n"

    await message.answer(text)


# ---------- ПРОСМОТР ЗАЯВКИ ----------

@dp.callback_query(F.data.startswith("view:"))
async def view_application(call: CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer(
            "Нет доступа.",
            show_alert=True
        )
        return

    app_id = int(call.data.split(":")[1])
    app = await get_application(app_id)

    if not app:
        await call.answer(
            "Заявка не найдена.",
            show_alert=True
        )
        return

    text = (
        f"📨 Заявка №{app['id']}\n\n"
        f"👤 Пользователь: {username_text(app['username'])}\n"
        f"🔢 Статик: {app['static']}\n"
        f"🌐 Сервер: {app['server']}\n"
        f"📅 Дата: {app['created_at']}\n"
        f"📌 Статус: {app['status']}"
    )

    if app["reason"]:
        text += f"\n💬 Причина отказа: {app['reason']}"

    await call.message.answer(text)
    await call.answer()


# ---------- ОДОБРЕНИЕ ----------

@dp.callback_query(F.data.startswith("approve:"))
async def approve_application(call: CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer(
            "Нет доступа.",
            show_alert=True
        )
        return

    app_id = int(call.data.split(":")[1])
    app = await get_application(app_id)

    if not app or app["status"] != "На рассмотрении":
        await call.answer(
            "Заявка уже обработана.",
            show_alert=True
        )
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE applications SET status = ? WHERE id = ?",
            ("Одобрена", app_id)
        )
        await db.commit()

    try:
        await bot.send_message(
            app["user_id"],
            f"✅ Ваша заявка №{app_id} одобрена!"
        )
    except Exception as error:
        print(
            f"Не удалось уведомить пользователя: {error}"
        )

    await call.message.edit_caption(
        caption=(call.message.caption or "") + "\n\n✅ ОДОБРЕНО",
        reply_markup=None
    )

    await call.answer("Заявка одобрена!")


# ---------- ОТКАЗ ----------

@dp.callback_query(F.data.startswith("reject:"))
async def reject_application(
    call: CallbackQuery,
    state: FSMContext
):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer(
            "Нет доступа.",
            show_alert=True
        )
        return

    app_id = int(call.data.split(":")[1])
    app = await get_application(app_id)

    if not app or app["status"] != "На рассмотрении":
        await call.answer(
            "Заявка уже обработана.",
            show_alert=True
        )
        return

    await state.update_data(
        app_id=app_id,
        admin_chat_id=call.message.chat.id,
        admin_message_id=call.message.message_id
    )

    await state.set_state(AdminForm.reason)

    await call.message.answer(
        f"Напишите причину отказа для заявки №{app_id}."
    )

    await call.answer()


@dp.message(AdminForm.reason)
async def reject_reason(message: Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return

    if not message.text or not message.text.strip():
        await message.answer(
            "Напишите причину текстом."
        )
        return

    data = await state.get_data()
    app_id = data["app_id"]
    reason = message.text.strip()

    app = await get_application(app_id)

    if not app or app["status"] != "На рассмотрении":
        await state.clear()
        await message.answer(
            "Заявка уже обработана."
        )
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            UPDATE applications
            SET status = ?, reason = ?
            WHERE id = ?
        """, ("Отклонена", reason, app_id))

        await db.commit()

    try:
        await bot.send_message(
            app["user_id"],
            f"❌ Ваша заявка №{app_id} отклонена.\n\n"
            f"Причина: {reason}\n\n"
            f"Вы можете сразу отправить новую заявку."
        )
    except Exception as error:
        print(
            f"Не удалось уведомить пользователя: {error}"
        )

    try:
        await bot.edit_message_caption(
            chat_id=data["admin_chat_id"],
            message_id=data["admin_message_id"],
            caption=(
                f"📨 Заявка №{app_id}\n\n"
                f"👤 Пользователь: {username_text(app['username'])}\n"
                f"🔢 Статик: {app['static']}\n"
                f"🌐 Сервер: {app['server']}\n"
                f"📅 Дата: {app['created_at']}\n"
                f"📌 Статус: Отклонена\n"
                f"💬 Причина: {reason}"
            ),
            reply_markup=None
        )
    except Exception as error:
        print(
            f"Не удалось обновить сообщение админа: {error}"
        )

    await state.clear()
    await message.answer("❌ Отказ оформлен.")


# ---------- АДМИН-ПАНЕЛЬ: СТАТИСТИКА ----------

@dp.callback_query(F.data == "stats")
async def statistics(call: CallbackQuery):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer(
            "Нет доступа.",
            show_alert=True
        )
        return

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            SELECT
                COUNT(*),
                SUM(CASE WHEN status = 'Одобрена' THEN 1 ELSE 0 END),
                SUM(CASE WHEN status = 'Отклонена' THEN 1 ELSE 0 END),
                SUM(CASE WHEN status = 'На рассмотрении' THEN 1 ELSE 0 END)
            FROM applications
        """)

        total, approved, rejected, pending = await cursor.fetchone()

    await call.message.answer(
        "📊 Статистика заявок\n\n"
        f"📨 Всего: {total or 0}\n"
        f"✅ Одобрено: {approved or 0}\n"
        f"❌ Отклонено: {rejected or 0}\n"
        f"⏳ На рассмотрении: {pending or 0}"
    )

    await call.answer()


# ---------- ПОИСК ----------

@dp.callback_query(F.data == "search")
async def search_start(
    call: CallbackQuery,
    state: FSMContext
):
    if call.from_user.id not in ADMIN_IDS:
        await call.answer(
            "Нет доступа.",
            show_alert=True
        )
        return

    await state.set_state(AdminForm.search)

    await call.message.answer(
        "🔎 Отправьте Telegram-ник (например, @username) "
        "или числовой ID."
    )

    await call.answer()


@dp.message(AdminForm.search)
async def search_user(message: Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return

    if not message.text:
        await message.answer(
            "Отправьте ник или числовой ID текстом."
        )
        return

    query = message.text.strip().lstrip("@")

    async with aiosqlite.connect(DB_PATH) as db:
        if query.isdigit():
            cursor = await db.execute("""
                SELECT id, username, status, created_at
                FROM applications
                WHERE user_id = ?
                ORDER BY id DESC LIMIT 10
            """, (int(query),))
        else:
            cursor = await db.execute("""
                SELECT id, username, status, created_at
                FROM applications
                WHERE LOWER(username) = LOWER(?)
                ORDER BY id DESC LIMIT 10
            """, (query,))

        rows = await cursor.fetchall()

    await state.clear()

    if not rows:
        await message.answer(
            "Заявки пользователя не найдены."
        )
        return

    text = "🔎 Результаты поиска:\n\n"

    for app_id, username, status, created_at in rows:
        text += (
            f"Заявка №{app_id}\n"
            f"👤 {username_text(username)}\n"
            f"📌 {status}\n"
            f"📅 {created_at}\n\n"
        )

    await message.answer(text)


# ---------- ОСТАЛЬНЫЕ СООБЩЕНИЯ ----------

@dp.message()
async def other_messages(message: Message):
    await message.answer(
        "🎟 Используйте кнопки меню или отправьте /start.",
        reply_markup=main_keyboard
    )


# ---------- ЗАПУСК ----------

async def main():
    await init_db()

    print("Бот запущен!")

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

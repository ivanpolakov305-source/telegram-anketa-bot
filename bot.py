
import asyncio
import os
import uuid
from html import escape

import asyncpg

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from aiogram.exceptions import TelegramBadRequest


# =========================
# НАСТРОЙКИ
# =========================

TOKEN = os.getenv("BOT_TOKEN")
DATABASE_URL = os.getenv("DATABASE_URL")

ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "1538418594").split(",")
    if x.strip()
}

COOLDOWN_SECONDS = 300

if not TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN")

if not DATABASE_URL:
    raise RuntimeError("Не задан DATABASE_URL. Подключите PostgreSQL в Railway.")

bot = Bot(token=TOKEN)
dp = Dispatcher(storage=MemoryStorage())

db = None


# =========================
# СОСТОЯНИЯ
# =========================

class Form(StatesGroup):
    photo = State()
    static = State()
    server = State()


class RejectForm(StatesGroup):
    reason = State()


# =========================
# КЛАВИАТУРЫ
# =========================

def main_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="📝 Подать заявку",
                callback_data="new_application"
            )
        ],
        [
            InlineKeyboardButton(
                text="📋 Мои заявки",
                callback_data="my_applications"
            )
        ]
    ])


def cancel_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="❌ Отменить",
                callback_data="cancel_form"
            )
        ]
    ])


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
        ]
    ])


def progress(step):
    bars = ["▫️", "▫️", "▫️"]

    for i in range(step):
        bars[i] = "🟦"

    return " ".join(bars)


# =========================
# БАЗА ДАННЫХ
# =========================

async def init_db():
    global db

    db = await asyncpg.create_pool(DATABASE_URL)

    async with db.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS applications (
                id TEXT PRIMARY KEY,
                user_id BIGINT NOT NULL,
                username TEXT NOT NULL,
                media_type TEXT NOT NULL,
                media_id TEXT NOT NULL,
                static TEXT NOT NULL,
                server TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                reason TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS admin_messages (
                id BIGSERIAL PRIMARY KEY,
                app_id TEXT NOT NULL REFERENCES applications(id)
                    ON DELETE CASCADE,
                admin_id BIGINT NOT NULL,
                message_id BIGINT NOT NULL
            )
        """)

        await conn.execute("""
            CREATE TABLE IF NOT EXISTS user_cooldowns (
                user_id BIGINT PRIMARY KEY,
                until_time TIMESTAMPTZ NOT NULL
            )
        """)

    print("PostgreSQL подключена")


async def get_cooldown(user_id):
    async with db.acquire() as conn:
        row = await conn.fetchrow("""
            SELECT EXTRACT(
                EPOCH FROM (until_time - NOW())
            ) AS remaining
            FROM user_cooldowns
            WHERE user_id = $1
        """, user_id)

    if not row:
        return 0

    return max(0, int(row["remaining"] or 0))


async def set_cooldown(user_id):
    async with db.acquire() as conn:
        await conn.execute("""
            INSERT INTO user_cooldowns (user_id, until_time)
            VALUES ($1, NOW() + INTERVAL '5 minutes')
            ON CONFLICT (user_id)
            DO UPDATE SET until_time = EXCLUDED.until_time
        """, user_id)


async def remove_cooldown(user_id):
    async with db.acquire() as conn:
        await conn.execute("""
            DELETE FROM user_cooldowns
            WHERE user_id = $1
        """, user_id)


async def get_application(app_id):
    async with db.acquire() as conn:
        return await conn.fetchrow("""
            SELECT * FROM applications
            WHERE id = $1
        """, app_id)


async def update_admin_messages(app_id, status_text):
    app = await get_application(app_id)

    if not app:
        return

    caption = (
        "📩 <b>ЗАЯВКА</b>\n\n"
        f"🆔 Номер: <code>{escape(app['id'])}</code>\n"
        f"👤 Пользователь: {escape(app['username'])}\n"
        f"🔢 Статик: <code>{escape(app['static'])}</code>\n"
        f"🎮 Сервер: {escape(app['server'])}\n\n"
        f"{status_text}"
    )

    async with db.acquire() as conn:
        rows = await conn.fetch("""
            SELECT admin_id, message_id
            FROM admin_messages
            WHERE app_id = $1
        """, app_id)

    for row in rows:
        try:
            await bot.edit_message_caption(
                chat_id=row["admin_id"],
                message_id=row["message_id"],
                caption=caption,
                parse_mode="HTML",
                reply_markup=None
            )
        except TelegramBadRequest:
            pass
        except Exception as error:
            print("Ошибка обновления сообщения:", error)


# =========================
# СТАРТ
# =========================

@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()

    await message.answer(
        "🎟 <b>PROMO BOT</b>\n\n"
        "Здравствуйте! 👋\n\n"
        "Если вы пришли по поводу промокодов, "
        "вам сюда!\n\n"
        "Здесь можно подать заявку и узнать её статус.\n\n"
        "👇 Выберите действие:",
        reply_markup=main_menu(),
        parse_mode="HTML"
    )


# =========================
# НАЧАЛО АНКЕТЫ
# =========================

@dp.callback_query(F.data == "new_application")
async def new_application(callback: CallbackQuery, state: FSMContext):
    user_id = callback.from_user.id

    remaining = await get_cooldown(user_id)

    if remaining > 0:
        minutes = remaining // 60
        seconds = remaining % 60

        await callback.answer(
            f"⏳ Подождите {minutes} мин. {seconds} сек.",
            show_alert=True
        )
        return

    await state.clear()
    await state.set_state(Form.photo)

    await callback.message.answer(
        "🎟 <b>НОВАЯ ЗАЯВКА</b>\n\n"
        f"{progress(1)}\n\n"
        "📸 <b>Шаг 1 из 3 — доказательство</b>\n\n"
        "Отправьте фотографию или видео, "
        "где видно, что вы вводили промокод.",
        reply_markup=cancel_keyboard(),
        parse_mode="HTML"
    )

    await callback.answer()


# =========================
# ОТМЕНА АНКЕТЫ
# =========================

@dp.callback_query(F.data == "cancel_form")
async def cancel_form(callback: CallbackQuery, state: FSMContext):
    await state.clear()

    await callback.message.answer(
        "❌ Заполнение анкеты отменено.",
        reply_markup=main_menu()
    )

    await callback.answer()


# =========================
# ФОТО ИЛИ ВИДЕО
# =========================

@dp.message(Form.photo, F.photo | F.video)
async def get_media(message: Message, state: FSMContext):
    if message.photo:
        media_type = "photo"
        media_id = message.photo[-1].file_id
    else:
        media_type = "video"
        media_id = message.video.file_id

    await state.update_data(
        media_type=media_type,
        media_id=media_id
    )

    await state.set_state(Form.static)

    await message.answer(
        "🎟 <b>PROMO BOT</b>\n\n"
        f"{progress(2)}\n\n"
        "🔢 <b>Шаг 2 из 3 — статик</b>\n\n"
        "Введите свой статик (только цифры).",
        reply_markup=cancel_keyboard(),
        parse_mode="HTML"
    )


@dp.message(Form.photo)
async def wrong_media(message: Message):
    await message.answer("❗ Отправьте фотографию или видео.")


# =========================
# СТАТИК
# =========================

@dp.message(Form.static)
async def get_static(message: Message, state: FSMContext):
    static = (message.text or "").strip()

    if not static.isdecimal():
        await message.answer(
            "❗ Статик должен содержать только цифры."
        )
        return

    await state.update_data(static=static)
    await state.set_state(Form.server)

    await message.answer(
        "🎟 <b>PROMO BOT</b>\n\n"
        f"{progress(3)}\n\n"
        "🎮 <b>Шаг 3 из 3 — сервер</b>\n\n"
        "Напишите название вашего сервера.",
        reply_markup=cancel_keyboard(),
        parse_mode="HTML"
    )


# =========================
# СЕРВЕР И ОТПРАВКА ЗАЯВКИ
# =========================

@dp.message(Form.server)
async def get_server(message: Message, state: FSMContext):
    server = (message.text or "").strip()

    if not server:
        await message.answer("❗ Напишите название сервера.")
        return

    if len(server) > 100:
        await message.answer("❗ Название сервера слишком длинное.")
        return

    data = await state.get_data()

    app_id = uuid.uuid4().hex[:12]

    username = (
        f"@{message.from_user.username}"
        if message.from_user.username
        else "не указан"
    )

    caption = (
        "📩 <b>НОВАЯ ЗАЯВКА</b>\n\n"
        f"🆔 Номер: <code>{app_id}</code>\n"
        f"👤 Пользователь: {escape(username)}\n"
        f"🔢 Статик: <code>{escape(data['static'])}</code>\n"
        f"🎮 Сервер: {escape(server)}\n\n"
        "⏳ Ожидает проверки."
    )

    async with db.acquire() as conn:
        await conn.execute("""
            INSERT INTO applications (
                id, user_id, username, media_type,
                media_id, static, server, status
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, 'pending')
        """,
            app_id,
            message.from_user.id,
            username,
            data["media_type"],
            data["media_id"],
            data["static"],
            server
        )

    sent_count = 0

    for admin_id in ADMIN_IDS:
        try:
            if data["media_type"] == "photo":
                sent = await bot.send_photo(
                    chat_id=admin_id,
                    photo=data["media_id"],
                    caption=caption,
                    reply_markup=admin_keyboard(app_id),
                    parse_mode="HTML"
                )
            else:
                sent = await bot.send_video(
                    chat_id=admin_id,
                    video=data["media_id"],
                    caption=caption,
                    reply_markup=admin_keyboard(app_id),
                    parse_mode="HTML"
                )

            async with db.acquire() as conn:
                await conn.execute("""
                    INSERT INTO admin_messages (
                        app_id, admin_id, message_id
                    )
                    VALUES ($1, $2, $3)
                """, app_id, admin_id, sent.message_id)

            sent_count += 1

        except Exception as error:
            print(f"Не удалось отправить заявку админу {admin_id}:", error)

    if sent_count == 0:
        async with db.acquire() as conn:
            await conn.execute("""
                DELETE FROM applications WHERE id = $1
            """, app_id)

        await message.answer(
            "❌ Не удалось передать заявку администраторам. "
            "Попробуйте позже."
        )
        await state.clear()
        return

    await set_cooldown(message.from_user.id)

    await message.answer(
        "🎉 <b>ЗАЯВКА ОТПРАВЛЕНА!</b>\n\n"
        "Ваша анкета передана администратору.\n"
        "Ожидайте решения. 📩\n\n"
        "⏳ Следующую заявку можно отправить через 5 минут.",
        reply_markup=main_menu(),
        parse_mode="HTML"
    )

    await state.clear()


# =========================
# МОИ ЗАЯВКИ
# =========================

@dp.callback_query(F.data == "my_applications")
async def my_applications(callback: CallbackQuery):
    async with db.acquire() as conn:
        rows = await conn.fetch("""
            SELECT id, server, status, reason
            FROM applications
            WHERE user_id = $1
            ORDER BY created_at DESC
            LIMIT 10
        """, callback.from_user.id)

    if not rows:
        await callback.message.answer(
            "📋 У вас пока нет заявок.",
            reply_markup=main_menu()
        )
        await callback.answer()
        return

    status_names = {
        "pending": "⏳ На рассмотрении",
        "awaiting_reason": "⏳ Обрабатывается",
        "approved": "✅ Одобрена",
        "rejected": "❌ Отклонена"
    }

    text = "📋 <b>ВАШИ ПОСЛЕДНИЕ ЗАЯВКИ</b>\n\n"

    for app in rows:
        text += (
            f"🆔 <code>{escape(app['id'])}</code>\n"
            f"🎮 Сервер: {escape(app['server'])}\n"
            f"Статус: {status_names.get(app['status'], 'Неизвестно')}\n"
        )

        if app["reason"]:
            text += f"Причина: {escape(app['reason'])}\n"

        text += "\n"

    await callback.message.answer(
        text,
        reply_markup=main_menu(),
        parse_mode="HTML"
    )

    await callback.answer()


# =========================
# ОДОБРЕНИЕ ЗАЯВКИ
# =========================

@dp.callback_query(F.data.startswith("approve:"))
async def approve(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer("Нет доступа.", show_alert=True)
        return

    app_id = callback.data.split(":", 1)[1]

    async with db.acquire() as conn:
        app = await conn.fetchrow("""
            UPDATE applications
            SET status = 'approved'
            WHERE id = $1 AND status = 'pending'
            RETURNING user_id
        """, app_id)

    if not app:
        await callback.answer(
            "Заявка уже обработана.",
            show_alert=True
        )
        return

    await update_admin_messages(
        app_id,
        "✅ <b>ЗАЯВКА ОДОБРЕНА</b>"
    )

    try:
        await bot.send_message(
            app["user_id"],
            "🎉 <b>ВАША ЗАЯВКА ОДОБРЕНА!</b>\n\n"
            "Поздравляем!",
            parse_mode="HTML"
        )
    except Exception as error:
        print("Не удалось уведомить пользователя:", error)

    await callback.answer("Заявка одобрена!")


# =========================
# ОТКАЗ В ЗАЯВКЕ
# =========================

@dp.callback_query(F.data.startswith("reject:"))
async def reject(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer("Нет доступа.", show_alert=True)
        return

    app_id = callback.data.split(":", 1)[1]

    async with db.acquire() as conn:
        app = await conn.fetchrow("""
            UPDATE applications
            SET status = 'awaiting_reason'
            WHERE id = $1 AND status = 'pending'
            RETURNING user_id
        """, app_id)

    if not app:
        await callback.answer(
            "Заявка уже обработана.",
            show_alert=True
        )
        return

    await state.clear()
    await state.update_data(reject_app_id=app_id)
    await state.set_state(RejectForm.reason)

    await callback.message.answer(
        "✏️ <b>ПРИЧИНА ОТКАЗА</b>\n\n"
        "Напишите причину отказа для пользователя.\n\n"
        "Для отмены отправьте /cancel.",
        parse_mode="HTML"
    )

    await callback.answer()


# =========================
# ПРИЧИНА ОТКАЗА
# =========================

@dp.message(RejectForm.reason)
async def reject_reason(message: Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return

    reason = (message.text or "").strip()

    if not reason:
        await message.answer("Напишите причину текстом.")
        return

    if len(reason) > 500:
        await message.answer("Причина слишком длинная. Максимум 500 символов.")
        return

    data = await state.get_data()
    app_id = data.get("reject_app_id")

    async with db.acquire() as conn:
        app = await conn.fetchrow("""
            UPDATE applications
            SET status = 'rejected', reason = $2
            WHERE id = $1 AND status = 'awaiting_reason'
            RETURNING user_id
        """, app_id, reason)

    if not app:
        await message.answer("Заявка уже обработана или не найдена.")
        await state.clear()
        return

    # После отказа новая заявка разрешена сразу
    await remove_cooldown(app["user_id"])

    await update_admin_messages(
        app_id,
        "❌ <b>ЗАЯВКА ОТКЛОНЕНА</b>\n"
        f"Причина: {escape(reason)}"
    )

    try:
        await bot.send_message(
            app["user_id"],
            "❌ <b>ВАША ЗАЯВКА ОТКЛОНЕНА</b>\n\n"
            f"Причина: {escape(reason)}\n\n"
            "🔄 Вы можете сразу подать новую заявку!",
            parse_mode="HTML",
            reply_markup=main_menu()
        )
    except Exception as error:
        print("Не удалось уведомить пользователя:", error)

    await message.answer("❌ Заявка отклонена.")
    await state.clear()


# =========================
# ОТМЕНА КОМАНДОЙ
# =========================

@dp.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext):
    data = await state.get_data()
    app_id = data.get("reject_app_id")

    if message.from_user.id in ADMIN_IDS and app_id:
        async with db.acquire() as conn:
            await conn.execute("""
                UPDATE applications
                SET status = 'pending'
                WHERE id = $1 AND status = 'awaiting_reason'
            """, app_id)

    await state.clear()

    await message.answer(
        "❌ Действие отменено.",
        reply_markup=main_menu()
    )


# =========================
# НЕПОДХОДЯЩИЕ СООБЩЕНИЯ
# =========================

@dp.message()
async def other_messages(message: Message):
    await message.answer(
        "🎟 Используйте кнопки меню или отправьте /start."
    )


# =========================
# ЗАПУСК
# =========================

async def main():
    await init_db()

    print("PROMO BOT 3.0 запущен")

    try:
        await dp.start_polling(bot)
    finally:
        await db.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())

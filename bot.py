
import asyncio
import os
import html
import aiosqlite

from datetime import datetime, timedelta, timezone
from pathlib import Path

from aiogram import Bot, Dispatcher, Router, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart, Command
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    Message,
    CallbackQuery,
    ReplyKeyboardMarkup,
    KeyboardButton,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from aiogram.exceptions import TelegramBadRequest


# =========================
# НАСТРОЙКИ
# =========================

TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip()
}

DB_PATH = os.getenv("DB_PATH", "bot.db")
COOLDOWN_MINUTES = 5

if not TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN")

if not ADMIN_IDS:
    raise RuntimeError("Не задан ADMIN_IDS")


bot = Bot(
    TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)

dp = Dispatcher()
router = Router()
dp.include_router(router)


# =========================
# СОСТОЯНИЯ АНКЕТЫ
# =========================

class ApplicationForm(StatesGroup):
    waiting_media = State()
    waiting_static = State()
    waiting_server = State()


class RejectForm(StatesGroup):
    waiting_reason = State()


# =========================
# КЛАВИАТУРЫ
# =========================

main_keyboard = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="📝 Подать заявку")],
        [KeyboardButton(text="📄 Мои заявки")],
        [KeyboardButton(text="❌ Отмена")],
    ],
    resize_keyboard=True
)


def admin_keyboard(app_id):
    return InlineKeyboardMarkup(
        inline_keyboard=[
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
        ]
    )


# =========================
# БАЗА SQLITE
# =========================

async def init_db():
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS applications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                username TEXT,
                static TEXT NOT NULL,
                server TEXT NOT NULL,
                media_type TEXT NOT NULL,
                media_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                reject_reason TEXT,
                created_at TEXT NOT NULL
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS cooldowns (
                user_id INTEGER PRIMARY KEY,
                until_time TEXT NOT NULL
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS admin_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                app_id INTEGER NOT NULL,
                admin_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL
            )
        """)

        await db.commit()

    print("SQLite подключена")


async def get_db():
    return await aiosqlite.connect(DB_PATH)


async def get_cooldown(user_id):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT until_time FROM cooldowns WHERE user_id = ?",
            (user_id,)
        ) as cursor:
            row = await cursor.fetchone()

    if not row:
        return None

    until = datetime.fromisoformat(row[0])
    now = datetime.now(timezone.utc)

    if until <= now:
        return None

    return until


async def set_cooldown(user_id):
    until = datetime.now(timezone.utc) + timedelta(
        minutes=COOLDOWN_MINUTES
    )

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT OR REPLACE INTO cooldowns
            (user_id, until_time)
            VALUES (?, ?)
        """, (user_id, until.isoformat()))

        await db.commit()


async def remove_cooldown(user_id):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "DELETE FROM cooldowns WHERE user_id = ?",
            (user_id,)
        )
        await db.commit()


# =========================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# =========================

def format_time(until):
    seconds = max(
        0,
        int((until - datetime.now(timezone.utc)).total_seconds())
    )
    minutes = (seconds + 59) // 60
    return f"{minutes} мин."


async def update_admin_messages(app_id, caption):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("""
            SELECT admin_id, message_id
            FROM admin_messages
            WHERE app_id = ?
        """, (app_id,)) as cursor:
            rows = await cursor.fetchall()

    for admin_id, message_id in rows:
        try:
            await bot.edit_message_caption(
                chat_id=admin_id,
                message_id=message_id,
                caption=caption,
                reply_markup=None
            )
        except TelegramBadRequest:
            pass
        except Exception as e:
            print("Ошибка обновления сообщения:", e)


async def get_application(app_id):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("""
            SELECT id, user_id, username, static, server,
                   media_type, media_id, status, reject_reason
            FROM applications
            WHERE id = ?
        """, (app_id,)) as cursor:
            return await cursor.fetchone()


def application_caption(app):
    (
        app_id, user_id, username, static, server,
        media_type, media_id, status, reason
    ) = app

    username_text = (
        "@" + html.escape(username)
        if username else "не указан"
    )

    caption = (
        f"📨 <b>Заявка №{app_id}</b>\n\n"
        f"🔢 Статик: <code>{html.escape(static)}</code>\n"
        f"🌐 Сервер: {html.escape(server)}\n"
        f"👤 Пользователь: {username_text}\n"
        f"📌 Статус: {html.escape(status)}"
    )

    if reason:
        caption += f"\n\n📝 Причина отказа: {html.escape(reason)}"

    return caption


# =========================
# СТАРТ И МЕНЮ
# =========================

@router.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()

    await message.answer(
        "Здравствуйте! 👋 Если вы пришли по поводу промокодов, вам сюда!",
        reply_markup=main_keyboard
    )


@router.message(Command("cancel"))
@router.message(F.text == "❌ Отмена")
async def cancel(message: Message, state: FSMContext):
    await state.clear()

    await message.answer(
        "❌ Действие отменено.",
        reply_markup=main_keyboard
    )


@router.message(F.text == "📝 Подать заявку")
async def begin_application(message: Message, state: FSMContext):
    cooldown = await get_cooldown(message.from_user.id)

    if cooldown:
        await message.answer(
            "⏳ Вы уже отправили заявку.\n"
            f"Попробуйте снова через {format_time(cooldown)}."
        )
        return

    await state.clear()
    await state.set_state(ApplicationForm.waiting_media)

    await message.answer(
        "📸 Отправьте фото или видео, подтверждающее ввод промокода."
    )


@router.message(F.text == "📄 Мои заявки")
async def my_applications(message: Message, state: FSMContext):
    await state.clear()

    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("""
            SELECT id, server, status, created_at
            FROM applications
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT 5
        """, (message.from_user.id,)) as cursor:
            rows = await cursor.fetchall()

    if not rows:
        await message.answer("У вас пока нет заявок.")
        return

    text = "📄 <b>Ваши последние заявки:</b>\n\n"

    for app_id, server, status, created in rows:
        text += (
            f"Заявка №{app_id}\n"
            f"Сервер: {html.escape(server)}\n"
            f"Статус: {html.escape(status)}\n\n"
        )

    await message.answer(text)


# =========================
# АНКЕТА: ФОТО ИЛИ ВИДЕО
# =========================

@router.message(ApplicationForm.waiting_media, F.photo)
async def receive_photo(message: Message, state: FSMContext):
    await state.update_data(
        media_type="photo",
        media_id=message.photo[-1].file_id
    )

    await state.set_state(ApplicationForm.waiting_static)

    await message.answer("🔢 Теперь отправьте свой статик (только цифры).")


@router.message(ApplicationForm.waiting_media, F.video)
async def receive_video(message: Message, state: FSMContext):
    await state.update_data(
        media_type="video",
        media_id=message.video.file_id
    )

    await state.set_state(ApplicationForm.waiting_static)

    await message.answer("🔢 Теперь отправьте свой статик (только цифры).")


@router.message(ApplicationForm.waiting_media)
async def wrong_media(message: Message):
    await message.answer("❗ Пожалуйста, отправьте именно фото или видео.")


# =========================
# АНКЕТА: СТАТИК
# =========================

@router.message(ApplicationForm.waiting_static, F.text)
async def receive_static(message: Message, state: FSMContext):
    static = message.text.strip()

    if not static.isdigit():
        await message.answer("❗ Статик должен содержать только цифры.")
        return

    await state.update_data(static=static)
    await state.set_state(ApplicationForm.waiting_server)

    await message.answer("🌐 Теперь напишите название вашего сервера.")


@router.message(ApplicationForm.waiting_static)
async def wrong_static(message: Message):
    await message.answer("❗ Отправьте статик текстом, только цифры.")


# =========================
# АНКЕТА: СЕРВЕР И ОТПРАВКА
# =========================

@router.message(ApplicationForm.waiting_server, F.text)
async def receive_server(message: Message, state: FSMContext):
    server = message.text.strip()

    if len(server) < 2:
        await message.answer("❗ Напишите корректное название сервера.")
        return

    user_id = message.from_user.id
    username = message.from_user.username

    cooldown = await get_cooldown(user_id)

    if cooldown:
        await state.clear()
        await message.answer(
            f"⏳ Подождите ещё {format_time(cooldown)}.",
            reply_markup=main_keyboard
        )
        return

    data = await state.get_data()

    media_type = data["media_type"]
    media_id = data["media_id"]
    static = data["static"]

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            INSERT INTO applications (
                user_id, username, static, server,
                media_type, media_id, status, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
        """, (
            user_id,
            username,
            static,
            server,
            media_type,
            media_id,
            datetime.now(timezone.utc).isoformat()
        ))

        app_id = cursor.lastrowid
        await db.commit()

    app = await get_application(app_id)
    caption = application_caption(app)

    sent_count = 0

    for admin_id in ADMIN_IDS:
        try:
            if media_type == "photo":
                sent = await bot.send_photo(
                    admin_id,
                    media_id,
                    caption=caption,
                    reply_markup=admin_keyboard(app_id)
                )
            else:
                sent = await bot.send_video(
                    admin_id,
                    media_id,
                    caption=caption,
                    reply_markup=admin_keyboard(app_id)
                )

            async with aiosqlite.connect(DB_PATH) as db:
                await db.execute("""
                    INSERT INTO admin_messages
                    (app_id, admin_id, message_id)
                    VALUES (?, ?, ?)
                """, (app_id, admin_id, sent.message_id))
                await db.commit()

            sent_count += 1

        except Exception as e:
            print(f"Не удалось отправить заявку админу {admin_id}: {e}")

    await state.clear()

    if sent_count == 0:
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                "UPDATE applications SET status = 'send_error' WHERE id = ?",
                (app_id,)
            )
            await db.commit()

        await message.answer(
            "⚠️ Не удалось отправить заявку администраторам. "
            "Попробуйте позже.",
            reply_markup=main_keyboard
        )
        return

    await set_cooldown(user_id)

    await message.answer(
        "✅ Ваша заявка отправлена администраторам!\n"
        "Ожидайте решения.",
        reply_markup=main_keyboard
    )


@router.message(ApplicationForm.waiting_server)
async def wrong_server(message: Message):
    await message.answer("❗ Напишите название сервера текстом.")


# =========================
# АДМИН: ВЫДАТЬ
# =========================

@router.callback_query(F.data.startswith("approve:"))
async def approve_application(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer("Нет доступа.", show_alert=True)
        return

    app_id = int(callback.data.split(":")[1])
    app = await get_application(app_id)

    if not app or app[7] != "pending":
        await callback.answer("Заявка уже обработана.")
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE applications SET status = 'approved' WHERE id = ?",
            (app_id,)
        )
        await db.commit()

    app = await get_application(app_id)
    await update_admin_messages(app_id, application_caption(app))

    try:
        await bot.send_message(
            app[1],
            f"🎉 Ваша заявка №{app_id} одобрена! Промокод выдан."
        )
    except Exception as e:
        print("Не удалось уведомить пользователя:", e)

    await callback.answer("Заявка одобрена.")


# =========================
# АДМИН: ОТКАЗ
# =========================

@router.callback_query(F.data.startswith("reject:"))
async def reject_application(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer("Нет доступа.", show_alert=True)
        return

    app_id = int(callback.data.split(":")[1])
    app = await get_application(app_id)

    if not app or app[7] != "pending":
        await callback.answer("Заявка уже обрабатывается.")
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE applications SET status = 'awaiting_reason' WHERE id = ?",
            (app_id,)
        )
        await db.commit()

    await state.set_state(RejectForm.waiting_reason)
    await state.update_data(reject_app_id=app_id)

    await callback.message.answer(
        f"Напишите причину отказа для заявки №{app_id}."
    )

    await callback.answer()


@router.message(RejectForm.waiting_reason, F.text)
async def receive_reject_reason(message: Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return

    reason = message.text.strip()

    if len(reason) < 2:
        await message.answer("Напишите причину подробнее.")
        return

    data = await state.get_data()
    app_id = data["reject_app_id"]

    app = await get_application(app_id)

    if not app or app[7] != "awaiting_reason":
        await state.clear()
        await message.answer("Эта заявка уже обработана.")
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            UPDATE applications
            SET status = 'rejected', reject_reason = ?
            WHERE id = ?
        """, (reason, app_id))
        await db.commit()

    # После отказа пользователь может подать заявку снова
    await remove_cooldown(app[1])

    app = await get_application(app_id)
    await update_admin_messages(app_id, application_caption(app))

    try:
        await bot.send_message(
            app[1],
            f"❌ Ваша заявка №{app_id} отклонена.\n\n"
            f"Причина: {html.escape(reason)}\n\n"
            "Вы можете сразу подать новую заявку."
        )
    except Exception as e:
        print("Не удалось уведомить пользователя:", e)

    await state.clear()

    await message.answer(
        f"✅ Заявка №{app_id} отклонена. Пользователь уведомлён."
    )


@router.message(RejectForm.waiting_reason)
async def wrong_reject_reason(message: Message):
    await message.answer("Пожалуйста, отправьте причину отказа текстом.")


# =========================
# НЕИЗВЕСТНЫЕ СООБЩЕНИЯ
# =========================

@router.message()
async def unknown_message(message: Message):
    await message.answer(
        "🎟 Используйте кнопки меню или отправьте /start.",
        reply_markup=main_keyboard
    )


# =========================
# ЗАПУСК
# =========================

async def main():
    await init_db()

    print("PROMO BOT 3.0 SQLite запущен")

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

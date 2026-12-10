
import asyncio
import os
import uuid
from html import escape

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

TOKEN = os.getenv("BOT_TOKEN")
ADMIN_IDS = {1538418594}

if not TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN!")

bot = Bot(token=TOKEN)
dp = Dispatcher(storage=MemoryStorage())

applications = {}


class Form(StatesGroup):
    photo = State()
    static = State()
    server = State()


class RejectForm(StatesGroup):
    reason = State()


# Главное меню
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


# Приветствие
@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()

    await message.answer(
        "🎟 <b>PROMO BOT</b>\n\n"
        "Здравствуйте! 👋\n\n"
        "Если вы пришли по поводу промокодов, "
        "вам сюда!\n\n"
        "Здесь вы можете подать заявку и узнать её статус.\n\n"
        "👇 Выберите действие:",
        reply_markup=main_menu(),
        parse_mode="HTML"
    )


# Начало анкеты
@dp.callback_query(F.data == "new_application")
async def new_application(callback: CallbackQuery, state: FSMContext):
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


# Отмена
@dp.callback_query(F.data == "cancel_form")
async def cancel_form(callback: CallbackQuery, state: FSMContext):
    await state.clear()

    await callback.message.answer(
        "❌ Заполнение анкеты отменено.",
        reply_markup=main_menu()
    )
    await callback.answer()


# Фото или видео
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
    await message.answer(
        "❗ Отправьте именно фотографию или видео."
    )


# Статик
@dp.message(Form.static)
async def get_static(message: Message, state: FSMContext):
    static = (message.text or "").strip()

    if not static.isdigit():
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


# Сервер
@dp.message(Form.server)
async def get_server(message: Message, state: FSMContext):
    server = (message.text or "").strip()

    if not server:
        await message.answer("❗ Напишите название сервера.")
        return

    data = await state.get_data()

    app_id = uuid.uuid4().hex[:8]

    username = (
        f"@{message.from_user.username}"
        if message.from_user.username
        else "не указан"
    )

    applications[app_id] = {
        "user_id": message.from_user.id,
        "username": username,
        "media_type": data["media_type"],
        "media_id": data["media_id"],
        "static": data["static"],
        "server": server,
        "status": "pending",
        "admin_messages": []
    }

    caption = (
        "📩 <b>НОВАЯ ЗАЯВКА</b>\n\n"
        f"🆔 Номер: <code>{app_id}</code>\n"
        f"👤 Пользователь: {escape(username)}\n"
        f"🔢 Статик: <code>{escape(data['static'])}</code>\n"
        f"🎮 Сервер: {escape(server)}\n\n"
        "⏳ Ожидает проверки."
    )

    try:
        for admin_id in ADMIN_IDS:
            if data["media_type"] == "photo":
                sent = await bot.send_photo(
                    admin_id,
                    data["media_id"],
                    caption=caption,
                    reply_markup=admin_keyboard(app_id),
                    parse_mode="HTML"
                )
            else:
                sent = await bot.send_video(
                    admin_id,
                    data["media_id"],
                    caption=caption,
                    reply_markup=admin_keyboard(app_id),
                    parse_mode="HTML"
                )

            applications[app_id]["admin_messages"].append(
                (admin_id, sent.message_id)
            )

    except Exception:
        applications.pop(app_id, None)
        await message.answer(
            "❌ Не удалось отправить заявку. Попробуйте позже."
        )
        await state.clear()
        return

    await message.answer(
        "🎉 <b>ЗАЯВКА ОТПРАВЛЕНА!</b>\n\n"
        "Ваша анкета передана администратору.\n"
        "Ожидайте решения. 📩",
        reply_markup=main_menu(),
        parse_mode="HTML"
    )

    await state.clear()


# Мои заявки
@dp.callback_query(F.data == "my_applications")
async def my_applications(callback: CallbackQuery):
    user_apps = [
        (app_id, app)
        for app_id, app in applications.items()
        if app["user_id"] == callback.from_user.id
    ]

    if not user_apps:
        await callback.message.answer(
            "📋 У вас пока нет заявок.",
            reply_markup=main_menu()
        )
        await callback.answer()
        return

    text = "📋 <b>ВАШИ ЗАЯВКИ</b>\n\n"

    status_names = {
        "pending": "⏳ На рассмотрении",
        "approved": "✅ Одобрена",
        "rejected": "❌ Отклонена",
        "awaiting_reason": "⏳ Обрабатывается"
    }

    for app_id, app in user_apps:
        text += (
            f"🆔 <code>{app_id}</code>\n"
            f"🎮 Сервер: {escape(app['server'])}\n"
            f"Статус: {status_names.get(app['status'], app['status'])}\n"
        )

        if app.get("reason"):
            text += f"Причина: {escape(app['reason'])}\n"

        text += "\n"

    await callback.message.answer(
        text,
        reply_markup=main_menu(),
        parse_mode="HTML"
    )
    await callback.answer()


# Обновление сообщения администратора
async def update_admin_messages(app_id, status_text):
    app = applications.get(app_id)

    if not app:
        return

    caption = (
        "📩 <b>ЗАЯВКА</b>\n\n"
        f"🆔 Номер: <code>{app_id}</code>\n"
        f"👤 Пользователь: {escape(app['username'])}\n"
        f"🔢 Статик: <code>{escape(app['static'])}</code>\n"
        f"🎮 Сервер: {escape(app['server'])}\n\n"
        f"{status_text}"
    )

    for admin_id, message_id in app["admin_messages"]:
        try:
            await bot.edit_message_caption(
                chat_id=admin_id,
                message_id=message_id,
                caption=caption,
                parse_mode="HTML",
                reply_markup=None
            )
        except TelegramBadRequest:
            pass


# Одобрение
@dp.callback_query(F.data.startswith("approve:"))
async def approve(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer("Нет доступа.", show_alert=True)
        return

    app_id = callback.data.split(":", 1)[1]
    app = applications.get(app_id)

    if not app or app["status"] != "pending":
        await callback.answer("Заявка уже обработана.")
        return

    app["status"] = "approved"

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
    except Exception:
        pass

    await callback.answer("Одобрено!")


# Отказ
@dp.callback_query(F.data.startswith("reject:"))
async def reject(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer("Нет доступа.", show_alert=True)
        return

    app_id = callback.data.split(":", 1)[1]
    app = applications.get(app_id)

    if not app or app["status"] != "pending":
        await callback.answer("Заявка уже обработана.")
        return

    app["status"] = "awaiting_reason"

    await state.update_data(reject_app_id=app_id)
    await state.set_state(RejectForm.reason)

    await callback.message.answer(
        "✏️ <b>ПРИЧИНА ОТКАЗА</b>\n\n"
        "Напишите причину отказа для пользователя.",
        parse_mode="HTML"
    )

    await callback.answer()


@dp.message(RejectForm.reason)
async def reject_reason(message: Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return

    reason = (message.text or "").strip()

    if not reason:
        await message.answer("Напишите причину текстом.")
        return

    data = await state.get_data()
    app_id = data.get("reject_app_id")
    app = applications.get(app_id)

    if not app or app["status"] != "awaiting_reason":
        await message.answer("Заявка уже обработана или не найдена.")
        await state.clear()
        return

    app["status"] = "rejected"
    app["reason"] = reason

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
            "Вы можете подать новую заявку.",
            parse_mode="HTML"
        )
    except Exception:
        await message.answer(
            "Не удалось отправить уведомление пользователю."
        )

    await message.answer("❌ Заявка отклонена.")
    await state.clear()


# Отмена командой
@dp.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Анкета отменена.",
        reply_markup=main_menu()
    )


# Остальные сообщения
@dp.message()
async def other_messages(message: Message):
    await message.answer(
        "🎟 Используйте кнопки меню или отправьте /start."
    )


async def main():
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

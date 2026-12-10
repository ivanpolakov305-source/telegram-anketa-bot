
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

# ID администратора
ADMIN_IDS = {1538418594}

bot = Bot(token=TOKEN)
dp = Dispatcher(storage=MemoryStorage())

# Заявки хранятся в памяти
applications = {}


class Form(StatesGroup):
    photo = State()
    static = State()
    server = State()


class RejectForm(StatesGroup):
    reason = State()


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


@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()

    await message.answer(
        "Здравствуйте! 👋\n\n"
        "Если вы пришли по поводу промокодов, "
        "вам сюда!\n\n"
        "Чтобы заполнить анкету, отправьте фотографию ниже."
    )

    await state.set_state(Form.photo)
    await message.answer("📸 Отправьте свою фотографию:")


@dp.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Анкета отменена. Чтобы начать заново, отправьте /start."
    )


@dp.message(Form.photo, F.photo)
async def get_photo(message: Message, state: FSMContext):
    await state.update_data(photo=message.photo[-1].file_id)
    await state.set_state(Form.static)
    await message.answer("🔢 Введите свой статик (только цифры):")


@dp.message(Form.photo)
async def wrong_photo(message: Message):
    await message.answer("Пожалуйста, отправьте именно фотографию.")


@dp.message(Form.static)
async def get_static(message: Message, state: FSMContext):
    static = (message.text or "").strip()

    if not static.isdigit():
        await message.answer("❗ Статик должен содержать только цифры.")
        return

    await state.update_data(static=static)
    await state.set_state(Form.server)
    await message.answer("🎮 Напишите название сервера:")


@dp.message(Form.server)
async def get_server(message: Message, state: FSMContext):
    server = (message.text or "").strip()

    if not server:
        await message.answer("Введите название сервера текстом.")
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
        "photo": data["photo"],
        "static": data["static"],
        "server": server,
        "status": "pending",
    }

    caption = (
        "📩 <b>Новая заявка!</b>\n\n"
        f"👤 Пользователь: {escape(username)}\n"
        f"🔢 Статик: <code>{escape(data['static'])}</code>\n"
        f"🎮 Сервер: {escape(server)}"
    )

    try:
        for admin_id in ADMIN_IDS:
            await bot.send_photo(
                chat_id=admin_id,
                photo=data["photo"],
                caption=caption,
                reply_markup=admin_keyboard(app_id),
                parse_mode="HTML",
            )
    except Exception:
        applications.pop(app_id, None)
        await message.answer(
            "Не удалось отправить заявку администратору. "
            "Попробуйте позже."
        )
        await state.clear()
        return

    await message.answer(
        "✅ Ваша анкета отправлена администратору!\n"
        "Ожидайте решения."
    )
    await state.clear()


async def update_admin_messages(app_id, text):
    # Обновляем сообщения с заявкой в личных чатах администраторов
    # ID исходных сообщений сохраняются ниже при отправке заявки.
    for admin_id, message_id in applications[app_id].get(
        "admin_messages", []
    ):
        try:
            await bot.edit_message_caption(
                chat_id=admin_id,
                message_id=message_id,
                caption=text,
                parse_mode="HTML",
                reply_markup=None,
            )
        except TelegramBadRequest:
            pass


@dp.callback_query(F.data.startswith("approve:"))
async def approve(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer("У вас нет прав администратора.", show_alert=True)
        return

    app_id = callback.data.split(":", 1)[1]
    app = applications.get(app_id)

    if not app or app["status"] != "pending":
        await callback.answer("Заявка уже обработана или не найдена.")
        return

    app["status"] = "approved"

    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.edit_caption(
        caption=callback.message.caption + "\n\n✅ <b>Заявка одобрена</b>",
        parse_mode="HTML",
    )

    try:
        await bot.send_message(
            app["user_id"],
            "✅ Ваша анкета одобрена!"
        )
    except Exception:
        pass

    await callback.answer("Заявка одобрена.")


@dp.callback_query(F.data.startswith("reject:"))
async def reject(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer("У вас нет прав администратора.", show_alert=True)
        return

    app_id = callback.data.split(":", 1)[1]
    app = applications.get(app_id)

    if not app or app["status"] != "pending":
        await callback.answer("Заявка уже обработана или не найдена.")
        return

    app["status"] = "awaiting_reason"
    await state.update_data(reject_app_id=app_id)
    await state.set_state(RejectForm.reason)

    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.message.answer(
        "✏️ Напишите причину отказа для этой заявки:"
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
        await message.answer("Эта заявка уже обработана или не найдена.")
        await state.clear()
        return

    app["status"] = "rejected"
    app["reason"] = reason

    await message.answer("❌ Заявка отклонена.")

    try:
        await bot.send_message(
            app["user_id"],
            f"❌ Ваша анкета отклонена.\nПричина: {reason}"
        )
    except Exception:
        await message.answer(
            "Не удалось отправить уведомление пользователю. "
            "Возможно, он ещё не запускал бота."
        )

    await state.clear()


# Обработчик всех остальных сообщений — должен быть последним
@dp.message()
async def other_messages(message: Message):
    await message.answer(
        "❌ Здесь можно только заполнить анкету.\n"
        "Нажмите /start, чтобы начать."
    )


async def main():
    if not TOKEN:
        raise RuntimeError("Не задан BOT_TOKEN в переменных Railway.")

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

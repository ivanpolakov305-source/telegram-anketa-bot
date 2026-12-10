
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
    InlineKeyboardButton
)
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties


TOKEN = os.getenv("BOT_TOKEN")
ADMIN_IDS = {1538418594}

if not TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN")

bot = Bot(
    TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)

dp = Dispatcher(storage=MemoryStorage())

applications = {}


class Form(StatesGroup):
    photo = State()
    static = State()
    server = State()


class RejectForm(StatesGroup):
    reason = State()


def review_keyboard(app_id):
    return InlineKeyboardMarkup(
        inline_keyboard=[[
            InlineKeyboardButton(
                text="✅ Выдать",
                callback_data=f"approve:{app_id}"
            ),
            InlineKeyboardButton(
                text="❌ Отказать",
                callback_data=f"reject:{app_id}"
            )
        ]]
    )


@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()

    await message.answer(
        "Привет! Заполни анкету.\n\n"
        "📸 Отправь свою фотографию:"
    )

    await state.set_state(Form.photo)


@dp.message(Form.photo, F.photo)
async def get_photo(message: Message, state: FSMContext):
    await state.update_data(
        photo=message.photo[-1].file_id
    )

    await message.answer(
        "✅ Фото получено!\n\n"
        "🔢 Введи свой статик (только цифры):"
    )

    await state.set_state(Form.static)


@dp.message(Form.photo)
async def wrong_photo(message: Message):
    await message.answer(
        "❌ Нужно отправить фотографию.\n"
        "Попробуй ещё раз:"
    )


@dp.message(Form.static)
async def get_static(message: Message, state: FSMContext):
    static = message.text or ""

    if not static.isdigit():
        await message.answer(
            "❌ Статик должен содержать только цифры.\n"
            "Попробуй ещё раз:"
        )
        return

    await state.update_data(static=static)

    await message.answer(
        "🖥 Теперь укажи название сервера:"
    )

    await state.set_state(Form.server)


@dp.message(Form.server)
async def get_server(message: Message, state: FSMContext):
    if not message.text or not message.text.strip():
        await message.answer(
            "❌ Укажи название сервера текстом:"
        )
        return

    data = await state.get_data()

    app_id = uuid.uuid4().hex[:8]

    username = message.from_user.username
    username_text = (
        f"@{escape(username)}" if username else "Не указан"
    )

    caption = (
        "📋 <b>НОВАЯ АНКЕТА</b>\n\n"
        f"🔢 Статик: {escape(data['static'])}\n"
        f"🖥 Сервер: {escape(message.text.strip())}\n"
        f"👤 Username: {username_text}\n\n"
        "⏳ Статус: Ожидает проверки"
    )

    applications[app_id] = {
        "user_id": message.from_user.id,
        "caption": caption,
        "status": "pending",
        "admin_messages": []
    }

    try:
        for admin_id in ADMIN_IDS:
            sent = await bot.send_photo(
                chat_id=admin_id,
                photo=data["photo"],
                caption=caption,
                reply_markup=review_keyboard(app_id)
            )

            applications[app_id]["admin_messages"].append(
                (admin_id, sent.message_id)
            )

        await message.answer(
            "✅ Анкета успешно отправлена!\n"
            "Ожидай решения администратора."
        )

    except Exception:
        applications.pop(app_id, None)

        await message.answer(
            "❌ Не удалось отправить анкету. "
            "Попробуй позже."
        )

    await state.clear()


async def update_admin_messages(app, caption):
    for chat_id, message_id in app["admin_messages"]:
        try:
            await bot.edit_message_caption(
                chat_id=chat_id,
                message_id=message_id,
                caption=caption,
                reply_markup=None
            )
        except Exception:
            pass


@dp.callback_query(F.data.startswith("approve:"))
async def approve(callback: CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer(
            "У тебя нет прав.",
            show_alert=True
        )
        return

    app_id = callback.data.split(":", 1)[1]
    app = applications.get(app_id)

    if not app or app["status"] != "pending":
        await callback.answer("Анкета уже обработана.")
        return

    app["status"] = "processing"

    caption = (
        app["caption"]
        + "\n\n✅ <b>Статус: Выдано</b>"
    )

    await update_admin_messages(app, caption)
    app["status"] = "issued"

    try:
        await bot.send_message(
            app["user_id"],
            "✅ <b>Ваша анкета одобрена!</b>\n\n"
            "Поздравляем! Ваша заявка получила одобрение."
        )

        await callback.answer("Анкета одобрена!")

    except Exception:
        await callback.answer(
            "Статус изменён, но сообщение пользователю "
            "не отправлено.",
            show_alert=True
        )


@dp.callback_query(F.data.startswith("reject:"))
async def reject(
    callback: CallbackQuery,
    state: FSMContext
):
    if callback.from_user.id not in ADMIN_IDS:
        await callback.answer(
            "У тебя нет прав.",
            show_alert=True
        )
        return

    app_id = callback.data.split(":", 1)[1]
    app = applications.get(app_id)

    if not app or app["status"] != "pending":
        await callback.answer("Анкета уже обрабатывается.")
        return

    app["status"] = "awaiting_reason"

    await state.update_data(app_id=app_id)
    await state.set_state(RejectForm.reason)

    await callback.message.answer(
        "❌ Напиши причину отказа одним сообщением:"
    )

    await callback.answer()


@dp.message(RejectForm.reason)
async def get_rejection_reason(
    message: Message,
    state: FSMContext
):
    if not message.text or not message.text.strip():
        await message.answer(
            "Напиши причину отказа текстом:"
        )
        return

    data = await state.get_data()
    app_id = data.get("app_id")
    app = applications.get(app_id)

    if not app or app["status"] != "awaiting_reason":
        await message.answer("Анкета уже обработана.")
        await state.clear()
        return

    reason = message.text.strip()

    app["status"] = "processing"

    caption = (
        app["caption"]
        + "\n\n❌ <b>Статус: Отказ</b>\n"
        + f"📝 <b>Причина:</b> {escape(reason)}"
    )

    await update_admin_messages(app, caption)
    app["status"] = "rejected"

    try:
        await bot.send_message(
            app["user_id"],
            "❌ <b>Ваша анкета отклонена.</b>\n\n"
            f"📝 <b>Причина:</b> {escape(reason)}"
        )

        await message.answer(
            "✅ Отказ отправлен пользователю."
        )

    except Exception:
        await message.answer(
            "Статус сохранён, но сообщение пользователю "
            "не отправлено."
        )

    await state.clear()


@dp.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext):
    await state.clear()

    await message.answer(
        "Анкета отменена. Нажми /start, чтобы начать заново."
    )


# Все остальные сообщения
@dp.message()
async def block_other_messages(message: Message):
    await message.answer(
        "❌ Здесь можно только заполнить анкету.\n\n"
        "Нажми /start, чтобы начать."
    )


async def main():
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

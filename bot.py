
import asyncio
import os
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
ADMIN_ID = 1538418594

if not TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN")

bot = Bot(
    TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)

dp = Dispatcher(storage=MemoryStorage())


class Form(StatesGroup):
    photo = State()
    static = State()
    server = State()


def review_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Выдано",
                    callback_data="status:issued"
                ),
                InlineKeyboardButton(
                    text="❌ Отказ",
                    callback_data="status:rejected"
                )
            ]
        ]
    )


@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Привет! Заполни анкету.\n\n📸 Отправь свою фотографию:"
    )
    await state.set_state(Form.photo)


@dp.message(Form.photo, F.photo)
async def get_photo(message: Message, state: FSMContext):
    await state.update_data(photo=message.photo[-1].file_id)
    await message.answer("✅ Фото получено!\n\n🔢 Введи свой статик:")
    await state.set_state(Form.static)


@dp.message(Form.photo)
async def wrong_photo(message: Message):
    await message.answer("Пожалуйста, отправь фотографию.")


@dp.message(Form.static)
async def get_static(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Введи статик текстом.")
        return

    await state.update_data(static=message.text)
    await message.answer("🖥 Теперь укажи свой сервер:")
    await state.set_state(Form.server)


@dp.message(Form.server)
async def get_server(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Укажи название сервера текстом.")
        return

    data = await state.get_data()

    username = message.from_user.username
    user_line = (
        f"@{escape(username)}" if username else "Не указан"
    )

    caption = (
        "📋 <b>НОВАЯ АНКЕТА</b>\n\n"
        f"🔢 Статик: {escape(data['static'])}\n"
        f"🖥 Сервер: {escape(message.text)}\n"
        f"👤 Username: {user_line}\n\n"
        "⏳ Статус: Ожидает проверки"
    )

    try:
        await bot.send_photo(
            chat_id=ADMIN_ID,
            photo=data["photo"],
            caption=caption,
            reply_markup=review_keyboard()
        )
        await message.answer("✅ Анкета успешно отправлена!")
    except Exception:
        await message.answer("❌ Не удалось отправить анкету. Попробуй позже.")

    await state.clear()


@dp.callback_query(F.data.startswith("status:"))
async def change_status(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer(
            "У тебя нет прав для проверки анкет.",
            show_alert=True
        )
        return

    if not callback.message or not callback.message.caption:
        await callback.answer("Не удалось найти анкету.")
        return

    if "⏳ Статус: Ожидает проверки" not in callback.message.caption:
        await callback.answer("Эта анкета уже проверена.")
        return

    action = callback.data.split(":", 1)[1]

    if action == "issued":
        new_status = "✅ Статус: Выдано"
    elif action == "rejected":
        new_status = "❌ Статус: Отказ"
    else:
        await callback.answer("Неизвестное действие.")
        return

    new_caption = callback.message.caption.replace(
        "⏳ Статус: Ожидает проверки",
        new_status
    )

    await callback.message.edit_caption(
        caption=new_caption,
        reply_markup=None
    )

    await callback.answer("Статус анкеты изменён!")


@dp.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Анкета отменена. Нажми /start, чтобы начать заново."
    )


async def main():
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())


import asyncio
import os
from html import escape

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import Message
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties

TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = 1538418594

if not TOKEN:
    raise RuntimeError("BOT_TOKEN не задан!")

bot = Bot(
    TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)

dp = Dispatcher(storage=MemoryStorage())


class Form(StatesGroup):
    photo = State()
    static = State()
    server = State()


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
        "🔢 Введи свой статик:"
    )
    await state.set_state(Form.static)


@dp.message(Form.photo)
async def wrong_photo(message: Message):
    await message.answer("Пожалуйста, отправь фотографию.")


@dp.message(Form.static)
async def get_static(message: Message, state: FSMContext):
    await state.update_data(
        static=message.text or ""
    )
    await message.answer(
        "🖥 Теперь укажи свой сервер:"
    )
    await state.set_state(Form.server)


@dp.message(Form.server)
async def get_server(message: Message, state: FSMContext):
    data = await state.get_data()

    username = message.from_user.username

    if username:
        user_line = f"👤 Username: @{escape(username)}"
    else:
        user_line = "👤 Username: отсутствует"

    caption = (
        "📋 <b>НОВАЯ АНКЕТА</b>\n\n"
        f"🔢 Статик: {escape(data['static'])}\n"
        f"🖥 Сервер: {escape(message.text or '')}\n"
        f"{user_line}"
    )

    await bot.send_photo(
        chat_id=ADMIN_ID,
        photo=data["photo"],
        caption=caption
    )

    await message.answer(
        "✅ Твоя анкета успешно отправлена!"
    )

    await state.clear()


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

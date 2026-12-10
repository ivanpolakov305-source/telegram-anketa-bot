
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


@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Привет! Заполни анкету.\n\n📸 Отправь фото:")
    await state.set_state(Form.photo)


@dp.message(Form.photo, F.photo)
async def photo(message: Message, state: FSMContext):
    await state.update_data(photo=message.photo[-1].file_id)
    await message.answer("✅ Фото принято!\n\n🔢 Введи статик:")
    await state.set_state(Form.static)


@dp.message(Form.photo)
async def wrong_photo(message: Message):
    await message.answer("Отправь фотографию, пожалуйста.")


@dp.message(Form.static)
async def get_static(message: Message, state: FSMContext):
    await state.update_data(static=message.text or "")
    await message.answer("🖥 Укажи название сервера:")
    await state.set_state(Form.server)


@dp.message(Form.server)
async def get_server(message: Message, state: FSMContext):
    data = await state.get_data()

    caption = (
        "📋 <b>НОВАЯ АНКЕТА</b>\n\n"
        f"🔢 Статик: {escape(data['static'])}\n"
        f"🖥 Сервер: {escape(message.text or '')}\n"
        f"👤 Пользователь: {message.from_user.id}"
    )

    await bot.send_photo(
        ADMIN_ID,
        data["photo"],
        caption=caption
    )

    await message.answer("✅ Анкета отправлена администратору!")
    await state.clear()


@dp.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Анкета отменена. Для начала нажми /start.")


async def main():
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

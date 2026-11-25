import asyncio
import html
import logging
import os
import re
import threading
import time

from flask import Flask
from aiogram import Bot, Dispatcher, types, F, BaseMiddleware
from aiogram.filters import Command, CommandObject
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery

# --- СЕРВЕР ДЛЯ ПОДДЕРЖКИ РАБОТЫ ---
app = Flask(__name__)

@app.route('/')
def home():
    return "OK"

def run_flask():
    app.run(host='0.0.0.0', port=10000)

# --- НАСТРОЙКИ ---
TOKEN = os.getenv("BOT_TOKEN", "")  # задай в переменных окружения (Render -> Environment)
CHANNEL_ID = -1003742221408
ADMIN_GROUP_ID = -5551460697
MANAGED_GROUPS = [-1003670917930, -5551460697]

# Главный администратор с полным доступом
SUPER_ADMIN = "jisW69"

bot = Bot(token=TOKEN)
dp = Dispatcher()
logging.basicConfig(level=logging.INFO)

waiting_for_channel_post = set()
# user_id -> причина бана (хранится в памяти, после перезапуска сбрасывается)
banned_users: dict[int, str] = {}


def get_admin_delete_kb(channel_msg_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📌 Закрепить", callback_data=f"pin_msg:{channel_msg_id}"),
                InlineKeyboardButton(text="🗑 Удалить", callback_data=f"del_msg:{channel_msg_id}"),
            ]
        ]
    )

# --- ХЕЛПЕРЫ ---
def is_super(user: types.User | None) -> bool:
    return bool(user) and (user.username or "").lower() == SUPER_ADMIN.lower()

def is_admin_context(m: types.Message) -> bool:
    """Админские команды работают в ЛС с ботом и в админ-группе."""
    return is_super(m.from_user) and (m.chat.type == "private" or m.chat.id == ADMIN_GROUP_ID)

def extract_user_id(m: types.Message, args: str | None) -> tuple[int | None, str]:
    """Достаёт ID пользователя: из ответа на сообщение предложки или первым аргументом."""
    args = (args or "").strip()
    if m.reply_to_message:
        source = m.reply_to_message.text or m.reply_to_message.caption or ""
        found = re.search(r"ID: (\d+)", source)
        if found:
            return int(found.group(1)), args
    parts = args.split(maxsplit=1)
    if parts and parts[0].isdigit():
        return int(parts[0]), (parts[1] if len(parts) > 1 else "")
    return None, args

def parse_msg_id(arg: str | None) -> int | None:
    """Принимает номер сообщения или ссылку вида https://t.me/channel/45."""
    arg = (arg or "").strip()
    found = re.search(r"/(\d+)$", arg)
    if found:
        return int(found.group(1))
    if arg.isdigit():
        return int(arg)
    return None

async def remove_from_channel(user_id: int) -> None:
    # ban + сразу unban = удаление без постоянного бана (можно вернуться по ссылке)
    await bot.ban_chat_member(chat_id=CHANNEL_ID, user_id=user_id)
    await bot.unban_chat_member(chat_id=CHANNEL_ID, user_id=user_id, only_if_banned=True)

# --- КУЛДАУН (1 МИН) ДЛЯ ПРЕДЛОЖКИ ---
class SlowModeMiddleware(BaseMiddleware):
    def __init__(self):
        self.last_msg_times = {}

    async def __call__(self, handler, event: types.Message, data):
        if not event.from_user or event.chat.type != "private":
            return await handler(event, data)

        if is_super(event.from_user):
            return await handler(event, data)

        uid = event.from_user.id
        now = time.time()
        if uid in self.last_msg_times and now - self.last_msg_times[uid] < 60:
            remaining = int(60 - (now - self.last_msg_times[uid]))
            return await event.answer(f"⏳ Подожди {remaining} сек.")
        self.last_msg_times[uid] = now
        return await handler(event, data)

# --- ПРОВЕРКА БАНА (ДО КУЛДАУНА) ---
class BanMiddleware(BaseMiddleware):
    async def __call__(self, handler, event: types.Message, data):
        user = event.from_user
        if (event.chat.type == "private" and user
                and user.id in banned_users and not is_super(user)):
            return await event.answer(
                f"🚫 Вы заблокированы и не можете писать боту.\nПричина: {banned_users[user.id]}"
            )
        return await handler(event, data)

dp.message.middleware(BanMiddleware())
dp.message.middleware(SlowModeMiddleware())

# =====================================================================
# 1. КОМАНДЫ (ОБРАБАТЫВАЮТСЯ СТРОГО ПЕРВЫМИ)
# =====================================================================

@dp.message(F.chat.type == "private", Command("start"))
async def start_cmd(m: types.Message):
    await m.answer("Присылай пост!")

@dp.message(F.chat.type == "private", Command("cancel"))
async def cancel_cmd(m: types.Message):
    if m.from_user.id in waiting_for_channel_post:
        waiting_for_channel_post.discard(m.from_user.id)
        await m.answer("❌ Публикация отменена.")
    else:
        await m.answer("Нет активного режима публикации.")

@dp.message(F.chat.type == "private", Command("post"))
async def post_cmd(m: types.Message, command: CommandObject):
    sender = (m.from_user.username or "").lower()
    if sender != SUPER_ADMIN.lower():
        return await m.answer(f"⛔ Доступ запрещен. Бот видит вас как @{m.from_user.username or 'без юзернейма'}.")

    if command.args:
        try:
            sent = await bot.send_message(chat_id=CHANNEL_ID, text=command.args)
            return await m.answer(
                "✅ Пост опубликован в канале от лица канала!",
                reply_markup=get_admin_delete_kb(sent.message_id)
            )
        except Exception as e:
            return await m.answer(f"❌ Ошибка публикации: {e}")

    waiting_for_channel_post.add(m.from_user.id)
    await m.answer(
        "📢 <b>Режим анонимной публикации:</b>\n\n"
        "Отправьте текст, фото или видео — бот опубликует его в канале.\n"
        "Для отмены отправьте /cancel.",
        parse_mode="HTML"
    )

# --- УДАЛЕНИЕ ПО КНОПКЕ В ЛС ---
@dp.callback_query(F.data.startswith("del_msg:"))
async def delete_channel_post_callback(call: CallbackQuery):
    sender = (call.from_user.username or "").lower()
    if sender != SUPER_ADMIN.lower():
        return await call.answer("⛔ Доступ разрешен только @jisW69.", show_alert=True)

    msg_id = int(call.data.split(":")[1])
    try:
        await bot.delete_message(chat_id=CHANNEL_ID, message_id=msg_id)
        await call.message.edit_text("🗑 Пост полностью удален из канала.")
        await call.answer()
    except Exception as e:
        await call.answer(f"❌ Ошибка удаления: {e}", show_alert=True)

# --- ЗАКРЕПЛЕНИЕ ПО КНОПКЕ ---
@dp.callback_query(F.data.startswith("pin_msg:"))
async def pin_channel_post_callback(call: CallbackQuery):
    if not is_super(call.from_user):
        return await call.answer("⛔ Доступ разрешен только @jisW69.", show_alert=True)

    msg_id = int(call.data.split(":")[1])
    try:
        await bot.pin_chat_message(chat_id=CHANNEL_ID, message_id=msg_id)
        await call.answer("📌 Пост закреплён в канале")
    except Exception as e:
        await call.answer(f"❌ Ошибка закрепления: {e}", show_alert=True)

# --- УДАЛЕНИЕ В ЛС ПО ССЫЛКЕ ИЛИ НОМЕРУ (/del) ---
@dp.message(F.chat.type == "private", Command("del"))
async def delete_cmd(m: types.Message, command: CommandObject):
    sender = (m.from_user.username or "").lower()
    if sender != SUPER_ADMIN.lower():
        return await m.answer(f"⛔ Доступ запрещен. Ваш юзернейм: @{m.from_user.username or 'скрыт'}, требуется: @{SUPER_ADMIN}")

    if not command.args:
        return await m.answer(
            "Укажите номер сообщения или ссылку на него.\n"
            "Пример: `/del 45` или `/del https://t.me/podslushanoMskool/45`",
            parse_mode="Markdown"
        )

    arg = command.args.strip()
    target_chat = CHANNEL_ID
    msg_id = None

    match_private = re.search(r"t\.me/c/(\d+)/(\d+)$", arg)
    match_public = re.search(r"/(\d+)$", arg)

    if match_private:
        target_chat = int(f"-100{match_private.group(1)}")
        msg_id = int(match_private.group(2))
    elif match_public:
        msg_id = int(match_public.group(1))
    elif arg.isdigit():
        msg_id = int(arg)
    else:
        return await m.answer("❌ Не удалось распознать ID сообщения.")

    try:
        await bot.delete_message(chat_id=target_chat, message_id=msg_id)
        await m.answer(f"🗑 Сообщение #{msg_id} успешно удалено!")
    except Exception as e:
        await m.answer(f"❌ Ошибка при удалении: {e}")

# --- УДАЛЕНИЕ В ГРУППАХ ЧЕРЕЗ REPLY ---
@dp.message(F.chat.id.in_(MANAGED_GROUPS), Command("del"))
async def delete_in_group_by_reply(m: types.Message):
    sender = (m.from_user.username or "").lower()
    if sender != SUPER_ADMIN.lower():
        return

    if not m.reply_to_message:
        return await m.reply("Ответьте командой /del на сообщение, которое нужно удалить.")

    try:
        await bot.delete_message(chat_id=m.chat.id, message_id=m.reply_to_message.message_id)
        await m.delete()
    except Exception as e:
        await m.reply(f"❌ Ошибка удаления: {e}")

# --- БАН В БОТЕ: /ban ID причина (или reply на сообщение предложки) ---
@dp.message(Command("ban"))
async def ban_cmd(m: types.Message, command: CommandObject):
    if not is_admin_context(m):
        return

    user_id, reason = extract_user_id(m, command.args)
    if user_id is None:
        return await m.answer(
            "Укажите ID и причину:\n<code>/ban 123456789 спам</code>\n"
            "Или ответьте командой <code>/ban причина</code> на сообщение предложки в админ-группе.",
            parse_mode="HTML"
        )

    reason = reason.strip() or "не указана"
    banned_users[user_id] = reason
    await m.answer(
        f"🚫 Пользователь <code>{user_id}</code> заблокирован в боте.\nПричина: {html.escape(reason)}",
        parse_mode="HTML"
    )

# --- РАЗБАН В БОТЕ: /unban ID ---
@dp.message(Command("unban"))
async def unban_cmd(m: types.Message, command: CommandObject):
    if not is_admin_context(m):
        return

    user_id, _ = extract_user_id(m, command.args)
    if user_id is None:
        return await m.answer("Укажите ID: <code>/unban 123456789</code>", parse_mode="HTML")

    if banned_users.pop(user_id, None) is None:
        return await m.answer("Этого пользователя нет в бан-листе.")
    await m.answer(f"✅ Пользователь {user_id} разблокирован.")

# --- УДАЛЕНИЕ ИЗ КАНАЛА: /kick ID (или reply на сообщение предложки) ---
@dp.message(Command("kick"))
async def kick_cmd(m: types.Message, command: CommandObject):
    if not is_admin_context(m):
        return

    user_id, _ = extract_user_id(m, command.args)
    if user_id is None:
        return await m.answer("Укажите ID: <code>/kick 123456789</code>", parse_mode="HTML")

    try:
        await remove_from_channel(user_id)
        await m.answer(f"👢 Пользователь {user_id} удалён из канала.")
    except Exception as e:
        await m.answer(f"❌ Не удалось удалить из канала: {e}")

# --- ЗАКРЕПЛЕНИЕ В КАНАЛЕ: /pin номер или ссылка ---
@dp.message(Command("pin"))
async def pin_cmd(m: types.Message, command: CommandObject):
    if not is_admin_context(m):
        return

    msg_id = parse_msg_id(command.args)
    if msg_id is None:
        return await m.answer(
            "Укажите номер или ссылку:\n<code>/pin 45</code> или <code>/pin https://t.me/podslushanoMskool/45</code>",
            parse_mode="HTML"
        )
    try:
        await bot.pin_chat_message(chat_id=CHANNEL_ID, message_id=msg_id)
        await m.answer(f"📌 Сообщение #{msg_id} закреплено в канале.")
    except Exception as e:
        await m.answer(f"❌ Ошибка закрепления: {e}")

# --- ОТКРЕПЛЕНИЕ: /unpin [номер] (без номера открепит последний закреплённый) ---
@dp.message(Command("unpin"))
async def unpin_cmd(m: types.Message, command: CommandObject):
    if not is_admin_context(m):
        return

    msg_id = parse_msg_id(command.args)
    try:
        if msg_id is None:
            await bot.unpin_chat_message(chat_id=CHANNEL_ID)
        else:
            await bot.unpin_chat_message(chat_id=CHANNEL_ID, message_id=msg_id)
        await m.answer("📌 Откреплено.")
    except Exception as e:
        await m.answer(f"❌ Ошибка открепления: {e}")

# =====================================================================
# 2. ОБРАБОТЧИК ПРЕДЛОЖКИ (СТРОГО НИЖЕ ВСЕХ КОМАНД)
# =====================================================================

@dp.message(F.chat.type == "private")
async def handle_private_messages(m: types.Message):
    # Если текст начинается со слеша — это неизвестная команда, не постим ее в канал
    if m.text and m.text.startswith("/"):
        return await m.answer("❓ Неизвестная команда.")

    # Прямой пост от @jisW69
    if m.from_user.id in waiting_for_channel_post:
        waiting_for_channel_post.discard(m.from_user.id)
        try:
            sent = await bot.copy_message(
                chat_id=CHANNEL_ID,
                from_chat_id=m.chat.id,
                message_id=m.message_id
            )
            return await m.answer(
                "✅ Пост опубликован в канале от лица канала!",
                reply_markup=get_admin_delete_kb(sent.message_id)
            )
        except Exception as e:
            return await m.answer(f"❌ Ошибка публикации: {e}")

    # Обычная предложка подписчиков
    prefix = "... пишет-\n\n"
    footer = "\n\n@PodslushanoMYschoolBot"
    user_info = (
        f"\n\n👤 От: {m.from_user.full_name} (@{m.from_user.username or 'скрыто'})"
        f"\n🆔 ID: {m.from_user.id}"
    )

    try:
        if m.text:
            text = f"{prefix}{m.text}{footer}"
            await bot.send_message(CHANNEL_ID, text)
            await bot.send_message(ADMIN_GROUP_ID, text + user_info)
        elif m.photo:
            cap = f"{prefix}{m.caption or ''}{footer}"
            await bot.send_photo(CHANNEL_ID, m.photo[-1].file_id, caption=cap)
            await bot.send_photo(ADMIN_GROUP_ID, m.photo[-1].file_id, caption=cap + user_info)
        elif m.video:
            cap = f"{prefix}{m.caption or ''}{footer}"
            await bot.send_video(CHANNEL_ID, m.video.file_id, caption=cap)
            await bot.send_video(ADMIN_GROUP_ID, m.video.file_id, caption=cap + user_info)

        await m.answer("✅ Отправлено!")
    except Exception as e:
        logging.error(e)
        await m.answer("❌ Ошибка при отправке. Проверьте права бота.")

# --- ЗАПУСК ---
async def main():
    threading.Thread(target=run_flask, daemon=True).start()
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())

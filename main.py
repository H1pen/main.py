import asyncio
import logging
import os
import re
import threading
import time

from flask import Flask
from aiogram import Bot, Dispatcher, F, BaseMiddleware, types
from aiogram.filters import Command, CommandObject
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery

app = Flask(__name__)

@app.route("/")
def home():
    return "OK"

# ---------- НАСТРОЙКИ ----------
TOKEN = "8668356633:AAHWwI4AKB1zygevOaoIuEWrodIUZiSw60U"

CHANNEL_ID = -1003742221408
ADMIN_GROUP_ID = -5551460697
MANAGED_GROUPS = [-1003670917930, -5551460697]
SUPER_ADMIN = "jisw69"
PREFIX = "... пишет-\n\n"
FOOTER = "\n\n@PodslushanoMYschoolBot"

bot = Bot(TOKEN)
dp = Dispatcher()
logging.basicConfig(level=logging.INFO)

waiting = set()      # кто в режиме анонимной публикации
banned = {}          # user_id -> причина (в памяти)
last_msg = {}        # user_id -> время последнего сообщения


def is_super(u):
    return bool(u) and (u.username or "").lower() == SUPER_ADMIN

def is_admin_ctx(m):
    return is_super(m.from_user) and (m.chat.type == "private" or m.chat.id == ADMIN_GROUP_ID)

def post_kb(msg_id):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="📌 Закрепить", callback_data=f"pin:{msg_id}"),
        InlineKeyboardButton(text="🗑 Удалить", callback_data=f"del:{msg_id}"),
    ]])

def parse_msg_id(args):
    """Номер или ссылка вида https://t.me/channel/45 -> 45"""
    found = re.search(r"(\d+)$", (args or "").strip())
    return int(found.group(1)) if found else None

def target_user(m, args):
    """ID из ответа на сообщение предложки (строка 'ID: ...') или первым аргументом."""
    if m.reply_to_message:
        src = m.reply_to_message.text or m.reply_to_message.caption or ""
        found = re.search(r"ID: (\d+)", src)
        if found:
            return int(found.group(1)), args or ""
    parts = (args or "").split(maxsplit=1)
    if parts and parts[0].isdigit():
        return int(parts[0]), (parts[1] if len(parts) > 1 else "")
    return None, args or ""


class Guard(BaseMiddleware):
    """Бан-лист и кулдаун 1 минута для ЛС. Суперадмин не ограничен."""
    async def __call__(self, handler, m, data):
        u = m.from_user
        if m.chat.type == "private" and u and not is_super(u):
            if u.id in banned:
                return await m.answer(f"🚫 Вы заблокированы и не можете писать боту.\nПричина: {banned[u.id]}")
            now = time.time()
            if now - last_msg.get(u.id, 0) < 60:
                return await m.answer(f"⏳ Подожди {int(60 - (now - last_msg[u.id]))} сек.")
            last_msg[u.id] = now
        return await handler(m, data)

dp.message.middleware(Guard())


# ---------- КОМАНДЫ ----------

@dp.message(Command("start"), F.chat.type == "private")
async def start_cmd(m: types.Message):
    await m.answer("Присылай пост!")

@dp.message(Command("cancel"), F.chat.type == "private")
async def cancel_cmd(m: types.Message):
    waiting.discard(m.from_user.id)
    await m.answer("❌ Отменено.")

@dp.message(Command("post"), F.chat.type == "private")
async def post_cmd(m: types.Message, command: CommandObject):
    if not is_super(m.from_user):
        return await m.answer("⛔ Доступ запрещен.")
    if command.args:
        try:
            sent = await bot.send_message(CHANNEL_ID, command.args)
            return await m.answer("✅ Опубликовано.", reply_markup=post_kb(sent.message_id))
        except Exception as e:
            return await m.answer(f"❌ {e}")
    waiting.add(m.from_user.id)
    await m.answer("Отправьте текст, фото или видео для публикации. /cancel — отмена.")

@dp.message(Command("del"), F.chat.type == "private")
async def del_cmd(m: types.Message, command: CommandObject):
    if not is_super(m.from_user):
        return await m.answer("⛔ Доступ запрещен.")
    arg = (command.args or "").strip()
    chat, msg_id = CHANNEL_ID, None
    link = re.search(r"t\.me/c/(\d+)/(\d+)$", arg)
    if link:
        chat, msg_id = int(f"-100{link.group(1)}"), int(link.group(2))
    else:
        msg_id = parse_msg_id(arg)
    if msg_id is None:
        return await m.answer("Пример: /del 45 или /del https://t.me/channel/45")
    try:
        await bot.delete_message(chat, msg_id)
        await m.answer(f"🗑 #{msg_id} удалено.")
    except Exception as e:
        await m.answer(f"❌ {e}")

@dp.message(Command("del"), F.chat.id.in_(MANAGED_GROUPS))
async def del_in_group(m: types.Message):
    if not is_super(m.from_user):
        return
    if not m.reply_to_message:
        return await m.reply("Ответьте командой /del на сообщение.")
    try:
        await m.reply_to_message.delete()
        await m.delete()
    except Exception as e:
        await m.reply(f"❌ {e}")

@dp.message(Command("ban"))
async def ban_cmd(m: types.Message, command: CommandObject):
    if not is_admin_ctx(m):
        return
    uid, reason = target_user(m, command.args)
    if uid is None:
        return await m.answer("Формат: /ban ID причина (или ответом на сообщение предложки)")
    banned[uid] = reason.strip() or "не указана"
    await m.answer(f"🚫 {uid} заблокирован в боте.\nПричина: {banned[uid]}")

@dp.message(Command("unban"))
async def unban_cmd(m: types.Message, command: CommandObject):
    if not is_admin_ctx(m):
        return
    uid, _ = target_user(m, command.args)
    if uid is None:
        return await m.answer("Формат: /unban ID")
    await m.answer("✅ Разблокирован." if banned.pop(uid, None) else "Нет в бан-листе.")

@dp.message(Command("kick"))
async def kick_cmd(m: types.Message, command: CommandObject):
    if not is_admin_ctx(m):
        return
    uid, _ = target_user(m, command.args)
    if uid is None:
        return await m.answer("Формат: /kick ID (или ответом на сообщение предложки)")
    try:
        # ban + unban = удаление из канала без постоянного бана
        await bot.ban_chat_member(CHANNEL_ID, uid)
        await bot.unban_chat_member(CHANNEL_ID, uid, only_if_banned=True)
        await m.answer(f"👢 {uid} удалён из канала.")
    except Exception as e:
        await m.answer(f"❌ {e}")

@dp.message(Command("pin"))
async def pin_cmd(m: types.Message, command: CommandObject):
    if not is_admin_ctx(m):
        return
    msg_id = parse_msg_id(command.args)
    if msg_id is None:
        return await m.answer("Формат: /pin 45 или /pin ссылка")
    try:
        await bot.pin_chat_message(CHANNEL_ID, msg_id)
        await m.answer(f"📌 #{msg_id} закреплено.")
    except Exception as e:
        await m.answer(f"❌ {e}")

@dp.message(Command("unpin"))
async def unpin_cmd(m: types.Message, command: CommandObject):
    if not is_admin_ctx(m):
        return
    try:
        await bot.unpin_chat_message(CHANNEL_ID, parse_msg_id(command.args))  # без номера — последний
        await m.answer("📌 Откреплено.")
    except Exception as e:
        await m.answer(f"❌ {e}")


# ---------- КНОПКИ ----------

@dp.callback_query(F.data.startswith(("pin:", "del:")))
async def post_buttons(call: CallbackQuery):
    if not is_super(call.from_user):
        return await call.answer("⛔ Только @jisW69", show_alert=True)
    action, msg_id = call.data.split(":")
    try:
        if action == "pin":
            await bot.pin_chat_message(CHANNEL_ID, int(msg_id))
            await call.answer("📌 Закреплено")
        else:
            await bot.delete_message(CHANNEL_ID, int(msg_id))
            await call.message.edit_text("🗑 Пост удалён из канала.")
            await call.answer()
    except Exception as e:
        await call.answer(f"❌ {e}", show_alert=True)


# ---------- ПРЕДЛОЖКА (ВСЕГДА ПОСЛЕДНЯЯ) ----------

@dp.message(F.chat.type == "private")
async def private_handler(m: types.Message):
    if m.text and m.text.startswith("/"):
        return await m.answer("❓ Неизвестная команда.")

    if m.from_user.id in waiting:
        waiting.discard(m.from_user.id)
        try:
            sent = await bot.copy_message(CHANNEL_ID, m.chat.id, m.message_id)
            return await m.answer("✅ Опубликовано.", reply_markup=post_kb(sent.message_id))
        except Exception as e:
            return await m.answer(f"❌ {e}")

    u = m.from_user
    info = f"\n\n👤 От: {u.full_name} (@{u.username or 'скрыто'})\n🆔 ID: {u.id}"
    try:
        if m.text:
            body = PREFIX + m.text + FOOTER
            await bot.send_message(CHANNEL_ID, body)
            await bot.send_message(ADMIN_GROUP_ID, body + info)
        elif m.photo or m.video:
            send = bot.send_photo if m.photo else bot.send_video
            file_id = (m.photo[-1] if m.photo else m.video).file_id
            cap = PREFIX + (m.caption or "") + FOOTER
            await send(CHANNEL_ID, file_id, caption=cap)
            await send(ADMIN_GROUP_ID, file_id, caption=cap + info)
        else:
            return await m.answer("Поддерживаются текст, фото и видео.")
        await m.answer("✅ Отправлено!")
    except Exception as e:
        logging.error(e)
        await m.answer("❌ Ошибка при отправке. Проверьте права бота.")


# ---------- ЗАПУСК ----------

async def main():
    threading.Thread(
        target=lambda: app.run(host="0.0.0.0", port=10000), daemon=True
    ).start()
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())

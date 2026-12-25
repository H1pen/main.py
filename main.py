import asyncio, logging, os, re, threading, time
from flask import Flask
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

app = Flask(__name__)

@app.route("/")
def home():
    return "OK"

# ---------- НАСТРОЙКИ ----------
TOKEN = os.getenv("TOKEN", "8668356633:AAHWwI4AKB1zygevOaoIuEWrodIUZiSw60U")  # на Render лучше задать TOKEN в Environment
CHANNEL_ID = -1003742221408
ADMIN_GROUP_ID = -5551460697
MANAGED_GROUPS = [-1003670917930, -5551460697]
SUPER_ADMIN = "jisw69"
PREFIX = "... пишет-\n\n"
FOOTER = "\n\n@PodslushanoMYschoolBot"
COOLDOWN_SECONDS = 50

bot = Bot(TOKEN)
dp = Dispatcher()
logging.basicConfig(level=logging.INFO)
waiting = set()  # админ нажал /post и ждём его сообщение
last_post_time: dict[int, float] = {}  # user_id -> timestamp последней успешной отправки


def is_super(u):
    return bool(u) and (u.username or "").lower() == SUPER_ADMIN


@dp.message(Command("start"), F.chat.type == "private")
async def start_cmd(m: Message):
    await m.answer("Присылай пост!")


@dp.message(Command("post"), F.chat.type == "private")
async def post_cmd(m: Message, command: CommandObject):
    """Публикация в канал от имени бота. Только для @jisW69."""
    if not is_super(m.from_user):
        return await m.answer("⛔ Доступ запрещен.")
    if not command.args:
        waiting.add(m.from_user.id)
        return await m.answer("Отправьте текст, фото или видео для публикации.")
    try:
        await bot.send_message(CHANNEL_ID, command.args)
        await m.answer("✅ Опубликовано.")
    except Exception as e:
        await m.answer(f"❌ {e}")


@dp.message(Command("del"), (F.chat.type == "private") | F.chat.id.in_(MANAGED_GROUPS))
async def del_cmd(m: Message, command: CommandObject):
    """Удаление. В ЛС: /del 45 или /del ссылка (из канала). В группе: ответом на сообщение."""
    if not is_super(m.from_user):
        return
    if m.chat.type != "private":
        if not m.reply_to_message:
            return await m.reply("Ответьте командой /del на сообщение.")
        try:
            await m.reply_to_message.delete()
            return await m.delete()
        except Exception as e:
            return await m.reply(f"❌ {e}")
    arg = (command.args or "").strip()
    chat = CHANNEL_ID
    link = re.search(r"t\.me/c/(\d+)/(\d+)$", arg)
    if link:
        chat, msg_id = int(f"-100{link.group(1)}"), int(link.group(2))
    else:
        found = re.search(r"(\d+)$", arg)
        msg_id = int(found.group(1)) if found else None
    if msg_id is None:
        return await m.answer("Пример: /del 45 или /del https://t.me/c/123/45")
    try:
        await bot.delete_message(chat, msg_id)
        await m.answer(f"🗑 #{msg_id} удалено.")
    except Exception as e:
        await m.answer(f"❌ {e}")


@dp.message(F.chat.type == "private")
async def private_handler(m: Message):
    if m.text and m.text.startswith("/"):
        return await m.answer("❓ Неизвестная команда.")

    # админ в режиме /post: публикуем как есть
    if m.from_user.id in waiting:
        waiting.discard(m.from_user.id)
        try:
            await bot.copy_message(CHANNEL_ID, m.chat.id, m.message_id)
            return await m.answer("✅ Опубликовано.")
        except Exception as e:
            return await m.answer(f"❌ {e}")

    # проверка кулдауна для обычных пользователей
    user_id = m.from_user.id
    if not is_super(m.from_user):
        now = time.monotonic()
        elapsed = now - last_post_time.get(user_id, -COOLDOWN_SECONDS)
        if elapsed < COOLDOWN_SECONDS:
            left = int(COOLDOWN_SECONDS - elapsed) + (1 if (COOLDOWN_SECONDS - elapsed) % 1 else 0)
            return await m.answer(f"⏳ Подождите ещё {left} сек. перед отправкой следующего сообщения.")

    # обычный пользователь: в канал анонимно, в группу с именем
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

        if not is_super(m.from_user):
            last_post_time[user_id] = time.monotonic()
        await m.answer("✅ Отправлено!")
    except Exception as e:
        logging.error(e)
        await m.answer("❌ Ошибка при отправке. Проверьте права бота.")


async def main():
    port = int(os.environ.get("PORT", 10000))
    threading.Thread(target=lambda: app.run(host="0.0.0.0", port=port), daemon=True).start()
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

import os
os.environ['TZ'] = 'Asia/Jakarta'   # Ganti dengan zona waktu kamu, misal Asia/Jakarta

# Untuk Windows, agar time.tzset tidak error
import time
if not hasattr(time, 'tzset'):
    time.tzset = lambda : None

from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes

TOKEN = "7610168675:AAHXxviteDrBvFSRNlhdOpuCS-RLPBuoVR4"   # <-- GANTI dengan token bot kamu

async def info(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.type == "private":
        msg = f"Ini chat pribadi.\nID Telegram kamu: <code>{chat.id}</code>"
    elif chat.type == "group":
        msg = f"Ini group.\nID Group: <code>{chat.id}</code>"
    elif chat.type == "supergroup":
        msg = f"Ini supergroup.\nID Supergroup: <code>{chat.id}</code>"
    elif chat.type == "channel":
        msg = f"Ini channel.\nID Channel: <code>{chat.id}</code>"
    else:
        msg = f"ID chat ini: <code>{chat.id}</code>"
    await context.bot.send_message(chat_id=chat.id, text=msg, parse_mode="HTML")

if __name__ == '__main__':
    app = ApplicationBuilder().token(TOKEN).build()
    app.add_handler(CommandHandler("info", info))
    print("Bot siap! Kirim /info di chat pribadi, grup, atau channel...")
    app.run_polling()

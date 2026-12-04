"""Mostra o seu Id numérico do Telegram (use como ALERT_CHAT_ID). Requer o login feito."""
import os

from dotenv import load_dotenv
from telethon import TelegramClient

load_dotenv()

client = TelegramClient(
    os.environ["SESSION_PATH"], int(os.environ["API_ID"]), os.environ["API_HASH"]
)

with client:
    me = client.loop.run_until_complete(client.get_me())
    print("Seu Id (ALERT_CHAT_ID):", me.id)

"""Login único: pede telefone + código (e senha 2FA, se houver) e grava o .session."""
import os

from dotenv import load_dotenv
from telethon import TelegramClient

load_dotenv()

client = TelegramClient(
    os.environ["SESSION_PATH"], int(os.environ["API_ID"]), os.environ["API_HASH"]
)

with client:
    me = client.loop.run_until_complete(client.get_me())
    print("Logado como:", me.first_name)

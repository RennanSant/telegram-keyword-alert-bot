import asyncio
import html
import logging
import os
import re
import time

import httpx

log = logging.getLogger("notifier")

# Intervalo mínimo entre mensagens do bot, contado POR CHAT (o limite do Telegram vale
# por chat): ~1 msg/s no privado e 20/min em grupo. Os padrões deixam folga nos dois.
MIN_GAP = float(os.environ.get("MIN_GAP_SECONDS", "3"))  # chat privado: máx. 20/min
MIN_GAP_GROUP = float(os.environ.get("MIN_GAP_GROUP_SECONDS", "4"))  # grupos: máx. 15/min
MAX_TEXT = 700

_gates: dict[int, list] = {}  # chat_id -> [lock, instante do último envio]
_http: httpx.AsyncClient | None = None


class SendError(Exception):
    """Falha da Bot API. A mensagem não leva a URL (ela contém o token do bot)."""

    # Trechos da descrição que indicam falha permanente (bot removido, grupo apagado...).
    PERMANENT = (
        "chat not found",
        "bot was kicked",
        "bot was blocked",
        "bot is not a member",
        "not enough rights",
        "have no rights",
        "upgraded to a supergroup",
        "user is deactivated",
    )

    def __init__(self, status: int, description: str):
        super().__init__(f"HTTP {status}: {description}")
        self.status = status
        self.description = description

    @property
    def permanent(self) -> bool:
        """Falha que não se resolve sozinha. Um 400 de formatação, por exemplo, NÃO é."""
        d = self.description.lower()
        return self.status == 403 or (self.status == 400 and any(p in d for p in self.PERMANENT))


def _client() -> httpx.AsyncClient:
    global _http
    if _http is None:
        _http = httpx.AsyncClient(timeout=15)
    return _http


def control_chat_id() -> int:
    return int(os.environ["ALERT_CHAT_ID"])


async def _throttle(chat_id: int) -> None:
    gate = _gates.setdefault(chat_id, [asyncio.Lock(), 0.0])
    gap = MIN_GAP_GROUP if chat_id < 0 else MIN_GAP
    async with gate[0]:
        wait = gap - (time.monotonic() - gate[1])
        if wait > 0:
            await asyncio.sleep(wait)
        gate[1] = time.monotonic()


async def _api(method: str, payload: dict, chat_id: int | None = None) -> None:
    """Chama a Bot API respeitando o limite do chat e obedecendo ao 429 (retry_after)."""
    url = f"https://api.telegram.org/bot{os.environ['BOT_TOKEN']}/{method}"
    for _ in range(3):
        if chat_id is not None:
            await _throttle(chat_id)
        r = await _client().post(url, json=payload)
        if r.status_code == 429:
            retry = r.json().get("parameters", {}).get("retry_after", 10)
            log.warning("429 do Telegram (chat %s): aguardando %ss", chat_id, retry)
            await asyncio.sleep(retry + 1)
            continue
        if r.status_code >= 400:
            try:
                description = r.json().get("description", "")
            except Exception:
                description = ""
            raise SendError(r.status_code, description)
        return
    raise SendError(429, "limite do Telegram: desisti após 3 tentativas")


async def send_text(text: str, chat_id: int | None = None) -> None:
    """Texto já em HTML. Sem `chat_id`, vai para o chat de controle (seu chat privado)."""
    chat_id = control_chat_id() if chat_id is None else chat_id
    await _api(
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        chat_id,
    )


def format_alert(group: str, hits: list[str], text: str, link: str | None) -> str:
    body = re.sub(r"\n{3,}", "\n\n", text.strip())
    if len(body) > MAX_TEXT:
        body = body[:MAX_TEXT].rstrip() + "…"
    parts = [
        f"🔔 <b>{html.escape(group)}</b>",
        f"🔎 {html.escape(', '.join(hits))}",
        f"<blockquote>{html.escape(body)}</blockquote>",
    ]
    if link:
        parts.append(f'🔗 <a href="{link}">Abrir mensagem</a>')
    return "\n".join(parts)


async def send_alert(
    group: str, hits: list[str], text: str, link: str | None, chat_id: int | None = None
) -> None:
    await send_text(format_alert(group, hits, text, link), chat_id)


async def set_commands() -> None:
    cmds = [
        {"command": "list", "description": "Listar palavras-chave"},
        {"command": "add", "description": "Adicionar: /add ps5, xbox"},
        {"command": "remove", "description": "Remover: /remove ps5 ou /remove 2"},
        {"command": "destinos", "description": "Listar destinos dos alertas"},
        {"command": "destino", "description": "Gerenciar: /destino add|on|off|cmd|rm"},
        {"command": "health", "description": "Aviso diário: /health on ou off"},
        {"command": "help", "description": "Ajuda"},
    ]
    await _api("setMyCommands", {"commands": cmds})

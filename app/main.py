import asyncio
import html
import logging
import os
import shutil
import tempfile
import time
from collections import deque
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from telethon import TelegramClient, events
from telethon.tl.types import Channel

from destinations import Destinations
from health import format_uptime, get_tz, load_settings, next_report, save_settings
from matcher import find_matches, normalize, normalized, read_terms
from notifier import SendError, control_chat_id, format_alert, send_text, set_commands

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # a URL do log contém o token
log = logging.getLogger("monitor")

# O token do bot começa com o Id dele ("123456:AAAA..."). Os alertas do bot chegam
# na sua conta como mensagens recebidas; sem ignorá-los o monitor casaria com o
# próprio alerta e entraria em loop.
BOT_ID = int(os.environ["BOT_TOKEN"].split(":")[0])


# Chaves liga/desliga (definidas no docker-compose.yml).
def env_flag(name: str, default: bool) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on", "sim")


NOTIFY_BOT = env_flag("NOTIFY_BOT", True)  # alerta pelo bot a cada match
FORWARD_TO_SAVED = env_flag("FORWARD_TO_SAVED", False)  # encaminha o original p/ "Mensagens Salvas"

DEDUP_SECONDS = 3600
MAX_ALERTS_PER_HOUR = int(os.environ.get("MAX_ALERTS_PER_HOUR", "60"))  # por destino

# Aviso diário de funcionamento e saúde do container.
HEALTH_HOUR = int(os.environ.get("HEALTH_HOUR", "9"))
TZ = get_tz(os.environ.get("TIMEZONE", "America/Sao_Paulo"))
HEARTBEAT_PATH = Path(os.environ.get("HEARTBEAT_PATH", Path(tempfile.gettempdir()) / "heartbeat"))
DISCONNECT_LIMIT = 300  # segundos sem conexão até o processo se encerrar (o Docker reinicia)
STARTED = time.time()
alerts_since_report = 0

# --- lista inicial de palavras-chave (só semente/migração) ----------------------
KW_PATH = Path(os.environ.get("KEYWORDS_PATH", "keywords.txt"))
if not KW_PATH.exists():  # primeira execução: copia a lista inicial da imagem
    shutil.copy("keywords.txt", KW_PATH)

# --- configurações salvas pelo bot (ficam no volume) ----------------------------
SETTINGS_PATH = KW_PATH.with_name("settings.json")
SETTINGS: dict = load_settings(SETTINGS_PATH)  # ex.: {"daily_health": false}


def daily_health_on() -> bool:
    return SETTINGS.get("daily_health", True)


# --- destinos: cada um é um monitor com palavras-chave e comandos próprios ------
CONTROL_ID = control_chat_id()  # seu chat privado: comandos de gestão e avisos
# Na 1ª execução com este formato, a lista antiga (keywords.txt) vira a do chat privado.
DEST = Destinations(KW_PATH.with_name("destinations.json"), CONTROL_ID, read_terms(KW_PATH))


client = TelegramClient(
    os.environ["SESSION_PATH"], int(os.environ["API_ID"]), os.environ["API_HASH"]
)
seen: dict[tuple[int, int], float] = {}  # (destino, hash do texto) -> quando alertou
recent: dict[int, deque] = {}  # destino -> horários dos últimos alertas (limite por hora)
dropped: dict[int, int] = {}  # destino -> alertas descartados pelo limite
queue: asyncio.Queue = asyncio.Queue(maxsize=50)


def allow_alert(dest_id: int, now: float) -> bool:
    window = recent.setdefault(dest_id, deque())
    while window and now - window[0] > 3600:
        window.popleft()
    if len(window) >= MAX_ALERTS_PER_HOUR:
        return False
    window.append(now)
    return True


# --- monitoramento -------------------------------------------------------------
@client.on(events.NewMessage(incoming=True))
async def handler(event):
    global alerts_since_report
    text = event.raw_text
    if event.is_private:  # conversas com pessoas e bots: fora do monitoramento
        return
    if not text or event.chat_id == BOT_ID or event.sender_id == BOT_ID:
        return
    # Destinos (ligados ou não) nunca são monitorados: evita o alerta voltar para o
    # mesmo grupo quando alguém de lá escrever uma palavra-chave.
    if event.chat_id in DEST.ids():
        return

    # Cada destino ligado confere a mensagem contra as SUAS palavras-chave.
    now = time.time()
    targets = []  # (destino, palavras que casaram)
    for d in DEST.enabled():
        hits = find_matches(text, normalized(d["keywords"]))
        if not hits:
            continue
        key = (d["id"], hash(text))
        if now - seen.get(key, 0) < DEDUP_SECONDS:
            continue  # já alertei esse destino sobre este texto
        if not allow_alert(d["id"], now):
            dropped[d["id"]] = dropped.get(d["id"], 0) + 1
            if dropped[d["id"]] == 1:
                log.warning("limite de %d alertas/hora atingido em %r", MAX_ALERTS_PER_HOUR, d["name"])
                try:
                    queue.put_nowait({"notice": (
                        f"⚠️ Limite de {MAX_ALERTS_PER_HOUR} alertas/hora atingido em "
                        f"“{d['name']}”. Os próximos serão descartados até liberar.")})
                except asyncio.QueueFull:
                    pass
            continue
        dropped[d["id"]] = 0
        seen[key] = now
        targets.append((d, hits))

    if not targets:
        return  # sem match em nenhum destino: descarta, nada é gravado
    for k in [k for k, t in seen.items() if now - t > DEDUP_SECONDS]:
        del seen[k]

    chat = await event.get_chat()
    username = getattr(chat, "username", None)
    if username:
        link = f"https://t.me/{username}/{event.id}"
    elif isinstance(chat, Channel):
        link = f"https://t.me/c/{chat.id}/{event.id}"  # canal/grupo privado
    else:
        link = None
    group = getattr(chat, "title", None) or getattr(chat, "first_name", "privado")

    log.info("match em %r: %s", group, {d["name"]: hits for d, hits in targets})
    try:
        queue.put_nowait(
            {"group": group, "text": text, "link": link, "message": event.message, "targets": targets}
        )
        alerts_since_report += 1
    except asyncio.QueueFull:
        log.warning("fila cheia: alerta descartado")


async def deliver(item: dict) -> None:
    """Envia o alerta a cada destino que casou, em paralelo. A falha de um não afeta os outros."""
    targets = item["targets"]
    results = await asyncio.gather(
        *(
            send_text(format_alert(item["group"], hits, item["text"], item["link"]), d["id"])
            for d, hits in targets
        ),
        return_exceptions=True,
    )
    for (d, _), result in zip(targets, results):
        if isinstance(result, Exception):
            await on_delivery_failure(d, result)


async def on_delivery_failure(dest: dict, error: Exception) -> None:
    log.error("falha ao enviar para %r (%s): %s", dest["name"], dest["id"], error)
    # Só desativa em falha permanente (bot removido, grupo apagado...) e nunca o chat
    # de controle. Erros passageiros (rede, 429) apenas ficam no log.
    if not (isinstance(error, SendError) and error.permanent) or dest["id"] == CONTROL_ID:
        return
    DEST.set_enabled(dest["id"], False)
    try:
        await send_text(
            f"⚠️ Não consegui enviar para <b>{html.escape(dest['name'])}</b> "
            f"({html.escape(error.description)}). Desativei esse destino.\n"
            "Corrija (ex.: readicione o bot ao grupo) e use /destino on."
        )
    except Exception:
        log.exception("falha ao avisar sobre o destino desativado")


async def worker():
    """Consome a fila um item por vez; o notifier cuida do intervalo entre envios."""
    while True:
        item = await queue.get()
        try:
            if "notice" in item:
                await send_text(html.escape(item["notice"]))  # só no chat de controle
                continue
            if NOTIFY_BOT:
                await deliver(item)
            if FORWARD_TO_SAVED:
                try:  # original (com imagens/formatação) em "Mensagens Salvas"
                    await client.forward_messages("me", item["message"])
                except Exception:
                    log.exception("falha ao encaminhar mensagem")
        except Exception:
            log.exception("falha ao enviar alerta")
        finally:
            queue.task_done()


# --- aviso diário e saúde do container -----------------------------------------
async def daily_health():
    """Todo dia às HEALTH_HOUR manda "estou vivo" (se não estiver desativado pelo /health)."""
    global alerts_since_report
    while True:
        now = datetime.now(TZ)
        await asyncio.sleep((next_report(now, HEALTH_HOUR) - now).total_seconds())
        if daily_health_on():
            monitors = "\n".join(
                f"   – {html.escape(d['name'])}: {len(d['keywords'])} palavras-chave"
                for d in DEST.enabled()
            ) or "   – nenhum destino ligado"
            try:
                await send_text(
                    "✅ <b>Monitor ativo</b>\n"
                    f"• Destinos ligados:\n{monitors}\n"
                    f"• {alerts_since_report} alertas nas últimas 24h\n"
                    f"• ligado há {format_uptime(time.time() - STARTED)}\n\n"
                    "Para desativar este aviso: /health off"
                )
            except Exception:
                log.exception("falha ao enviar o aviso diário")
        alerts_since_report = 0


async def heartbeat():
    """Grava um 'pulso' a cada 30 s enquanto conectado (o HEALTHCHECK do Docker lê isso).
    Sem conexão por DISCONNECT_LIMIT s, encerra o processo para o Docker reiniciar."""
    down_since = None
    while True:
        if client.is_connected():
            down_since = None
            try:
                HEARTBEAT_PATH.write_text(str(time.time()))
            except OSError:
                log.exception("não consegui gravar o heartbeat")
        else:
            down_since = down_since or time.time()
            if time.time() - down_since > DISCONNECT_LIMIT:
                log.error("sem conexão há %ds; encerrando para o Docker reiniciar", DISCONNECT_LIMIT)
                os._exit(1)
        await asyncio.sleep(30)


# --- comandos -------------------------------------------------------------------
# Só mensagens SUAS (outgoing) viram comandos, então ninguém mais consegue usá-los.
# Onde você digita define o escopo:
#   - chat privado com o bot ......... gerencia o chat privado (e os destinos)
#   - grupo de destino com comandos .. gerencia as palavras-chave DAQUELE grupo
HELP_BASE = (
    "<b>Palavras-chave deste chat</b>\n"
    "/list — mostra as palavras-chave\n"
    "/add ps5, xbox — adiciona (separe por vírgula)\n"
    "/remove ps5 — remove pelo nome\n"
    "/remove 2 — remove pelo número da lista\n\n"
    "<b>Como casa</b>\n"
    "• uma palavra: palavra inteira (ps5)\n"
    "• várias palavras: todas por perto, em qualquer ordem (monitor samsung)\n"
    '• entre aspas: trecho exato, na ordem ("playstation 5")'
)
HELP_CONTROL = (
    HELP_BASE
    + "\n\n<b>Destinos dos alertas</b> (só aqui, no chat privado)\n"
    "/destinos — lista os destinos\n"
    "/destino add Nome do Grupo — cadastra um grupo (o bot precisa estar nele)\n"
    "/destino off 2 · /destino on 2 — desliga / liga o destino 2\n"
    "/destino cmd 2 on|off — aceita (ou não) comandos digitados dentro do grupo 2\n"
    "/destino rm 2 — remove\n"
    "/health on|off — aviso diário de funcionamento"
)
ONLY_CONTROL = "Esse comando só funciona no chat privado com o bot."


def fmt_list(dest: dict) -> str:
    terms = dest["keywords"]
    if not terms:
        return "Nenhuma palavra-chave cadastrada neste chat. Use /add."
    lines = [f"{i}. {html.escape(t)}" for i, t in enumerate(terms, 1)]
    return f"<b>Palavras-chave — {html.escape(dest['name'])}:</b>\n" + "\n".join(lines)


def fmt_destinos() -> str:
    lines = []
    for i, d in enumerate(DEST.items, 1):
        estado = "✅ ligado" if d["enabled"] else "⏸️ desligado"
        extra = f"{len(d['keywords'])} palavras"
        if d["id"] != CONTROL_ID:
            extra += " · comandos no grupo: " + ("ligados" if d["commands"] else "desligados")
        lines.append(f"{i}. {html.escape(d['name'])} — {estado} · {extra}")
    text = "<b>Destinos dos alertas:</b>\n" + "\n".join(lines)
    if not DEST.enabled():
        text += "\n\n⚠️ Nenhum destino ligado: os alertas só aparecem no log."
    return text


async def find_groups(name: str) -> list:
    """Grupos/canais das suas conversas cujo nome casa (sem acento/maiúscula)."""
    wanted = normalize(name)
    exact, partial = [], []
    async for d in client.iter_dialogs():
        if not (d.is_group or d.is_channel):
            continue
        title = normalize(d.name or "")
        if title == wanted:
            exact.append(d)
        elif wanted in title:
            partial.append(d)
    return exact or partial


async def destino_command(arg: str) -> str:
    sub, _, rest = arg.partition(" ")
    sub, rest = sub.lower(), rest.strip()
    usage = ("Uso: /destino add Nome do Grupo · /destino off 2 · /destino on 2 · "
             "/destino cmd 2 on|off · /destino rm 2 (veja os números em /destinos)")

    if sub == "add":
        if not rest:
            return usage
        found = await find_groups(rest)
        if not found:
            return f"Não achei nenhum grupo/canal com o nome “{html.escape(rest)}” nas suas conversas."
        if len(found) > 1:
            names = "\n".join(f"• {html.escape(d.name)}" for d in found[:10])
            return f"Achei mais de um. Digite o nome completo:\n{names}"
        group = found[0]
        # Só cadastra depois de provar que o bot consegue escrever lá.
        try:
            await send_text("✅ Destino cadastrado: os alertas também chegarão aqui.", group.id)
        except Exception as e:
            return (f"Não consegui enviar para <b>{html.escape(group.name)}</b> "
                    f"({html.escape(str(e))}). O bot está no grupo e pode escrever nele?")
        # O destino novo começa com uma CÓPIA das palavras do chat privado (depois são independentes).
        DEST.add(group.id, group.name, DEST.by_id(CONTROL_ID)["keywords"])
        log.info("destino cadastrado: %r (%s)", group.name, group.id)
        return (f"✅ Cadastrado: <b>{html.escape(group.name)}</b>, com uma cópia das suas palavras-chave.\n"
                "Para gerenciar as palavras dele de dentro do grupo: /destino cmd N on\n\n"
                + fmt_destinos())

    if sub == "cmd":
        num, _, onoff = rest.partition(" ")
        onoff = onoff.strip().lower()
        dest = DEST.get(int(num)) if num.isdigit() else None
        if dest is None or onoff not in ("on", "off"):
            return "Uso: /destino cmd 2 on|off\n\n" + fmt_destinos()
        if dest["id"] == CONTROL_ID:
            return "O chat privado sempre aceita comandos."
        DEST.set_commands(dest["id"], onoff == "on")
        log.info("comandos no destino %r: %s", dest["name"], onoff)
        return fmt_destinos()

    if sub in ("on", "off", "rm"):
        dest = DEST.get(int(rest)) if rest.isdigit() else None
        if dest is None:
            return "Número inválido.\n\n" + fmt_destinos()
        if sub == "rm":
            if dest["id"] == CONTROL_ID:
                return "O seu chat privado é o canal de controle e não pode ser removido. Use /destino off 1."
            DEST.remove(dest["id"])
        else:
            DEST.set_enabled(dest["id"], sub == "on")
        log.info("destino %s: %r", sub, dest["name"])
        return fmt_destinos()

    return usage


def run_keyword_command(dest: dict, cmd: str, arg: str) -> str | None:
    """/list, /add, /remove sobre as palavras-chave do destino `dest`."""
    terms = dest["keywords"]
    if cmd == "/list":
        return fmt_list(dest)
    if cmd == "/add":
        new = [t.strip() for t in arg.split(",") if t.strip()]
        if not new:
            return "Uso: /add ps5, xbox"
        added = []
        for t in new:
            if normalize(t) not in normalized(terms + added):
                added.append(t)
        if added:
            dest["keywords"] = terms + added
            DEST.save()
        return (f"✅ Adicionado: {html.escape(', '.join(added))}\n\n" if added
                else "Já estava na lista.\n\n") + fmt_list(dest)
    if cmd == "/remove":
        if not arg:
            return "Uso: /remove ps5  ou  /remove 2"
        if arg.isdigit() and 1 <= int(arg) <= len(terms):
            target = terms[int(arg) - 1]
        else:
            target = next((t for t in terms if normalize(t) == normalize(arg)), None)
        if target is None:
            return "Não encontrei essa palavra.\n\n" + fmt_list(dest)
        dest["keywords"] = [t for t in terms if t != target]
        DEST.save()
        return f"🗑️ Removido: {html.escape(target)}\n\n" + fmt_list(dest)
    return None


@client.on(events.NewMessage(outgoing=True))
async def commands(event):
    if event.chat_id == BOT_ID:  # chat privado com o bot -> destino de controle
        dest = DEST.by_id(CONTROL_ID)
    else:  # grupo de destino que liberou comandos
        dest = DEST.by_id(event.chat_id)
        if dest is None or not dest["commands"]:
            return
    is_control = dest["id"] == CONTROL_ID

    text = (event.raw_text or "").strip()
    if not text.startswith("/"):
        return
    cmd, _, arg = text.partition(" ")
    cmd = cmd.split("@")[0].lower()
    arg = arg.strip()

    if cmd in ("/start", "/help"):
        reply = HELP_CONTROL if is_control else HELP_BASE
    elif cmd in ("/list", "/add", "/remove"):
        reply = run_keyword_command(dest, cmd, arg)
    elif cmd in ("/destinos", "/destino", "/health"):
        if not is_control:
            reply = ONLY_CONTROL
        elif cmd == "/destinos":
            reply = fmt_destinos()
        elif cmd == "/destino":
            reply = await destino_command(arg)
        else:  # /health
            if arg.lower() in ("on", "off"):
                SETTINGS["daily_health"] = arg.lower() == "on"
                save_settings(SETTINGS_PATH, SETTINGS)
            elif arg:
                reply = "Uso: /health on  ou  /health off"
                await send_text(reply, dest["id"])
                return
            state = "ligado" if daily_health_on() else "desligado"
            reply = f"Aviso diário de funcionamento: <b>{state}</b> (todo dia às {HEALTH_HOUR:02d}h)."
    else:
        return  # comando que não é nosso (em grupos, pode ser de outro bot): ignora
    if reply:
        await send_text(reply, dest["id"])


async def main():
    await client.start()  # usa a sessão salva; não pede código
    tasks = [  # guarda as referências (senão o Python pode descartar as tarefas)
        asyncio.create_task(worker()),
        asyncio.create_task(daily_health()),
        asyncio.create_task(heartbeat()),
    ]
    try:
        await set_commands()  # menu "/" do bot
    except Exception:
        log.exception("não consegui registrar os comandos do bot")
    log.info("NOTIFY_BOT=%s FORWARD_TO_SAVED=%s | aviso diário=%s às %02dh | destinos ligados: %d/%d",
             NOTIFY_BOT, FORWARD_TO_SAVED, daily_health_on(), HEALTH_HOUR,
             len(DEST.enabled()), len(DEST.items))
    for d in DEST.items:
        log.info("destino %r: %s | %d palavras-chave | comandos=%s",
                 d["name"], "ligado" if d["enabled"] else "desligado", len(d["keywords"]), d["commands"])
    await client.run_until_disconnected()
    for t in tasks:
        t.cancel()


if __name__ == "__main__":
    asyncio.run(main())

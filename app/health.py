"""Funções do aviso diário de funcionamento e das configurações salvas pelo bot."""
import json
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo


def get_tz(name: str) -> tzinfo:
    try:
        return ZoneInfo(name)
    except Exception:
        return timezone.utc


def next_report(now: datetime, hour: int) -> datetime:
    """Próximo horário `hour`:00 (hoje, se ainda não passou; senão amanhã)."""
    target = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    return target if target > now else target + timedelta(days=1)


def format_uptime(seconds: float) -> str:
    minutes = int(seconds // 60)
    days, minutes = divmod(minutes, 1440)
    hours, minutes = divmod(minutes, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}min"
    return f"{minutes}min"


def load_settings(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_settings(path: Path, settings: dict) -> None:
    path.write_text(json.dumps(settings, indent=2), encoding="utf-8")

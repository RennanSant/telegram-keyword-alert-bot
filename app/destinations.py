"""Destinos dos alertas (chat privado, grupos...). Cada destino é um "monitor" próprio.

Salvo em JSON no volume. Cada destino:
    {"id": <id do chat>, "name": "<nome>", "enabled": true|false,
     "commands": true|false, "keywords": ["ps5", "monitor samsung", ...]}

- enabled   : recebe alertas?
- commands  : aceita comandos (/list, /add, /remove) digitados DENTRO desse chat?
              (só valem comandos vindos da sua conta)
- keywords  : lista de palavras-chave própria do destino.

O destino de controle (o seu chat privado com o bot) está sempre na lista, sempre
aceita comandos e não pode ser removido: é por ele que chegam as respostas dos
comandos de gestão e os avisos.
"""
import json
from pathlib import Path


class Destinations:
    def __init__(
        self,
        path,
        control_id: int,
        seed_keywords: list[str],
        control_name: str = "Meu chat privado",
    ):
        self.path = Path(path)
        self.control_id = control_id
        self.seed = list(seed_keywords)  # migração: lista antiga (keywords.txt)
        self.items: list[dict] = self._load()
        if not any(d["id"] == control_id for d in self.items):
            self.items.insert(0, self._new(control_id, control_name, list(self.seed)))
        for d in self.items:  # o chat de controle sempre aceita comandos
            if d["id"] == control_id:
                d["commands"] = True
        self.save()

    def _new(self, chat_id: int, name: str, keywords: list[str]) -> dict:
        return {
            "id": chat_id,
            "name": name,
            "enabled": True,
            "commands": chat_id == self.control_id,
            "keywords": keywords,
        }

    def _load(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            items = []
            for d in data:
                chat_id = int(d["id"])
                keywords = d.get("keywords")
                items.append(
                    {
                        "id": chat_id,
                        "name": str(d["name"]),
                        "enabled": bool(d.get("enabled", True)),
                        "commands": bool(d.get("commands", chat_id == self.control_id)),
                        # arquivo antigo (sem "keywords"): herda a lista de antes
                        "keywords": [str(k) for k in keywords] if keywords is not None else list(self.seed),
                    }
                )
            return items
        except Exception:
            return []

    def save(self) -> None:
        self.path.write_text(json.dumps(self.items, indent=2, ensure_ascii=False), encoding="utf-8")

    def ids(self) -> set[int]:
        """Todos os destinos cadastrados (ligados ou não): nunca são monitorados."""
        return {d["id"] for d in self.items}

    def enabled(self) -> list[dict]:
        return [d for d in self.items if d["enabled"]]

    def by_id(self, chat_id: int) -> dict | None:
        return next((d for d in self.items if d["id"] == chat_id), None)

    def get(self, number: int) -> dict | None:
        """Destino pelo número da lista (começa em 1)."""
        return self.items[number - 1] if 1 <= number <= len(self.items) else None

    def add(self, chat_id: int, name: str, keywords: list[str]) -> dict:
        """Cadastra um destino novo (comandos desligados). Se já existe: atualiza o nome e religa."""
        d = self.by_id(chat_id)
        if d:
            d["name"], d["enabled"] = name, True
        else:
            d = self._new(chat_id, name, list(keywords))
            self.items.append(d)
        self.save()
        return d

    def set_enabled(self, chat_id: int, enabled: bool) -> None:
        if d := self.by_id(chat_id):
            d["enabled"] = enabled
            self.save()

    def set_commands(self, chat_id: int, on: bool) -> None:
        if (d := self.by_id(chat_id)) and chat_id != self.control_id:
            d["commands"] = on
            self.save()

    def remove(self, chat_id: int) -> None:
        self.items = [d for d in self.items if d["id"] != chat_id]
        self.save()

#!/usr/bin/env python3
"""Guardrail: impede que dados pessoais, tokens e segredos entrem no repositório.

Modos:
  --staged        arquivos no stage (usado pelo hook pre-commit)
  --tree          árvore de trabalho (rastreados + novos não ignorados) + testes do .gitignore
  --history       TODO o histórico das branches e tags locais (usado pelo hook pre-push)
  --msg ARQUIVO   mensagem de commit (usado pelo hook commit-msg)

O que bloqueia:
  1. caminhos proibidos (.env, data/, *.session, chaves, backups, binários...);
  2. padrões de segredo (token de bot, tokens do GitHub, chaves, api_hash, telefone,
     e-mail, IPs de rede interna, caminhos de usuário, convites do Telegram...);
  3. valores LOCAIS: lê o seu .env, o data/destinations.json e o arquivo .guardrail-local
     (todos fora do git) e bloqueia qualquer arquivo que contenha esses valores reais;
  4. qualquer atribuição a IA / coautor (Claude, Anthropic, Co-Authored-By...).

Nunca imprime o valor encontrado: só arquivo, linha e a regra violada.
Exceção pontual em uma linha: comentário com o marcador  guardrail:allow
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ALLOW_MARK = "guardrail:allow"

# Arquivos do próprio guardrail citam as palavras da regra de atribuição.
SELF = {"scripts/guardrail.py", ".githooks/pre-commit", ".githooks/pre-push", ".githooks/commit-msg"}

# Valores de exemplo que a documentação pode conter.
PLACEHOLDERS = {
    "123456",
    "123456789",
    "0123456789abcdef0123456789abcdef",
    "+5511999999999",
}

ATTRIBUTION = re.compile(r"(?i)\b(claude|anthropic)\b|co-authored-by|generated with")

RULES: list[tuple[str, re.Pattern]] = [
    ("token de bot do Telegram", re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{30,}\b")),
    ("token do GitHub", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("chave da AWS", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("token do Slack", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("chave privada", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("api_hash do Telegram", re.compile(r"(?i)api[_-]?hash\W{0,4}([0-9a-f]{32})\b")),
    ("API_ID preenchido", re.compile(r"(?im)^\s*(?:export\s+)?API_ID\s*=\s*['\"]?(\d{5,})")),
    (
        "atribuição de segredo",
        re.compile(r"(?i)\b\w*(?:token|secret|passw(?:or)?d|senha|api[_-]?key)\w*\s*[=:]\s*['\"]?([A-Za-z0-9_+/=-]{20,})"),
    ),
    ("número de telefone", re.compile(r"(?<![\w.])(\+\d{10,15})\b")),
    ("e-mail", re.compile(r"\b[\w.+-]+@(?!example\.)[\w-]+\.[\w.-]+\b")),
    (
        "IP de rede interna",
        re.compile(r"\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01])|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))\.\d{1,3}\.\d{1,3}\b"),
    ),
    ("convite do Telegram", re.compile(r"t\.me/(?:\+|joinchat/)[\w-]+")),
    ("caminho de usuário do Windows", re.compile(r"(?i)\b[a-z]:[\\/]+users[\\/]+\w+")),
    ("caminho de usuário do Linux", re.compile(r"(?<![\w~])/home/(?!usuario\b|user\b)\w+")),
]


def blocked_path(p: str) -> str | None:
    low = p.lower().replace("\\", "/")
    name = low.rsplit("/", 1)[-1]
    if name.startswith(".env") and name != ".env.example":
        return "arquivo de ambiente (.env)"
    if low.startswith("data/") or "/data/" in low:
        return "pasta data/ (sessão, destinos, configurações)"
    if re.search(r"\.session(-journal)?$|\.session\.", low):
        return "arquivo de sessão do Telegram (dá acesso à sua conta)"
    if re.search(r"\.(pem|key|p12|pfx|jks|kdbx|ovpn)$", low) or re.match(r"id_(rsa|ed25519|ecdsa|dsa)", name):
        return "chave / certificado"
    if re.search(r"\.bak($|[-.])", low):
        return "arquivo de backup"
    if name in {"destinations.json", "settings.json", "heartbeat", ".guardrail-local"}:
        return "arquivo de estado local"
    if re.search(r"\.(sqlite3?|db|log)$", low):
        return "banco de dados / log"
    if low.startswith(".venv/") or "/__pycache__/" in low or low.endswith(".pyc"):
        return "ambiente virtual / cache"
    return None


def git(*args: str, text: bool = False):
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True)
    if r.returncode != 0 and "check-ignore" not in args:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.decode(errors='replace').strip()}")
    return (r.stdout.decode("utf-8", errors="replace") if text else r.stdout), r.returncode


# --- valores locais (nunca versionados) -----------------------------------------
def load_denylist() -> list[tuple[str, re.Pattern]]:
    raw: list[tuple[str, str]] = []

    env = ROOT / ".env"
    if env.exists():
        skip = {"SESSION_PATH", "KEYWORDS_PATH", "HEARTBEAT_PATH", "TIMEZONE"}
        for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"\s*(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(.*)$", line)
            if not m:
                continue
            key, val = m.group(1).upper(), m.group(2).strip().strip("'\"")
            if not val or key in skip or not re.search(r"ID|HASH|TOKEN|SECRET|KEY|PASS|PHONE|CHAT", key):
                continue
            raw.append((f".env:{key}", val))
            if ":" in val:  # token de bot: "<id>:<segredo>"
                raw.extend((f".env:{key} (parte)", part) for part in val.split(":"))

    dest = ROOT / "data" / "destinations.json"
    if dest.exists():
        try:
            for d in json.loads(dest.read_text(encoding="utf-8")):
                raw.append(("id de destino", str(abs(int(d["id"])))))
                if d.get("name") and d["name"] != "Meu chat privado":
                    raw.append(("nome de grupo de destino", str(d["name"])))
        except Exception:
            pass

    extra = ROOT / ".guardrail-local"
    if extra.exists():
        for line in extra.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.strip() and not line.startswith("#"):
                raw.append((".guardrail-local", line.strip()))

    out, seen = [], set()
    for label, val in raw:
        if len(val) < 4 or val in seen or val in PLACEHOLDERS:
            continue
        seen.add(val)
        rx = rf"(?<!\d){re.escape(val)}(?!\d)" if val.isdigit() else re.escape(val)
        out.append((label, re.compile(rx, re.IGNORECASE)))
    return out


# --- varredura --------------------------------------------------------------------
Finding = tuple[str, str, str]  # (onde, linha, regra)


def scan_line(line: str, deny, check_attribution: bool) -> list[str]:
    if ALLOW_MARK in line:
        return []
    hits: list[str] = []
    for name, rx in RULES:
        for m in rx.finditer(line):
            shown = m.group(m.lastindex) if m.lastindex else m.group(0)
            if shown in PLACEHOLDERS:
                continue
            hits.append(name)
            break
    if check_attribution and ATTRIBUTION.search(line):
        hits.append("atribuição a IA / coautor")
    for label, rx in deny:
        if rx.search(line):
            hits.append(f"valor local protegido ({label})")
    return hits


def scan_file(path: str, data: bytes, deny, findings: list[Finding]) -> None:
    why = blocked_path(path)
    if why:
        findings.append((path, "-", f"caminho proibido: {why}"))
        return
    if b"\x00" in data:
        findings.append((path, "-", "arquivo binário (confira à mão; imagens podem ter dados pessoais)"))
        return
    text = data.decode("utf-8", errors="replace")
    for n, line in enumerate(text.splitlines(), 1):
        for rule in scan_line(line, deny, path not in SELF):
            findings.append((path, str(n), rule))


def email_of(ident: str) -> str:
    m = re.search(r"<([^>]*)>", ident)
    return m.group(1) if m else ""


def identity_hits(ident: str, deny) -> list[str]:
    """Autor/committer: sem identidade de IA e sem e-mail pessoal (o do histórico é público)."""
    hits = []
    if ATTRIBUTION.search(ident):
        hits.append("autor/committer com identidade de IA")
    email = email_of(ident)
    for label, rx in deny:
        if email and rx.search(email):
            hits.append(f"e-mail pessoal na identidade do commit ({label}); use o noreply do GitHub")
    return hits


def check_identity(findings: list[Finding], deny) -> None:
    for var in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
        out, _ = git("var", var, text=True)
        for rule in identity_hits(out, deny):
            findings.append((var.lower(), "-", rule))


def mode_staged(deny) -> list[Finding]:
    findings: list[Finding] = []
    out, _ = git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z")
    for p in filter(None, out.decode("utf-8", errors="replace").split("\0")):
        data, _ = git("show", f":{p}")
        scan_file(p, data, deny, findings)
    check_identity(findings, deny)
    return findings


def mode_tree(deny) -> list[Finding]:
    findings: list[Finding] = []
    out, _ = git("ls-files", "-co", "--exclude-standard", "-z")
    for p in filter(None, out.decode("utf-8", errors="replace").split("\0")):
        f = ROOT / p
        if f.is_file():
            scan_file(p, f.read_bytes(), deny, findings)
    # O .gitignore precisa proteger os arquivos sensíveis típicos.
    for p in (".env", ".env.local", "data/monitor.session", "data/destinations.json", "data/settings.json", "x.session"):
        _, rc = git("check-ignore", "-q", p)
        if rc != 0:
            findings.append((".gitignore", "-", f"não protege '{p}'"))
    return findings


def mode_history(deny) -> list[Finding]:
    findings: list[Finding] = []
    # Só branches e tags LOCAIS: é o que um push envia. (`--all` incluiria as referências
    # remotas, ou seja, o que já está publicado e pode estar sendo substituído.)
    out, _ = git("log", "--branches", "--tags", "--name-only", "--pretty=format:", text=True)
    for p in sorted({l for l in out.splitlines() if l}):
        why = blocked_path(p)
        if why:
            findings.append((p, "histórico", f"caminho proibido: {why}"))
    out, _ = git("log", "--branches", "--tags", "-p", "-U0", "--no-color", "--pretty=format:@@COMMIT %h", text=True)
    commit, current = "?", ""
    for line in out.splitlines():
        if line.startswith("@@COMMIT "):
            commit = line.split()[1]
        elif line.startswith("+++ "):
            current = line[4:].removeprefix("b/")  # arquivo da próxima sequência de linhas '+'
        elif line.startswith("Binary files"):
            findings.append((f"commit {commit}", "-", "binário no histórico"))
        elif line.startswith("+"):
            for rule in scan_line(line[1:], deny, current not in SELF):
                findings.append((f"commit {commit} ({current})", "-", rule))
    hashes, _ = git("log", "--branches", "--tags", "--format=%H", text=True)
    for h in hashes.split():
        meta, _ = git("show", "-s", "--format=%an <%ae>%n%cn <%ce>%n%B", h, text=True)
        if ATTRIBUTION.search(meta):
            findings.append((f"commit {h[:7]}", "-", "mensagem/autor com atribuição a IA / coautor"))
        for ident in meta.splitlines()[:2]:  # linha 1 = autor, linha 2 = committer
            for rule in identity_hits(ident, deny):
                findings.append((f"commit {h[:7]}", "-", rule))
    return findings


def mode_msg(path: str, deny) -> list[Finding]:
    findings: list[Finding] = []
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    if ATTRIBUTION.search(text):
        findings.append(("mensagem do commit", "-", "atribuição a IA / coautor (remova a linha)"))
    check_identity(findings, deny)
    return findings


def main() -> int:
    for stream in (sys.stdout, sys.stderr):  # console do Windows usa cp1252 por padrão
        stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--staged", action="store_true")
    g.add_argument("--tree", action="store_true")
    g.add_argument("--history", action="store_true")
    g.add_argument("--msg", metavar="ARQUIVO")
    a = ap.parse_args()

    deny = load_denylist()
    if a.msg:
        findings = mode_msg(a.msg, deny)
    elif a.staged:
        findings = mode_staged(deny)
    elif a.history:
        findings = mode_history(deny)
    else:
        findings = mode_tree(deny)

    if not findings:
        print(f"guardrail: OK ({len(deny)} valores locais protegidos)")
        return 0
    print("\n⛔ guardrail: BLOQUEADO. Nada foi enviado/commitado.\n", file=sys.stderr)
    for where, line, rule in sorted(set(findings)):
        print(f"  {where}:{line}  →  {rule}", file=sys.stderr)
    print(
        "\nCorrija os itens acima (o valor encontrado não é exibido de propósito).\n"
        "Falso positivo? Marque a linha com o comentário  guardrail:allow",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())

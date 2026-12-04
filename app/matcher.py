import os
import re
import unicodedata
from pathlib import Path

HEADER = (
    "# Gerenciado pelo bot (/add, /remove, /list). Pode editar à mão também.\n"
    "# Uma palavra ou expressão por linha. Linhas com # são ignoradas.\n"
)


def normalize(text: str) -> str:
    """Minúsculas e sem acentos: 'PROMOÇÃO' -> 'promocao'."""
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def read_terms(path) -> list[str]:
    """Termos como foram digitados (preserva maiúsculas), sem comentários."""
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [l.strip() for l in lines if l.strip() and not l.lstrip().startswith("#")]


def write_terms(path, terms: list[str]) -> None:
    Path(path).write_text(HEADER + "\n".join(terms) + "\n", encoding="utf-8")


def normalized(terms: list[str]) -> list[str]:
    return [normalize(t) for t in terms]


# Quantas palavras "estranhas" podem ficar entre as palavras de um termo.
# Com 2: 'monitor samsung' casa 'Monitor Gamer Curvo Samsung', mas não um texto
# em que as duas palavras estão longe uma da outra.
PROXIMITY = int(os.environ.get("MATCH_PROXIMITY_WORDS", "2"))


def _phrase(norm: str, phrase: str) -> bool:
    """Trecho exato, palavras inteiras ('ps5' não casa em 'ps50')."""
    return re.search(rf"\b{re.escape(phrase)}\b", norm) is not None


def _near(words: list[str], kw_words: list[str]) -> bool:
    """Todas as palavras do termo dentro de uma janela curta, em qualquer ordem."""
    need = set(kw_words)
    span = len(kw_words) + PROXIMITY
    return any(need <= set(words[i : i + span]) for i in range(len(words)))


def find_matches(text: str, keywords: list[str]) -> list[str]:
    """`keywords` já normalizadas.

    - uma palavra ........ palavra inteira
    - várias palavras .... todas por perto, em qualquer ordem
    - "entre aspas" ...... trecho exato, na ordem digitada
    """
    norm = normalize(text)
    words = re.findall(r"\w+", norm)
    hits = []
    for k in keywords:
        if len(k) > 2 and k[0] == '"' and k[-1] == '"':
            ok = _phrase(norm, k[1:-1].strip())
        else:
            kw_words = re.findall(r"\w+", k)
            ok = _phrase(norm, k) if len(kw_words) <= 1 else _near(words, kw_words)
        if ok:
            hits.append(k)
    return hits

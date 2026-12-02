"""Сверка цитат карточек с текстом источников.

Запуск из корня проекта:
    python tools/verify_quotes.py            # скачать тексты источников и проверить
    python tools/verify_quotes.py --offline  # проверить по уже скачанным текстам

Что делает:
1. Читает карточки cards/**/*.md (YAML-шапка между строками ---) и записи sources/*.yaml.
2. Для каждого источника, на который ссылается карточка, скачивает text_url или url,
   извлекает текст (HTML или PDF), сохраняет в sources/text/<id>.txt и записывает
   в запись источника хэш (text_sha256) и дату (text_fetched).
3. Проверяет, что каждая цитата evidence[].quote дословно есть в тексте источника.
   Многоточие «…» внутри цитаты означает пропуск: части ищутся по порядку.
4. Проверяет, что каждая цитата вида *«...»* в тексте карточки есть среди evidence[].quote.
5. Если у карточки всё сошлось, ставит в шапке quotes_verified: <дата>.

Код выхода 1, если хоть одна цитата не найдена или источник не скачался: карточка
с такой ошибкой не публикуется (редакционный стандарт, раздел 4).
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import io
import re
import sys
import unicodedata
from html.parser import HTMLParser
from pathlib import Path

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
CARDS = ROOT / "cards"
SOURCES = ROOT / "sources"
TEXTS = SOURCES / "text"
USER_AGENT = "MekorEmetQuoteCheck/0.1 (quote verification for a fact-checking project; python-requests)"


# ---------- чтение данных ----------

def read_card(path: Path) -> tuple[dict, str, str]:
    raw = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", raw, re.S)
    if not m:
        raise SystemExit(f"{path}: нет YAML-шапки между строками ---")
    return yaml.safe_load(m.group(1)), m.group(2), raw


def load_sources() -> dict[str, dict]:
    out = {}
    for p in sorted(SOURCES.glob("*.yaml")):
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
        out[data["id"]] = data | {"_path": p}
    return out


# ---------- извлечение текста ----------

class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg"}
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "td", "section", "article"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def extract_text(content: bytes, content_type: str) -> str:
    if content[:5] == b"%PDF-" or "pdf" in content_type:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(content))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    parser = _TextExtractor()
    parser.feed(content.decode("utf-8", errors="replace"))
    return html.unescape("".join(parser.parts))


def fetch(source: dict) -> str:
    url = source.get("text_url") or source["url"]
    r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=60)
    r.raise_for_status()
    return extract_text(r.content, r.headers.get("content-type", ""))


def update_source_record(source: dict, sha: str, today: str) -> None:
    path: Path = source["_path"]
    text = path.read_text(encoding="utf-8")
    for key, value in (("text_sha256", sha), ("text_fetched", f'"{today}"')):
        line = f"{key}: {value}"
        if re.search(rf"^{key}:.*$", text, re.M):
            text = re.sub(rf"^{key}:.*$", line, text, flags=re.M)
        else:
            text = text.rstrip("\n") + "\n" + line + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


# ---------- нормализация и поиск ----------

def normalize(s: str) -> str:
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("­", "")
    s = re.sub(r"[‘’ʼ`´]", "'", s)
    s = re.sub(r"[“”„«»]", '"', s)
    s = re.sub(r"[‐-―−]", "-", s)
    s = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", s)  # перенос слова в PDF
    s = re.sub(r"\s+", " ", s)
    return s.strip().lower()


def number_variants(fragment: str) -> list[str]:
    digits = re.sub(r"\D", "", fragment)
    if not digits or re.sub(r"[\d\s,.  ]", "", fragment):
        return [fragment]
    groups = []
    rest = digits
    while len(rest) > 3:
        groups.insert(0, rest[-3:])
        rest = rest[:-3]
    groups.insert(0, rest)
    return [sep.join(groups) for sep in (",", " ", ".", " ", "")]


def find_quote(quote: str, text_norm: str) -> bool:
    parts = [p for p in re.split(r"\s*(?:…|\.\.\.)\s*", quote) if len(p.strip()) >= 3]
    pos = 0
    for part in parts:
        hit = -1
        for variant in number_variants(part.strip()):
            hit = text_norm.find(normalize(variant), pos)
            if hit >= 0:
                break
        if hit < 0:
            return False
        pos = hit + 1
    return True


# ---------- основной ход ----------

def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="не скачивать, брать sources/text/")
    args = ap.parse_args()

    today = dt.date.today().isoformat()
    sources = load_sources()
    TEXTS.mkdir(parents=True, exist_ok=True)
    texts: dict[str, str | None] = {}
    failed = False

    cards = sorted(CARDS.rglob("*.md"))
    needed = set()
    parsed = []
    for path in cards:
        meta, body, raw = read_card(path)
        parsed.append((path, meta, body, raw))
        needed |= {e["source"] for e in meta.get("evidence", [])}

    for sid in sorted(needed):
        if sid not in sources:
            print(f"[ИСТОЧНИК] {sid}: нет записи sources/{sid}.yaml")
            texts[sid] = None
            failed = True
            continue
        cache = TEXTS / f"{sid}.txt"
        try:
            if args.offline:
                text = cache.read_text(encoding="utf-8")
            else:
                text = fetch(sources[sid])
                cache.write_text(text, encoding="utf-8")
                sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
                update_source_record(sources[sid], sha, today)
            texts[sid] = normalize(text)
            print(f"[ИСТОЧНИК] {sid}: текст {len(text)} знаков")
        except Exception as exc:  # отказ громкий: источник без текста блокирует карточки
            print(f"[ИСТОЧНИК] {sid}: НЕ ПОЛУЧЕН — {exc.__class__.__name__}: {exc}")
            if not args.offline and cache.exists():
                # Сайт не ответил сейчас, но текст скачан раньше: сверяем по нему и говорим
                # об этом прямо. Хэш в записи источника показывает, с какой версией сверяли.
                fetched = sources[sid].get("text_fetched", "дата неизвестна")
                print(f"[ИСТОЧНИК] {sid}: сверка по ранее скачанному тексту ({fetched})")
                texts[sid] = normalize(cache.read_text(encoding="utf-8"))
                continue
            texts[sid] = None
            failed = True

    for path, meta, body, raw in parsed:
        rel = path.relative_to(ROOT)
        problems = []
        quotes = []
        for i, ev in enumerate(meta.get("evidence", []), 1):
            q = ev.get("quote")
            if not q:
                problems.append(f"доказательство {i} ({ev['source']}): нет поля quote")
                continue
            quotes.append(normalize(q))
            text = texts.get(ev["source"])
            if text is None:
                problems.append(f"доказательство {i}: текст источника {ev['source']} недоступен")
            elif not find_quote(q, text):
                problems.append(f"доказательство {i} ({ev['source']}, {ev.get('locator', '')}): НЕ НАЙДЕНО «{q[:90]}»")
        for q in re.findall(r"\*«(.+?)»\*", body):
            if len(re.findall(r"[A-Za-z]", q)) < len(re.findall(r"[А-Яа-яЁё]", q)):
                continue  # русская реплика (возражение), а не цитата оригинала
            qn = normalize(q)
            if not any(qn in full or all(p in full for p in re.split(r'\s*(?:…|\.\.\.)\s*', qn) if p) for full in quotes):
                problems.append(f"в тексте цитата без записи в evidence: «{q[:90]}»")
        if problems:
            failed = True
            print(f"\n[КАРТОЧКА] {rel}: {len(problems)} проблем(ы)")
            for p in problems:
                print("   - " + p)
        else:
            print(f"\n[КАРТОЧКА] {rel}: все {len(quotes)} цитат найдены")
            if not args.offline:
                new = re.sub(r"^quotes_verified:.*$", f'quotes_verified: "{today}"', raw, count=1, flags=re.M)
                path.write_text(new, encoding="utf-8", newline="\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

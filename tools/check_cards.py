"""Автопроверка карточек этапа 0.5 (формат templates/card.md).

Запуск из корня проекта:
    python tools/check_cards.py                 # проверить все карточки content/ru/cards/*.md
    python tools/check_cards.py hannibal        # одну карточку (по slug)
    python tools/check_cards.py --offline       # не ходить в сеть: тексты из sources/text/, ссылки не проверять
    python tools/check_cards.py --archive       # для источников без архивной копии найти или заказать снимок в Wayback Machine
    python tools/check_cards.py --import-yaml id1 id2   # перенести записи sources/<id>.yaml в content/sources/<id>.md

Что проверяет:
1. Служебный блок: ровно поля id, lang, slug, verdict, response, checked, sources; вердикт и тип ответа из шкалы.
2. Разделы и якоря в нужном порядке (у «реплики» — только первые четыре); ответ для комментария —
   не длиннее 400 знаков; в карточке нет слова «миф».
3. Каждый источник из поля sources есть в библиотеке content/sources/ и используется в тексте;
   каждая ссылка src:<id> в тексте есть в поле sources.
4. Каждая цитата «> «…»» дословно есть в тексте своего источника (ссылка src:<id> ниже цитаты).
   У «доказательств» хотя бы одна цитата обязательна, у «реплики» — нет.
5. У каждого источника есть архивная копия; в сетевом режиме — оригинал и архив отвечают.

Код выхода 1, если есть хоть одна ошибка: такая карточка Марку не отправляется.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
import time
import urllib.parse
from pathlib import Path

import requests
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_quotes as vq  # noqa: E402  (извлечение текста, нормализация, поиск цитаты)

ROOT = Path(__file__).resolve().parent.parent
CARDS = ROOT / "content" / "ru" / "cards"
LIB = ROOT / "content" / "sources"
OLD = ROOT / "sources"
TEXTS = OLD / "text"
UA = vq.USER_AGENT

FIELDS = ["id", "lang", "slug", "verdict", "response", "checked", "sources"]
VERDICTS = {"навет", "ложь", "передёргивание", "подмена", "оскорбление", "частично верно",
            "спорно среди исследователей", "невозможно проверить"}
RESPONSES = {"доказательства", "реплика"}
SECTIONS_FULL = ["claim", "verdict", "reply", "comment", "debate", "evidence", "truth", "objections"]
SECTIONS_REPLY = ["claim", "verdict", "reply", "comment"]
TYPE_RU = {"document": "документ", "court": "суд", "investigation": "расследование", "study": "исследование",
           "book": "книга", "museum": "музей", "compendium": "справочник", "media": "СМИ", "statement": "заявление"}


# ---------- чтение ----------

def split_front(path: Path) -> tuple[dict, str]:
    raw = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", raw, re.S)
    if not m:
        raise ValueError(f"{path}: нет служебного блока между строками ---")
    return yaml.safe_load(m.group(1)) or {}, m.group(2)


def load_library() -> dict[str, dict]:
    out = {}
    for p in sorted(LIB.glob("*.md")):
        if p.name.startswith("_"):
            continue
        meta, body = split_front(p)
        out[p.stem] = meta | {"_path": p, "_body": body}
    return out


def strip_comments(body: str) -> str:
    return re.sub(r"<!--.*?-->", "", body, flags=re.S)


def section_text(body: str, anchor: str) -> str:
    m = re.search(rf"^##[^\n]*\{{#{anchor}\}}\s*\n(.*?)(?=^## |\Z)", body, re.S | re.M)
    return m.group(1).strip() if m else ""


def plain(md: str) -> str:
    md = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", md)
    md = re.sub(r"[*_`>#]", "", md)
    return re.sub(r"\s+", " ", md).strip()


def quotes_with_sources(body: str) -> list[tuple[str, str | None, int]]:
    """Цитаты вида «> «…»» и id источника из первой ссылки src: в следующих 6 строках."""
    lines = body.split("\n")
    out = []
    for i, line in enumerate(lines):
        m = re.match(r"^\s*>\s*«(.+)»\s*$", line)
        if not m:
            continue
        sid = None
        for nxt in lines[i + 1:i + 7]:
            s = re.search(r"\(src:([a-z0-9-]+)\)", nxt)
            if s:
                sid = s.group(1)
                break
            if re.match(r"^\s*>\s*«", nxt):
                break
        out.append((m.group(1), sid, i + 1))
    return out


# ---------- тексты источников ----------

def get_text(sid: str, src: dict, offline: bool, today: str) -> str | None:
    cache = TEXTS / f"{sid}.txt"
    if offline:
        return cache.read_text(encoding="utf-8") if cache.exists() else None
    url = src.get("text_url") or src.get("original_url")
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=60)
        r.raise_for_status()
        text = vq.extract_text(r.content, r.headers.get("content-type", ""))
        TEXTS.mkdir(parents=True, exist_ok=True)
        cache.write_text(text, encoding="utf-8")
        set_fields(src["_path"], {"text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                                  "text_fetched": today})
        return text
    except Exception as exc:
        if cache.exists():
            print(f"   ! {sid}: сайт не ответил ({exc.__class__.__name__}); сверяю по сохранённому тексту "
                  f"от {src.get('text_fetched') or 'неизвестной даты'}")
            return cache.read_text(encoding="utf-8")
        return None


def set_fields(path: Path, values: dict) -> None:
    raw = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    head, sep, rest = raw[4:].partition("\n---\n")
    for k, v in values.items():
        line = f"{k}: {json.dumps(v, ensure_ascii=False) if isinstance(v, str) else v}"
        if re.search(rf"^{k}:.*$", head, re.M):
            head = re.sub(rf"^{k}:.*$", lambda _: line, head, count=1, flags=re.M)
        else:
            head += "\n" + line
    path.write_text("---\n" + head + "\n---\n" + rest, encoding="utf-8", newline="\n")


def alive(url: str) -> str | None:
    """Отвечает ли адрес. Wayback Machine при частых запросах рвёт соединение — поэтому три попытки с паузой."""
    err = None
    for attempt in range(3):
        err = _alive_once(url)
        if err is None or not err.startswith(("ConnectionError", "ReadTimeout", "код 5")):
            return err
        time.sleep(10 * (attempt + 1))
    return err


def _alive_once(url: str) -> str | None:
    try:
        r = requests.head(url, headers={"User-Agent": UA}, timeout=30, allow_redirects=True)
        if r.status_code in (403, 405, 501) or r.status_code >= 500:
            r = requests.get(url, headers={"User-Agent": UA}, timeout=60, stream=True)
        return None if r.status_code < 400 else f"код {r.status_code}"
    except Exception as exc:
        return exc.__class__.__name__


# ---------- архив ----------

def wayback_snapshot(url: str) -> str | None:
    api = "https://archive.org/wayback/available?url=" + urllib.parse.quote(url, safe="")
    try:
        data = requests.get(api, headers={"User-Agent": UA}, timeout=30).json()
        snap = data.get("archived_snapshots", {}).get("closest")
        return snap["url"].replace("http://", "https://", 1) if snap and snap.get("available") else None
    except Exception:
        return None


def wayback_save(url: str) -> str | None:
    try:
        r = requests.get("https://web.archive.org/save/" + url, headers={"User-Agent": UA}, timeout=180)
        loc = r.headers.get("Content-Location") or ""
        if loc.startswith("/web/"):
            return "https://web.archive.org" + loc
        if "/web/" in r.url:
            return r.url
    except Exception:
        pass
    time.sleep(10)
    return wayback_snapshot(url)


def archive_sources(lib: dict[str, dict], ids: list[str]) -> int:
    missing = 0
    for sid in ids:
        src = lib.get(sid)
        if not src or src.get("archive"):
            continue
        url = src.get("original_url")
        snap = wayback_snapshot(url) or wayback_save(url)
        if snap:
            meta, body = split_front(src["_path"])
            meta["archive"] = [snap]
            src["_path"].write_text("---\n" + yaml.safe_dump(meta, allow_unicode=True, sort_keys=False, width=1000)
                                    + "---\n" + body, encoding="utf-8", newline="\n")
            print(f"[АРХИВ] {sid}: {snap}")
        else:
            missing += 1
            print(f"[АРХИВ] {sid}: снимок не получен — сохраните вручную через https://archive.today")
    return missing


# ---------- перенос из старой библиотеки ----------

def import_yaml(ids: list[str]) -> None:
    LIB.mkdir(parents=True, exist_ok=True)
    for sid in ids:
        y = yaml.safe_load((OLD / f"{sid}.yaml").read_text(encoding="utf-8"))
        dest = LIB / f"{sid}.md"
        if dest.exists():
            print(f"[ПЕРЕНОС] {sid}: уже есть, пропускаю")
            continue
        archive = [v for k, v in y.items() if k.startswith("archive") and isinstance(v, str)]
        if isinstance(y.get("archive"), dict):
            archive += list(y["archive"].values())
        meta = {
            "title": y.get("title_ru") or y.get("title"),
            "title_original": y.get("title"),
            "type": TYPE_RU.get(y.get("type"), y.get("type")),
            "author": y.get("author"),
            "issued": str(y.get("date", "")),
            "language": y.get("language"),
            "original_url": y.get("url"),
            "archive": archive,
            "file": "",
            "license": y.get("license", ""),
            "strength": y.get("strength"),
            "other_side": bool(y.get("other_side")),
            "text_url": y.get("text_url", ""),
            "text_sha256": y.get("text_sha256", ""),
            "text_fetched": str(y.get("text_fetched", "")),
        }
        body = (y.get("summary_ru") or "").strip()
        if y.get("criticism"):
            body += "\n\n**Ограничения и критика.** " + str(y["criticism"]).strip()
        dest.write_text("---\n" + yaml.safe_dump(meta, allow_unicode=True, sort_keys=False, width=1000)
                        + "---\n\n" + body + "\n", encoding="utf-8", newline="\n")
        print(f"[ПЕРЕНОС] {sid} → {dest.relative_to(ROOT)}")


# ---------- проверка ----------

def check_card(path: Path, lib: dict, texts: dict, offline: bool, today: str) -> list[str]:
    errs: list[str] = []
    meta, body = split_front(path)
    body = strip_comments(body)
    keys = list(meta.keys())
    if keys != FIELDS:
        errs.append(f"поля служебного блока {keys}, нужно ровно {FIELDS}")
    if str(meta.get("verdict", "")).lower() not in VERDICTS:
        errs.append(f"вердикт «{meta.get('verdict')}» не из шкалы")
    if not re.fullmatch(r"\d{4}", str(meta.get("id", ""))):
        errs.append("id — не 4 цифры в кавычках")
    if meta.get("slug") != path.stem:
        errs.append(f"slug «{meta.get('slug')}» не совпадает с именем файла «{path.stem}»")
    response = str(meta.get("response", ""))
    if response not in RESPONSES:
        errs.append(f"тип ответа «{response}» не из списка {sorted(RESPONSES)}")
    full = response != "реплика"
    need = SECTIONS_FULL if full else SECTIONS_REPLY
    found = re.findall(r"\{#([a-z0-9-]+)\}", body)
    order = [a for a in found if a in SECTIONS_FULL]
    if order != need:
        errs.append(f"разделы/якоря {order}, нужно {need}")
    if not plain(section_text(body, "reply")):
        errs.append("пустой раздел «Короткая реплика»")
    if re.search(r"(?<![а-яё])миф", body, re.I):
        errs.append("в тексте есть слово «миф» — пишем «утверждение»")
    comment = plain(section_text(body, "comment"))
    if len(comment) > 400:
        errs.append(f"ответ для комментария {len(comment)} знаков (> 400)")
    verdict_line = plain(section_text(body, "verdict"))
    if not verdict_line.lower().startswith(str(meta.get("verdict", "")).lower()):
        errs.append("раздел «Вердикт» не начинается со слова вердикта из поля verdict")
    if full and not section_text(body, "truth"):
        errs.append("пустой раздел «Что в утверждении правда или спорно»")
    if full and len(re.findall(r"\{#objection-", body)) < 2:
        errs.append("меньше двух возражений")

    listed = [str(s) for s in meta.get("sources") or []]
    used = sorted(set(re.findall(r"\(src:([a-z0-9-]+)\)", body)))
    for sid in listed:
        if sid not in lib:
            errs.append(f"источника {sid} нет в content/sources/")
        elif sid not in used:
            errs.append(f"источник {sid} в поле sources, но в тексте на него нет ссылки")
    for sid in used:
        if sid not in listed:
            errs.append(f"ссылка src:{sid} в тексте, но источника нет в поле sources")

    quotes = quotes_with_sources(body)
    if full and not quotes:
        errs.append("нет ни одной цитаты")
    for q, sid, line in quotes:
        if len(q.split()) < 5:
            errs.append(f"стр. {line}: цитата короче 5 слов «{q}»")
        if not sid:
            errs.append(f"стр. {line}: у цитаты нет ссылки src: в следующих строках")
            continue
        if sid not in lib:
            continue
        if sid not in texts:
            t = get_text(sid, lib[sid], offline, today)
            texts[sid] = vq.normalize(t) if t else None
        if texts[sid] is None:
            errs.append(f"стр. {line}: текст источника {sid} недоступен — цитату не сверить")
        elif not vq.find_quote(q, texts[sid]):
            errs.append(f"стр. {line}: НЕ НАЙДЕНА в {sid}: «{q[:100]}»")

    for sid in listed:
        src = lib.get(sid)
        if not src:
            continue
        arch = [a for a in (src.get("archive") or []) if a]
        if not arch:
            errs.append(f"у источника {sid} нет архивной копии (запустите с --archive)")
        if not offline:
            bad = alive(src.get("original_url", ""))
            if bad and not arch:
                errs.append(f"источник {sid}: оригинал не открывается ({bad}) и архива нет — использовать нельзя")
            elif bad:
                print(f"   ! {sid}: оригинал не открывается ({bad}), есть архив")
            for a in arch:
                bad_a = alive(a)
                if bad_a:
                    errs.append(f"источник {sid}: архивная копия не открывается ({bad_a}): {a}")
    return errs


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("slugs", nargs="*")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--archive", action="store_true")
    ap.add_argument("--import-yaml", nargs="+", metavar="ID")
    a = ap.parse_args()
    if a.import_yaml:
        import_yaml(a.import_yaml)
        return 0

    today = dt.date.today().isoformat()
    lib = load_library()
    cards = [p for p in sorted(CARDS.glob("*.md")) if not p.name.startswith("_")]
    if a.slugs:
        cards = [p for p in cards if p.stem in a.slugs]
    if a.archive:
        ids = sorted({str(s) for p in cards for s in (split_front(p)[0].get("sources") or [])})
        archive_sources(lib, ids)
        lib = load_library()

    texts: dict = {}
    failed = False
    for p in cards:
        errs = check_card(p, lib, texts, a.offline, today)
        rel = p.relative_to(ROOT)
        if errs:
            failed = True
            print(f"\n[КАРТОЧКА] {rel}: ошибок {len(errs)}")
            for e in errs:
                print("   - " + e)
        else:
            n = len(quotes_with_sources(strip_comments(split_front(p)[1])))
            print(f"\n[КАРТОЧКА] {rel}: в порядке, цитат сверено: {n}")
    if not cards:
        print("Карточек нет.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

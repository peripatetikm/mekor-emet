"""Скачать текст источника и записать его хэш.

Запуск из корня проекта:
    python tools/fetch_source.py <id> [<id> ...]

Берёт запись sources/<id>.yaml, скачивает text_url или url, извлекает текст
(HTML или PDF), сохраняет в sources/text/<id>.txt и записывает в запись
text_sha256 и text_fetched. Нужен исследователю конвейера: автор карточки
пишет только по сохранённым текстам.

Отказ громкий: если источник не скачался, скрипт пишет причину и возвращает код 1.
Обходить отказ сайта (подменять User-Agent и т. п.) нельзя — такой источник
сохраняет человек вручную или он не используется.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_quotes as vq  # noqa: E402


def main(ids: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if not ids:
        print(__doc__)
        return 2
    vq.TEXTS.mkdir(parents=True, exist_ok=True)
    today = dt.date.today().isoformat()
    failed = False
    for sid in ids:
        path = vq.SOURCES / f"{sid}.yaml"
        if not path.exists():
            print(f"{sid}: нет записи {path}")
            failed = True
            continue
        source = yaml.safe_load(path.read_text(encoding="utf-8")) | {"_path": path}
        try:
            text = vq.fetch(source)
        except Exception as exc:
            print(f"{sid}: НЕ ПОЛУЧЕН — {exc.__class__.__name__}: {exc}")
            failed = True
            continue
        if len(text.strip()) < 500:
            print(f"{sid}: текст подозрительно короткий ({len(text)} знаков) — проверьте вручную")
            failed = True
        (vq.TEXTS / f"{sid}.txt").write_text(text, encoding="utf-8")
        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        vq.update_source_record(source, sha, today)
        print(f"{sid}: сохранено {len(text)} знаков, sha256 {sha[:12]}…")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

#!/usr/bin/env python3
"""Build the personal MyCensorData catalog locally with Python 3.9+."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unicodedata
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent
EXTENSIONS = {"mp3", "m4a", "aac", "wav", "caf", "aif", "aiff", "flac"}
MAX_ITEM = 24 * 1024 * 1024
MAX_TRACKS = 10_000
MAX_JSON = 4_000_000
ID = re.compile(r"[1-9][0-9]{0,19}")
LFS_PREFIX = b"version https://git-lfs.github.com/spec/"


def describe(name):
    """Parse 123.ext, Artist - Title.ext or 123__Artist - Title.ext."""
    stem, _, ext = name.rpartition(".")
    if not stem or stem.startswith(".") or ext.lower() not in EXTENSIONS:
        raise ValueError(f"{name!r} — неподдерживаемый тип файла")
    if (any(ch in name for ch in "%#?:/\\") or stem.strip() != stem
            or any(unicodedata.category(ch) in {"Cc", "Cs"} for ch in name)):
        raise ValueError(f"{name!r} — проверь символы и пробелы по краям имени")
    if ID.fullmatch(stem):
        return {"id": stem}
    record = {}
    if "__" in stem:
        prefix, _, stem = stem.partition("__")
        if not ID.fullmatch(prefix) or "__" in stem:
            raise ValueError(f"{name!r} — до __ ожидается числовой ID")
        record["id"] = prefix
    artist, sep, title = stem.partition(" - ")
    if not sep or not artist.strip() or not title.strip():
        raise ValueError(f"{name!r} — ожидается ID или «Исполнитель - Название»")
    record.update(artist=artist.strip(), title=title.strip())
    return record


def revision(path):
    if not 0 < path.stat().st_size <= MAX_ITEM:
        raise ValueError(f"{path.name!r} — файл пуст или превышает 24 МиБ")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        first = stream.read(1024)
        if first.startswith(LFS_PREFIX):
            raise ValueError(f"{path.name!r} — указатель Git LFS вместо аудио")
        digest.update(first)
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def key(text):
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def catalog(root):
    folder = root / "tracks"
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("Нужна обычная папка tracks рядом со скриптом")
    rows, ids, names = [], {}, {}
    for path in sorted(folder.iterdir(), key=lambda p: p.name):
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"{path.name!r} — вложенные папки и ссылки запрещены")
        if path.name in (".gitkeep", ".DS_Store"):
            continue
        if len(rows) >= MAX_TRACKS:
            raise ValueError("В библиотеке больше 10 000 треков")
        name = unicodedata.normalize("NFC", path.name) if sys.platform == "darwin" else path.name
        row = describe(name)
        if "id" in row:
            already = ids.setdefault(row["id"], path.name)
            if already != path.name:
                raise ValueError(f"Повтор ID в {already!r} и {path.name!r}")
        if "artist" in row:
            tag = (key(row["artist"]), key(row["title"]))
            already = names.setdefault(tag, path.name)
            if already != path.name:
                raise ValueError(f"Повтор исполнителя и названия в {already!r} и {path.name!r}")
        row.update(file="tracks/" + name, revision=revision(path))
        rows.append(row)
    return rows


def encode(data, name):
    raw = (json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    if len(raw) > MAX_JSON:
        raise ValueError(f"{name} превышает 4 000 000 байт")
    return raw


def personal(rows, repository):
    base = ""
    if repository:
        if (not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}/[a-zA-Z0-9_.-]{1,100}", repository)
                or repository.split("/")[-1] in (".", "..")):
            raise ValueError("GITHUB_REPOSITORY ожидается в формате OWNER/REPO")
        base = f"https://raw.githubusercontent.com/{repository}/refs/heads/main/"
    metadata, assets, named = {}, {}, []
    for row in rows:
        number = row.get("id")
        if not number:
            named.append(row)
            continue
        metadata[number] = {}
        if "title" in row:
            metadata[number] = {"title": row["title"], "artists": [{"name": row["artist"]}]}
        file = row["file"]
        assets[number] = {"url": base + quote(file, safe="/"), "file": file, "v": row["revision"]}
    storage = {"tracks": assets, "trackIds": []}
    if base and assets:
        storage["urlTemplate"] = base + "tracks/%%.mp3"
    return {"libraryVersion": 1, "sources": [{"tracks": metadata, "tracksStorages": [storage]}],
            "namedTracks": named}


def cell(text):
    return "".join(ch if ch.isalnum() or ch in " .-" else f"&#{ord(ch)};" for ch in text)


def table(rows):
    parts = ["# Треки", "", f"Записей в библиотеке — {len(rows)}.", "",
             "| ID | Исполнитель | Название | Файл |", "| --- | --- | --- | --- |"]
    for row in rows:
        values = [cell(row.get(k, "—")) for k in ("id", "artist", "title", "file")]
        parts.append("| " + " | ".join(values) + " |")
    if not rows:
        parts.append("| — | — | Библиотека пуста | — |")
    return ("\n".join(parts) + "\n").encode()


def generate(root, check=False, repository=""):
    """Validate all inputs and stage all content before replacing any outputs."""
    rows = catalog(root)
    results = {
        "list_v2.json": encode(personal(rows, repository), "list_v2.json"),
        "library.json": encode({"version": 1, "tracks": rows}, "library.json"),
        "TRACKS.md": table(rows),
    }
    staged = {}
    try:
        for name, raw in results.items():
            target = root / name
            if target.is_symlink() or (target.exists() and not target.is_file()):
                raise ValueError(f"{name} должен быть обычным файлом")
            if target.exists() and target.read_bytes() == raw:
                continue
            if check:
                raise ValueError(f"{name} устарел. Запусти python3 build_library.py")
            with tempfile.NamedTemporaryFile(dir=root, delete=False) as out:
                staged[target] = Path(out.name)
                out.write(raw)
            staged[target].chmod(0o644)
        for target, tmp in staged.items():
            os.replace(tmp, target)
    finally:
        for tmp in staged.values():
            tmp.unlink(missing_ok=True)
    return len(rows)


def main():
    parser = argparse.ArgumentParser(description="Собрать MyCensorData из файлов в tracks")
    parser.add_argument("--check", action="store_true", help="проверить без записи")
    args = parser.parse_args()
    try:
        count = generate(ROOT, args.check, os.environ.get("GITHUB_REPOSITORY", ""))
    except (OSError, ValueError) as error:
        print(f"Ошибка. {error}", file=sys.stderr)
        return 1
    print(f"Каталог готов. Записей — {count}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

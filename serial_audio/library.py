"""Paths and record I/O for the library.

library/<slug>/serial.yaml            the serial: title, short title, source, narration, casting policy
library/<slug>/bible/characters.yaml  id -> character record (grows chapter by chapter)
library/<slug>/bible/pronunciations.yaml
library/<slug>/chapters/0001/text.md  cleaned chapter text, immutable once ingested
library/<slug>/chapters/0001/chapter.yaml
library/<slug>/chapters/0001/author_notes.md  (web serials) the author's notes, kept out of the narration
library/<slug>/source_index.yaml      (web serials) the chapter index as last fetched from the site
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import unicodedata
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
LIBRARY = ROOT / "library"
PROMPTS = ROOT / "prompts"
SCHEMAS = ROOT / "schemas"
SHORT_TITLE_MAX = 60


def now_iso() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return text or "untitled"


def serial_dir(slug: str) -> Path:
    return LIBRARY / slug


def chapter_dir(slug: str, number: int) -> Path:
    return serial_dir(slug) / "chapters" / f"{number:04d}"


def load_yaml(path: Path, default=None):
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return default if data is None else data


def save_yaml(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        yaml.safe_dump(data, fh, allow_unicode=True, sort_keys=False, width=100)


def replace_yaml(path: Path, data) -> None:
    """Saves data as YAML at path. At every moment path holds the old file whole or the new one whole."""
    tmp = path.with_name(path.name + ".part")
    save_yaml(tmp, data)
    os.replace(tmp, path)


def load_json(path: Path):
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def load_serial(slug: str) -> dict:
    data = load_yaml(serial_dir(slug) / "serial.yaml")
    if data is None:
        raise FileNotFoundError(f"no serial '{slug}' in {LIBRARY}")
    return data


def save_serial(slug: str, data: dict) -> None:
    save_yaml(serial_dir(slug) / "serial.yaml", data)


def file_safe(text: str) -> str:
    """text as a file or a folder can be named on a phone, on Windows and on a Mac. It can be empty."""
    return re.sub(r"\s+", " ", re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", text)).strip(" .")


def display_title(serial: dict, slug: str = "") -> str:
    """The name a serial goes by where the app shows it and in the names of its downloads.

    serial: the serial.yaml record.
    slug: the serial's slug.
    Returns its short title, else its title, else slug.
    """
    return str(serial.get("short_title") or serial.get("title") or slug)


def check_short_title(slug: str, text: str) -> str:
    """The short title as serial.yaml keeps it, with each run of whitespace as one space.

    slug: the serial it is for.
    text: the short title as it was typed.
    Raises ValueError when it has no letter or digit, has a control character, has more than SHORT_TITLE_MAX
    characters, or gives the folder name that another serial's short title or title gives.
    """
    text = re.sub(r"\s+", " ", str(text)).strip()
    if not any(c.isalnum() for c in text):
        raise ValueError("a short title needs a letter or a digit")
    if any(unicodedata.category(c).startswith("C") for c in text):
        raise ValueError("a short title can't have a control character")
    if len(text) > SHORT_TITLE_MAX:
        raise ValueError(f"a short title has at most {SHORT_TITLE_MAX} characters")
    mine = file_safe(text).casefold()
    for folder in sorted(LIBRARY.iterdir()) if LIBRARY.is_dir() else []:
        try:
            other = load_yaml(folder / "serial.yaml") if folder.name != slug else None
        except (OSError, ValueError, yaml.YAMLError):
            continue
        if not isinstance(other, dict):
            continue
        goes_by = display_title(other, folder.name)
        # a device can still have the folder of a title that its serial no longer goes by
        for name in (goes_by, str(other.get("title") or "")):
            theirs = file_safe(name) or folder.name
            if theirs.casefold() != mine:
                continue
            if name == goes_by and name.casefold() == text.casefold():
                raise ValueError(f"the serial {folder.name} goes by {name!r} already")
            raise ValueError(f"the serial {folder.name} is saved in the folder {theirs!r} on a device, and this "
                             f"short title gives the same folder")
    return text


def set_short_title(slug: str, text: str | None) -> str | None:
    """Sets or removes the short title of a serial, which display_title() answers with in place of its title.

    slug: the serial.
    text: the short title, or None to remove it.
    Returns the short title the serial has now, or None. Leaves serial.yaml as it was when nothing changes. A
    reader of serial.yaml gets the old record or the new one whole.
    Raises ValueError on a short title that check_short_title() refuses, and FileNotFoundError when the serial
    does not exist.
    """
    serial = load_serial(slug)
    text = None if text is None else check_short_title(slug, text)
    if serial.get("short_title") == text:
        return text
    if text is None:
        del serial["short_title"]
    else:
        serial["short_title"] = text
    replace_yaml(serial_dir(slug) / "serial.yaml", serial)
    return text


def load_chapter(slug: str, number: int) -> tuple[dict, str]:
    folder = chapter_dir(slug, number)
    meta = load_yaml(folder / "chapter.yaml")
    if meta is None:
        raise FileNotFoundError(f"no chapter {number} for '{slug}'")
    text = (folder / "text.md").read_text(encoding="utf-8")
    return meta, text


def save_chapter_meta(slug: str, number: int, meta: dict) -> None:
    save_yaml(chapter_dir(slug, number) / "chapter.yaml", meta)


def list_chapters(slug: str) -> list[int]:
    folder = serial_dir(slug) / "chapters"
    if not folder.exists():
        return []
    return sorted(int(p.name) for p in folder.iterdir() if p.is_dir() and p.name.isdigit())


def load_bible(slug: str) -> dict:
    bible = serial_dir(slug) / "bible"
    return {
        "characters": load_yaml(bible / "characters.yaml", {}) or {},
        "pronunciations": load_yaml(bible / "pronunciations.yaml", {}) or {},
    }


def save_bible(slug: str, bible: dict) -> None:
    folder = serial_dir(slug) / "bible"
    save_yaml(folder / "characters.yaml", bible["characters"])
    save_yaml(folder / "pronunciations.yaml", bible["pronunciations"])

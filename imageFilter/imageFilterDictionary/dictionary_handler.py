"""Reuse existing image decisions and append new ones to the same URL dictionary."""
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from config.settings import IMAGE_FILTER_DICTIONARY_PATH
from imageFilter.gpt_filter import POLICY_VERSION


_CACHE_LABELS = {
    "문자있음": "중복-문자있음",
    "문자없음": "중복-문자없음",
    "모호·통과": "중복-모호·통과",
}


@contextmanager
def _locked(path):
    # Keep the lock inode stable while the JSON itself is atomically replaced.
    with open(str(path) + ".lock", "a+b") as handle:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)


def _read_entries(path):
    try:
        with path.open(encoding="utf-8") as source:
            entries = json.load(source)
    except FileNotFoundError:
        return {}
    if not isinstance(entries, dict):
        raise ValueError(f"이미지 판정 사전 형식 오류: {path}")
    return entries


def _label_for(entries, url):
    key = url if url in entries else url.strip()
    if key not in entries:
        return "새로운이미지"
    row = entries[key]
    status = row.get("filtered_status") if isinstance(row, dict) else None
    if not isinstance(status, str) or status not in _CACHE_LABELS:
        raise ValueError(f"이미지 판정 사전의 filtered_status를 확인하세요: {key}")
    return _CACHE_LABELS[status]


def load_dictionary(url_list):
    path = Path(IMAGE_FILTER_DICTIONARY_PATH)
    if not path.exists():
        return [("새로운이미지", url) for url in url_list]
    with _locked(path):
        entries = _read_entries(path)
    return [(_label_for(entries, url), url) for url in url_list]


def save_image_filter_dictionary(filtered_urls, no_text_urls, ambiguous_urls=()):
    """Publish successful classifications together, preserving other writers' entries."""
    updates = {}
    for seller, url, text in filtered_urls:
        row = {"product_code": str(seller), "filtered_status": "문자있음", "policy_version": POLICY_VERSION}
        if text:
            row["filtered_text"] = text
        updates.setdefault(url, row)
    for status, items in (("문자없음", no_text_urls), ("모호·통과", ambiguous_urls)):
        for seller, url in items:
            updates.setdefault(url, {
                "product_code": str(seller), "filtered_status": status, "policy_version": POLICY_VERSION,
            })
    if not updates:
        return

    path = Path(IMAGE_FILTER_DICTIONARY_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _locked(path):
        entries = _read_entries(path)
        changed = False
        for url, row in updates.items():
            if url not in entries and url.strip() not in entries:
                entries[url.strip()] = row
                changed = True
        if not changed:
            return

        temporary = tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=path.name + ".", suffix=".tmp", delete=False
        )
        try:
            with temporary:
                json.dump(entries, temporary, ensure_ascii=False, indent=2, allow_nan=False)
                temporary.flush()
                os.fsync(temporary.fileno())
            os.replace(temporary.name, path)
        finally:
            Path(temporary.name).unlink(missing_ok=True)

"""Reuse existing image decisions and append new ones to the same URL dictionary."""
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from config.settings import IMAGE_FILTER_DICTIONARY_PATH
from imageFilter.gpt_filter import POLICY_VERSION, completed_exact_decisions, completed_protocol_decisions
from imageFilter.image_identity import alternate_image_url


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


def _cached_label(row):
    status = row.get("filtered_status") if isinstance(row, dict) else None
    return _CACHE_LABELS.get(status) if isinstance(status, str) else None


def _existing_key(entries, url, seller_code):
    key = url if url in entries else url.strip()
    if key in entries:
        return key
    alternate = alternate_image_url(key, seller_code)
    row = entries.get(alternate)
    if alternate and _cached_label(row):
        stored_code = row.get("product_code")
        if stored_code is not None and str(stored_code) == str(seller_code):
            return alternate
    return None


def load_dictionary(url_list, seller_codes=None):
    path = Path(IMAGE_FILTER_DICTIONARY_PATH)
    entries = {}
    if path.exists():
        with _locked(path):
            entries = _read_entries(path)
    pairs = ((url, None) for url in url_list) if seller_codes is None else zip(url_list, seller_codes, strict=True)
    result = []
    checkpoint_positions = {}
    for url, seller_code in pairs:
        key = _existing_key(entries, url, seller_code)
        label = "새로운이미지"
        if key is not None:
            label = _cached_label(entries[key])
            if label is None:
                raise ValueError(f"이미지 판정 사전의 filtered_status를 확인하세요: {key}")
        if seller_codes is not None and key not in (url, url.strip()):
            checkpoint_positions.setdefault(url.strip(), []).append((len(result), seller_code))
        result.append((label, url))

    # Resolve completed exact inspections before reporting how many images still need GPT.
    if not checkpoint_positions:
        return result
    completed = completed_exact_decisions(list(checkpoint_positions))
    protocol_positions = {}
    for url, items in checkpoint_positions.items():
        decision = completed.get(url)
        for position, seller_code in items:
            label, original_url = result[position]
            if decision in _CACHE_LABELS:
                result[position] = ("재개-" + decision, original_url)
            elif label == "새로운이미지" and alternate_image_url(url, seller_code) is not None:
                protocol_positions.setdefault((url, str(seller_code)), []).append(position)

    if protocol_positions:
        for pair, decision in completed_protocol_decisions(list(protocol_positions)).items():
            if decision in _CACHE_LABELS:
                for position in protocol_positions.get(pair, ()):
                    result[position] = ("재개-" + decision, result[position][1])
    return result


def save_image_filter_dictionary(filtered_urls, no_text_urls, ambiguous_urls=(), resumed_urls=()):
    """Publish successful classifications together, preserving other writers' entries."""
    updates = []
    for seller, url, text in filtered_urls:
        row = {"product_code": seller, "filtered_status": "문자있음", "policy_version": POLICY_VERSION}
        if text:
            row["filtered_text"] = text
        updates.append((url, row))
    for status, items in (("문자없음", no_text_urls), ("모호·통과", ambiguous_urls)):
        for seller, url in items:
            updates.append((url, {
                "product_code": seller, "filtered_status": status, "policy_version": POLICY_VERSION,
            }))
    if not updates:
        return
    resumed = {url.strip() for url in resumed_urls}

    path = Path(IMAGE_FILTER_DICTIONARY_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _locked(path):
        entries = _read_entries(path)
        changed = False
        for url, row in updates:
            # Resumed decisions belong to the exact URL, even when an alias is already known.
            alias_seller = None if url.strip() in resumed else row["product_code"]
            if _existing_key(entries, url, alias_seller) is None:
                if row["product_code"] is not None:
                    row["product_code"] = str(row["product_code"])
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

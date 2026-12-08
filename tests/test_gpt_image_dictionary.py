import json
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from imageFilter.imageFilterDictionary import dictionary_handler as dictionary


class GptDictionaryTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.current = self.folder / "images.json"
        self.enterContext(patch.object(dictionary, "IMAGE_FILTER_DICTIONARY_PATH", str(self.current)))

    def test_reuse_google_rows_and_append_only_new_verdicts_to_the_same_file(self):
        old_rows = {
            "old-clean": {"product_code": "one", "filtered_status": "문자없음"},
            "old-text": {"product_code": "two", "filtered_status": "문자있음", "filtered_text": ["배너"], "기타": {"v": 1}},
        }
        self.current.write_text(json.dumps(old_rows, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(dictionary.load_dictionary(["old-clean", "old-text", "a", "b", "c"]), [
            ("중복-문자없음", "old-clean"), ("중복-문자있음", "old-text"), ("새로운이미지", "a"),
            ("새로운이미지", "b"), ("새로운이미지", "c"),
        ])

        dictionary.save_image_filter_dictionary([("sample", "a", "상품명")], [("sample", "b")], [("sample", "c")])
        dictionary.save_image_filter_dictionary([("new", "old-clean", "다른 판정")], [("new", "old-text")])
        self.assertEqual(dictionary.load_dictionary(["a", "b", "c", "c", "d"]), [
            ("중복-문자있음", "a"), ("중복-문자없음", "b"), ("중복-모호·통과", "c"),
            ("중복-모호·통과", "c"), ("새로운이미지", "d"),
        ])
        entries = json.loads(self.current.read_text(encoding="utf-8"))
        self.assertEqual(entries["a"]["filtered_text"], "상품명")
        self.assertEqual(entries["c"]["filtered_status"], "모호·통과")
        for key in ("a", "b", "c"):
            self.assertEqual(entries[key]["policy_version"], dictionary.POLICY_VERSION)
        self.assertEqual({key: entries[key] for key in old_rows}, old_rows)
        self.assertEqual(list(self.folder.glob("*.json")), [self.current])

    def test_unknown_existing_status_is_reported_and_never_reclassified_or_overwritten(self):
        unknown = {"filtered_status": "확인", "원본필드": ["보존"]}
        self.current.write_text(json.dumps({"old": unknown}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "filtered_status"):
            dictionary.load_dictionary(["old"])
        dictionary.save_image_filter_dictionary([], [("sample", "old"), ("sample", "new")])
        entries = json.loads(self.current.read_text(encoding="utf-8"))
        self.assertEqual(entries["old"], unknown)
        self.assertEqual(dictionary.load_dictionary(["new"]), [("중복-문자없음", "new")])

    def test_corrupt_cache_and_publication_failure_preserve_last_file(self):
        self.current.write_text("{", encoding="utf-8")
        with self.assertRaises(json.JSONDecodeError):
            dictionary.save_image_filter_dictionary([], [("s", "new")])
        self.assertEqual(self.current.read_text(encoding="utf-8"), "{")

        self.current.write_text("{}", encoding="utf-8")
        with patch.object(dictionary.os, "replace", side_effect=OSError("write failed")):
            with self.assertRaisesRegex(OSError, "write failed"):
                dictionary.save_image_filter_dictionary([], [("s", "new")])
        self.assertEqual(self.current.read_text(encoding="utf-8"), "{}")
        self.assertEqual(list(self.folder.glob("*.tmp")), [])

    def test_overlapping_saves_merge_and_existing_evidence_is_preserved(self):
        barrier = Barrier(2)
        read = dictionary._read_entries

        def slow_read(path):
            rows = read(path)
            time.sleep(0.05)
            return rows

        def save_one(url):
            barrier.wait(timeout=5)
            dictionary.save_image_filter_dictionary([("s", url, "처음 확인한 문구")], [])

        with patch.object(dictionary, "_read_entries", side_effect=slow_read), ThreadPoolExecutor(2) as pool:
            list(pool.map(save_one, ["first", "second"]))
        dictionary.save_image_filter_dictionary([("s", "first", "중복-문자있음")], [])
        rows = json.loads(self.current.read_text(encoding="utf-8"))
        self.assertEqual(set(rows), {"first", "second"})
        self.assertEqual(rows["first"]["filtered_text"], "처음 확인한 문구")


if __name__ == "__main__":
    unittest.main()

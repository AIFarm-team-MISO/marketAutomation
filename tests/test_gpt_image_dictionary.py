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
        self.completed = self.enterContext(patch.object(dictionary, "completed_exact_decisions", return_value={}))
        self.protocol = self.enterContext(patch.object(dictionary, "completed_protocol_decisions", return_value={}))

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

    def test_all_suppliers_reuse_both_scheme_directions_without_copying_keys(self):
        for seller, host in (("PRB_34567", "ai.esmplus.com"), ("PRB_34567", "gi.esmplus.com"),
                             ("ZEN_34567", "gi.esmplus.com"), ("SNW_123", "shop.example.com"),
                             ("B2B_123", "cdn.example.net:8443"), (123, "example.org")):
            for old_scheme, new_scheme in (("http", "https"), ("https", "http")):
                with self.subTest(seller=seller, host=host, old_scheme=old_scheme):
                    path = f"{host}/products/synthetic.jpg?size=100"
                    old, new = f"{old_scheme}://{path}", f"{new_scheme}://{path}"
                    record = {"product_code": str(seller), "filtered_status": "모호·통과", "메모": ["보존"]}
                    before = json.dumps({old: record}, ensure_ascii=False).encode()
                    self.current.write_bytes(before)
                    self.assertEqual(dictionary.load_dictionary([new]), [("새로운이미지", new)])
                    result = dictionary.load_dictionary(iter([new]), iter([seller]))
                    self.assertEqual(result, [("중복-모호·통과", new)])
                    dictionary.save_image_filter_dictionary([(seller, new, "중복")], [])
                    self.assertEqual(self.current.read_bytes(), before)

    def test_exact_key_wins_over_alias_even_when_decisions_conflict(self):
        old = "http://gi.esmplus.com/parabro/synthetic.jpg"
        new = "https://gi.esmplus.com/parabro/synthetic.jpg"
        seller = "PRB_34567"
        records = {old: {"product_code": seller, "filtered_status": "문자있음"},
                   new: {"product_code": "다른상품", "filtered_status": "문자없음"}}
        self.current.write_text(json.dumps(records), encoding="utf-8")
        self.assertEqual(dictionary.load_dictionary([new], [seller]), [("중복-문자없음", new)])
        records[new]["filtered_status"] = "확인"
        self.current.write_text(json.dumps(records), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "filtered_status"):
            dictionary.load_dictionary([new], [seller])

    def test_unrelated_or_invalid_twins_do_not_suppress_new_verdict(self):
        for record, seller, host in [
            ({"product_code": "PRB_777", "filtered_status": "문자있음"}, "PRB_34567", "gi.esmplus.com"),
            ({"filtered_status": "문자없음"}, "PRB_34567", "ai.esmplus.com"),
            ({"product_code": "PRB_34567", "filtered_status": ["오류"]}, "PRB_34567", "gi.esmplus.com"),
            ({"product_code": None, "filtered_status": "문자있음"}, None, "example.org"),
            ({"product_code": "None", "filtered_status": "문자있음"}, None, "example.org"),
            ({"product_code": "  ", "filtered_status": "문자있음"}, "  ", "example.org"),
            ({"product_code": "00123", "filtered_status": "문자있음"}, 123, "example.org"),
        ]:
            with self.subTest(record=record, seller=seller, host=host):
                old = f"http://{host}/parabro/synthetic.jpg"
                new = f"https://{host}/parabro/synthetic.jpg"
                self.current.write_text(json.dumps({old: record}), encoding="utf-8")
                self.assertEqual(dictionary.load_dictionary([new], [seller]), [("새로운이미지", new)])
                dictionary.save_image_filter_dictionary([], [(seller, new)])
                entries = json.loads(self.current.read_text(encoding="utf-8"))
                self.assertEqual(entries[old], record)
                self.assertEqual(entries[new]["filtered_status"], "문자없음")

    def test_host_port_path_query_and_fragment_must_match_even_on_same_product(self):
        old = "http://cdn.example.org/image/main.jpg?v=2#thumb"
        others = [
            "https://img.example.org/image/main.jpg?v=2#thumb",
            "https://cdn.example.org:443/image/main.jpg?v=2#thumb",
            "https://cdn.example.org/other/main.jpg?v=2#thumb",
            "https://cdn.example.org/image/main.jpg?v=3#thumb",
            "https://cdn.example.org/image/main.jpg?v=2#full",
        ]
        seller = "ZEN_123"
        self.current.write_text(json.dumps({old: {"product_code": seller, "filtered_status": "문자있음"}}))
        self.assertEqual(dictionary.load_dictionary(others, [seller] * len(others)),
                         [("새로운이미지", url) for url in others])

    def test_mismatched_seller_count_cannot_truncate_or_shift_results(self):
        with self.assertRaises(ValueError):
            dictionary.load_dictionary(["https://gi.esmplus.com/parabro/one.jpg"], [])

    def test_batch_with_two_sellers_checks_alias_for_each_until_exact_key_is_added(self):
        old = "http://gi.esmplus.com/parabro/synthetic.jpg"
        new = "https://gi.esmplus.com/parabro/synthetic.jpg"
        record = {"product_code": "PRB_1", "filtered_status": "문자있음"}
        self.current.write_text(json.dumps({old: record}), encoding="utf-8")
        dictionary.save_image_filter_dictionary([("PRB_1", new, "중복")], [("PRB_2", new)])
        entries = json.loads(self.current.read_text(encoding="utf-8"))
        self.assertEqual(entries[old], record)
        self.assertEqual(entries[new]["product_code"], "PRB_2")
        self.assertEqual(entries[new]["filtered_status"], "문자없음")

    def test_paid_exact_verdict_wins_over_alias_and_is_saved_without_overwriting_either_record(self):
        seller = "PRB_34567"
        old = "http://gi.esmplus.com/parabro/synthetic.jpg"
        new = "https://gi.esmplus.com/parabro/synthetic.jpg"
        old_record = {"product_code": seller, "filtered_status": "문자있음", "filtered_text": ["기존"]}
        self.current.write_text(json.dumps({old: old_record, old + "?v=2": old_record}), encoding="utf-8")
        self.completed.return_value = {new: "문자없음"}
        urls = [old, new, new, new + "?v=2", new + "?v=3"]
        self.assertEqual(dictionary.load_dictionary(urls, [seller] * 5), [
            ("중복-문자있음", old), ("재개-문자없음", new), ("재개-문자없음", new),
            ("중복-문자있음", new + "?v=2"), ("새로운이미지", new + "?v=3"),
        ])
        self.completed.assert_called_once_with([new, new + "?v=2", new + "?v=3"])

        dictionary.save_image_filter_dictionary([], [(seller, new), (seller, old)], resumed_urls=[old, new])
        rows = json.loads(self.current.read_text(encoding="utf-8"))
        self.assertEqual(rows[old], old_record)
        self.assertEqual(rows[new]["filtered_status"], "문자없음")
        self.assertEqual(rows[new]["policy_version"], dictionary.POLICY_VERSION)
        self.completed.reset_mock()
        self.assertEqual(dictionary.load_dictionary([new], [seller]), [("중복-문자없음", new)])
        self.completed.assert_not_called()

    def test_preflight_excludes_all_finished_exact_inspections_from_new_count(self):
        urls = [f"https://example.com/product/{i}.jpg" for i in range(58)]
        self.completed.return_value = dict(zip(urls, ("문자있음", "문자없음", "모호·통과")))
        legacy = dictionary.load_dictionary(urls)
        self.assertTrue(all(status == "새로운이미지" for status, _ in legacy))
        self.completed.assert_not_called()

        result = dictionary.load_dictionary(urls, ["sample"] * len(urls))
        self.completed.assert_called_once_with(urls)
        self.assertEqual([status for status, _ in result[:3]], ["재개-문자있음", "재개-문자없음", "재개-모호·통과"])
        self.assertEqual(sum(status == "새로운이미지" for status, _ in result), 55)
        self.assertFalse(self.current.exists())

    def test_preflight_restores_protocol_checkpoints_only_after_existing_decisions_for_each_product(self):
        base = "https://cdn.example.org/"
        exact, paid, twin, missing = [base + name + ".jpg" for name in ("exact", "paid", "twin", "missing")]
        row = {"product_code": "ZEN_1", "filtered_status": "문자있음"}
        self.current.write_text(json.dumps({exact: row, twin.replace("https:", "http:"): row}), encoding="utf-8")
        self.completed.return_value = {paid: "모호·통과"}
        self.protocol.return_value = {(missing, "23"): "문자없음", (twin, "B2B_1"): "모호·통과"}
        urls = [exact, paid, twin, twin, missing, missing, missing]
        sellers = ["ZEN_1", "ZEN_1", "ZEN_1", "B2B_1", 23, "23", "SNW_3"]

        self.assertEqual(dictionary.load_dictionary(urls, sellers), [
            ("중복-문자있음", exact), ("재개-모호·통과", paid),
            ("중복-문자있음", twin), ("재개-모호·통과", twin),
            ("재개-문자없음", missing), ("재개-문자없음", missing), ("새로운이미지", missing),
        ])
        self.completed.assert_called_once_with([paid, twin, missing])
        self.protocol.assert_called_once_with([(twin, "B2B_1"), (missing, "23"), (missing, "SNW_3")])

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

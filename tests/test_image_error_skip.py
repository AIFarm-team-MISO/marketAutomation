"""Regression checks use synthetic sheets, images and temporary output files."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pandas as pd
from PIL import UnidentifiedImageError
from requests.exceptions import ConnectionError, HTTPError, Timeout

# Importing the production logger resets its daily report. Keep tests isolated.
with patch.dict(sys.modules, {
    "utils.global_logger": SimpleNamespace(logger=Mock()),
}):
    from imageFilter.excel import image_processing_xlsx as processing
    from imageFilter.excel import excel_handler_xlsx as handler
    from imageFilter.imageFilterDictionary import dictionary_handler


class ImageErrorSkipTests(unittest.TestCase):
    def setUp(self):
        self.detector = self.enterContext(patch.object(processing, "classify_image"))
        self.dictionary = self.enterContext(patch.object(processing, "load_dictionary"))
        self.dictionary.side_effect = lambda urls: [("새로운이미지", url) for url in urls]
        self.save = self.enterContext(patch.object(processing, "save_image_filter_dictionary"))
        self.logger = self.enterContext(patch.object(processing, "logger"))
        self.enterContext(patch.object(processing, "run_filtering_item_process"))

    def sheet(self, urls, codes=None):
        return pd.DataFrame({
            "판매자 관리코드": codes or [f"TEST_{i}" for i in range(len(urls))],
            "목록 이미지*": urls,
            "상품명*": [f"상품 {i}" for i in range(len(urls))],
        })

    def process(self, sheet, task_type="auto"):
        return processing.process_image_urls_xlsx(
            sheet, "목록 이미지*", "판매자 관리코드", task_type
        )

    def test_404_skips_only_failed_row_and_processes_following_product(self):
        for _ in range(3):
            with self.subTest(repetition=_ + 1):
                sheet = self.sheet(
                    ["https://example.com/ok", "https://example.com/missing", "https://example.com/next"],
                    ["SAME_CODE", "SAME_CODE", "NEXT"],
                )
                self.detector.reset_mock()
                self.detector.side_effect = ["문자없음", HTTPError("404 Not Found"), "문자있음"]
                result = self.process(sheet)
                self.assertEqual(result["상품명*"].tolist(), ["상품 0", "상품 2"])
                self.assertEqual(result["필터링결과"].tolist(), ["중복-문자없음", "중복-문자있음"])
                self.assertEqual(self.detector.call_count, 3)
                self.save.assert_called_with(
                    [("NEXT", "https://example.com/next", "")],
                    [("SAME_CODE", "https://example.com/ok")], [],
                )
                self.assertTrue(any("404 Not Found" in str(call) for call in self.logger.log.call_args_list))

    def test_blank_image_row_and_duplicate_indices_do_not_shift_results(self):
        sheet = self.sheet([
            "https://example.com/a", None, "https://example.com/missing", "https://example.com/b"
        ])
        sheet.index = [5, 5, 9, 20]
        self.detector.side_effect = ["문자없음", HTTPError("404"), "문자있음"]
        result = self.process(sheet)
        self.assertEqual(result["판매자 관리코드"].tolist(), ["TEST_0", "TEST_1", "TEST_3"])
        self.assertEqual(result["필터링결과"].tolist(), ["중복-문자없음", "", "중복-문자있음"])
        self.assertEqual(self.save.call_args.args[0][0][0], "TEST_3")
        self.assertEqual(self.save.call_args.args[1][0][0], "TEST_0")

    def test_download_and_unreadable_image_failures_skip_rows(self):
        for error in [HTTPError("500"), Timeout("timeout"), ConnectionError("connection"), UnidentifiedImageError("bad image")]:
            with self.subTest(error=type(error).__name__):
                self.detector.side_effect = [error, "문자없음"]
                result = self.process(self.sheet(["https://example.com/bad", "https://example.com/good"]))
                self.assertEqual(result["판매자 관리코드"].tolist(), ["TEST_1"])
                self.save.assert_called_with([], [("TEST_1", "https://example.com/good")], [])

    def test_all_failed_shared_urls_keep_schema_and_are_retried_on_next_run(self):
        for _ in range(2):
            sheet = self.sheet(["https://example.com/shared"] * 2)
            self.detector.side_effect = HTTPError("404")
            result = self.process(sheet)
            self.assertTrue(result.empty)
            self.assertIn("필터링결과", result.columns)
            self.save.assert_not_called()
        self.assertEqual(self.detector.call_count, 4)

    def test_cached_results_keep_their_existing_classification(self):
        self.dictionary.side_effect = None
        self.dictionary.return_value = [
            ("중복-문자있음", "https://example.com/a"),
            ("중복-문자없음", "https://example.com/b"),
            ("중복-모호·통과", "https://example.com/c"),
        ]
        result = self.process(self.sheet(["https://example.com/a", "https://example.com/b", "https://example.com/c"]))
        self.detector.assert_not_called()
        self.save.assert_not_called()
        self.assertEqual(result["필터링결과"].tolist(), ["중복-문자있음", "중복-문자없음", "중복-모호·통과"])

    def test_api_storage_errors_and_user_interrupts_propagate(self):
        for error in (
            processing.ImageClassificationError("401"),
            processing.ImageClassificationError("429"),
            processing.ImageClassificationError("503"),
            processing.ImageClassificationError("invalid response"),
            OSError("storage failure"),
            KeyboardInterrupt(),
            SystemExit(),
        ):
            with self.subTest(error=type(error).__name__):
                self.detector.side_effect = error
                with self.assertRaises(type(error)):
                    self.process(self.sheet(["https://example.com/a"]))
        self.save.assert_not_called()

    def test_repeated_ambiguous_url_is_classified_and_saved_once(self):
        url = "https://example.com/shared"
        self.detector.return_value = "모호·통과"
        result = self.process(self.sheet([url, url]))
        self.detector.assert_called_once_with(url, seller_code="TEST_0")
        self.save.assert_called_once_with([], [], [("TEST_0", url)])
        self.assertEqual(result["필터링결과"].tolist(), ["중복-모호·통과"] * 2)

    def test_unknown_response_is_never_treated_as_a_pass(self):
        self.detector.return_value = ""
        with self.assertRaises(processing.ImageClassificationError):
            self.process(self.sheet(["https://example.com/bad-response"]))
        self.save.assert_not_called()

    def test_auto_handler_excludes_error_and_text_rows(self):
        self.detector.side_effect = [HTTPError("404"), "문자없음", "문자있음", "모호·통과"]
        result = handler.process_imageFiltering_excel_file_xlsx(
            "unused", "synthetic.xlsx", task_type="auto",
            sheets=self.sheet([f"https://example.com/{i}" for i in range(4)]),
        )
        self.assertEqual(result["판매자 관리코드"].tolist(), ["TEST_1", "TEST_3"])
        self.assertEqual(result["필터링결과"].tolist(), ["중복-문자없음", "중복-모호·통과"])
        self.assertEqual(self.save.call_args.args[2], [("TEST_3", "https://example.com/3")])

    def test_godo_passes_uncertain_rows_and_preserves_source_images(self):
        sources = [f"main^|^https://example.com/{name}" for name in ("banner", "uncertain")]
        sheet = pd.DataFrame({"자체상품코드": ["TEST_0", "TEST_1"], "이미지명": sources})
        self.detector.side_effect = ["문자있음", "모호·통과"]
        result = handler.godo_imageFiltering_excel("unused", "synthetic.xlsx", sheet)
        self.assertEqual(result["자체상품코드"].tolist(), ["TEST_1"])
        self.assertEqual(result["이미지명"].tolist(), sources[1:])
        self.assertNotIn("필터링결과", result)

    def test_single_handler_writes_workbook_without_error_product(self):
        sheets = {
            "상품": self.sheet(["https://example.com/bad", "https://example.com/good"]),
            "안내": pd.DataFrame({"안내": ["보존"]}),
        }
        self.detector.side_effect = [HTTPError("404"), "문자없음"]
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "synthetic.xlsx"
            output = Path(directory) / "result.xlsx"
            with pd.ExcelWriter(source) as writer:
                for name, sheet in sheets.items():
                    sheet.head(0).to_excel(writer, sheet_name=name, index=False)
                    sheet.to_excel(writer, sheet_name=name, startrow=2, header=False, index=False)
            with patch.object(handler, "make_output_file_path", return_value=str(output)):
                handler.process_imageFiltering_excel_file_xlsx(directory, "synthetic.xlsx", task_type="single")
            with pd.ExcelFile(output) as workbook:
                result = pd.read_excel(workbook, sheet_name="상품", skiprows=[1])
                self.assertEqual(result["판매자 관리코드"].tolist(), ["TEST_1"])
                self.assertEqual(pd.read_excel(workbook, sheet_name="안내", skiprows=[1])["안내"].dropna().tolist(), ["보존"])

    def test_xls_auto_handler_reads_input_and_excludes_failed_product(self):
        import xlwt

        sheet = self.sheet(["https://example.com/bad", "https://example.com/good"])
        self.detector.side_effect = [HTTPError("404"), "문자없음"]
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "synthetic.xls"
            workbook = xlwt.Workbook()
            worksheet = workbook.add_sheet("상품")
            for column, name in enumerate(sheet.columns):
                worksheet.write(0, column, name)
            for row, values in enumerate(sheet.itertuples(index=False, name=None), start=2):
                for column, value in enumerate(values):
                    worksheet.write(row, column, value)
            workbook.save(str(source))
            result = handler.process_imageFiltering_excel_file_xlsx(
                directory, source.name, task_type="auto"
            )
            self.assertEqual(result["판매자 관리코드"].tolist(), ["TEST_1"])


class ExistingDictionaryRotationTests(unittest.TestCase):
    def test_rotation_adds_only_new_urls_then_reuses_the_same_dictionary(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = directory / "image_filter_dictionary.json"
        urls = ["https://example.test/" + slug for slug in ("legacy-overlay", "legacy-clear", "unclear", "banner")]
        legacy = {urls[0]: {"filtered_status": "문자있음", "filtered_text": ["old evidence"]},
                  urls[1]: {"filtered_status": "문자없음", "product_code": "legacy"}}
        path.write_text(json.dumps(legacy), encoding="utf-8")
        self.enterContext(patch.object(dictionary_handler, "IMAGE_FILTER_DICTIONARY_PATH", path))
        detect = self.enterContext(patch.object(processing, "classify_image", side_effect=["모호·통과", "문자있음"]))
        self.enterContext(patch.object(processing, "run_filtering_item_process"))
        for _ in range(2):
            sheet = pd.DataFrame({"목록 이미지*": urls, "판매자 관리코드": ["A", "B", "C", "D"]})
            result = handler.process_imageFiltering_excel_file_xlsx("unused", "fixture.xlsx", "auto", sheet)
            self.assertEqual(result["판매자 관리코드"].tolist(), ["B", "C"])
        self.assertEqual([call.args[0] for call in detect.call_args_list], urls[2:])
        self.assertEqual(list(directory.glob("*.json")), [path])
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual({url: saved[url] for url in legacy}, legacy)
        self.assertEqual(saved[urls[2]]["filtered_status"], "모호·통과")


if __name__ == "__main__":
    unittest.main()

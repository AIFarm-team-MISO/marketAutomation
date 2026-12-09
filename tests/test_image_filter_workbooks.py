"""Exercise the two CLI menus against synthetic Excel files and a temporary dictionary."""
import importlib
import json
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import openpyxl
import xlwt


ROOT = Path(__file__).resolve().parents[1]
HEADERS = ["판매자 관리코드", "상품명*", "폴더명", "목록 이미지*", "이미지2"]
NEW_DECISIONS = {"CLEAR": "문자없음", "BANNER": "문자있음", "UNCERTAIN": "모호·통과"}
OLD_DECISIONS = {
    "PRB_CLEAR": "문자없음", "PRB_BANNER": "문자있음", "PRB_RESUME": "문자있음",
    "ZEN_CLEAR": "문자없음", "BEON_BANNER": "문자있음",
}
EXPECTED = {**NEW_DECISIONS, **OLD_DECISIONS, "PRB_RESUME": "문자없음"}


def image_url(code):
    if code.startswith("PRB_"):
        return f"https://gi.esmplus.com/demo/PARABRO/{code}/main01.jpg"
    if code in OLD_DECISIONS:
        supplier = code.split("_", 1)[0].lower()
        return f"https://{supplier}.example.invalid/catalog/{code}.jpg"
    return f"https://example.invalid/{code}.jpg"


def write_fixture(path):
    book = xlwt.Workbook()
    products = book.add_sheet("상품")
    for col, header in enumerate(HEADERS):
        products.write(0, col, header)
    for row, code in enumerate(EXPECTED, start=2):
        url = image_url(code)
        for col, value in enumerate([code, f"시험 {code}", "[네이버-PZ]_시험도매", url, url + "?extra"]):
            products.write(row, col, value)
    reference = book.add_sheet("참조")
    reference.write(0, 0, "확인값")
    reference.write(1, 0, "보존")
    book.save(str(path))


class ImageFilterWorkbookTests(unittest.TestCase):
    def test_standalone_and_rotation_menu_outputs(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        standalone, rotation = folder / "single", folder / "rotation"
        for target in (standalone, rotation):
            target.mkdir()
            write_fixture(target / "fixture.xls")
        dictionary_path = folder / "dictionary.json"
        legacy = {
            image_url(code).replace("https:", "http:", 1): {"product_code": code, "filtered_status": decision}
            for code, decision in OLD_DECISIONS.items()
        }
        dictionary_path.write_text(json.dumps(legacy), encoding="utf-8")
        settings = Mock(
            EXCEL_IMAGE_FILTER_PATH=str(standalone), EXCEL_FILTER_PATH=str(rotation),
            FILE_EXTENSION_xls=".xls", FILE_EXTENSION_xlsx=".xlsx", IMAGE_FILTER_DICTIONARY_PATH=dictionary_path,
        )
        # Unselected menus import interactive automation, accounts and their loggers at startup.
        unrelated = (
            "config.web_automation_settings", "rotationAuto.login.zsm_login",
            "rotationAuto.workflow.page_workflow", "utils.prefix_to_excel", "utils.check_food_category",
            "selledProduct.optimize_product_naver", "rotationFile.godoRotation.rotation_godo",
            "utils.web_automation.smartstore_review_checker.checker_main",
        )
        log = Mock()
        naming = Mock()
        isolated_modules = {name: Mock() for name in unrelated}
        isolated_modules.update({
            "utils.global_logger": Mock(logger=log), "productNaming.name_handler": naming,
            "config.settings": settings,
            "rotationFile.rotation_market_process": Mock(market_process=lambda sheet, *_: sheet),
        })
        self.enterContext(patch.dict(sys.modules, isolated_modules))
        self.enterContext(patch.object(importlib.import_module("config"), "settings", settings, create=True))
        workflow = importlib.import_module("rotationFile.rotation_zsm")
        processing = importlib.import_module("imageFilter.excel.image_processing_xlsx")
        dictionary = importlib.import_module("imageFilter.imageFilterDictionary.dictionary_handler")
        self.enterContext(patch.object(dictionary, "IMAGE_FILTER_DICTIONARY_PATH", dictionary_path))
        self.enterContext(patch.object(dictionary, "completed_exact_decisions",
                                      return_value={image_url("PRB_RESUME"): "문자없음"}))
        self.enterContext(patch.object(dictionary, "completed_protocol_decisions", return_value={}))
        self.enterContext(patch.object(processing, "run_filtering_item_process"))
        configuration = folder / "rotation.json"
        configuration.write_text(json.dumps({"[네이버-PZ]": {"image_filtering": True}}), encoding="utf-8")
        self.enterContext(patch.object(workflow, "config_path", str(configuration)))
        detect = self.enterContext(patch.object(processing, "classify_image"))
        detect.side_effect = lambda url, seller_code: NEW_DECISIONS[seller_code]

        for choice, target, suffix, expected_codes in (
            ("1", standalone, "_image_filtered_highlight_output",
             ["BANNER", "PRB_BANNER", "BEON_BANNER", "CLEAR", "UNCERTAIN", "PRB_CLEAR", "PRB_RESUME", "ZEN_CLEAR"]),
            ("4", rotation, "_rotatet_output", ["CLEAR", "UNCERTAIN", "PRB_CLEAR", "PRB_RESUME", "ZEN_CLEAR"]),
        ):
            with self.subTest(menu=choice), patch("builtins.input", return_value=choice):
                runpy.run_path(str(ROOT / "main.py"), run_name="__main__")
                errors = [str(call.args[0]) for call in log.log.call_args_list if call.kwargs.get("level") == "ERROR"]
                self.assertEqual(errors, [])
                files = list(target.glob(f"*{suffix}.xlsx"))
                self.assertEqual(len(files), 1)
                book = openpyxl.load_workbook(files[0])
                try:
                    self.assertEqual(book.sheetnames, ["상품", "참조"])
                    products = book["상품"]
                    headers, separator, *rows = list(products.values)
                    self.assertEqual(list(headers), HEADERS[:3] + ["필터링결과"] + HEADERS[3:])
                    self.assertTrue(all(value is None for value in separator))
                    self.assertEqual([row[0] for row in rows], expected_codes)
                    for row_index, (code, name, source, status, image, extra) in enumerate(rows, start=3):
                        self.assertEqual((name, source, status), (f"시험 {code}", "[네이버-PZ]_시험도매", "중복-" + EXPECTED[code]))
                        self.assertEqual(image, image_url(code))
                        self.assertEqual(extra, image + "?extra")
                        if choice == "1":
                            fill = products.cell(row_index, 1).fill
                            if EXPECTED[code] == "문자있음":
                                self.assertEqual(fill.fgColor.rgb[-6:], "FF0000")
                            else:
                                self.assertIsNone(fill.fill_type)
                    self.assertEqual(list(book["참조"].values), [("확인값",), (None,), ("보존",)])
                finally:
                    book.close()
                self.assertEqual(detect.call_count, len(NEW_DECISIONS))
        naming.process_namingChange_excel_file.assert_not_called()
        entries = json.loads(dictionary_path.read_text(encoding="utf-8"))
        self.assertEqual({url: entries[url] for url in legacy}, legacy)
        self.assertEqual({url for url in entries if url not in legacy},
                         {image_url(code) for code in (*NEW_DECISIONS, "PRB_RESUME")})
        self.assertEqual(entries[image_url("PRB_RESUME")]["filtered_status"], "문자없음")

"""Decode actual damaged JPEG bytes without network, paid OCR or operational files."""
import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pandas as pd
from PIL import Image
from imageFilter.ocr_google.checkpoint import Checkpoints
from imageFilter.gpt_filter import ImageDecodeError, POLICY_VERSION, classify_image

with patch.dict(sys.modules, {"utils.global_logger": SimpleNamespace(logger=Mock())}):
    from imageFilter.excel import image_processing_xlsx as processing


def jpeg_bytes():
    with Image.new("RGB", (40, 40), "white") as image, io.BytesIO() as buffer:
        image.save(buffer, format="JPEG")
        return buffer.getvalue()


class TruncatedImageSkipTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.store = Checkpoints(Path(directory) / "progress.sqlite3", version=POLICY_VERSION)

    def test_real_truncated_jpeg_is_failed_before_ocr(self):
        for removed in (2, 10, 50):
            with self.subTest(removed=removed):
                url = f"https://example.com/truncated-{removed}.jpg"
                detector = Mock()
                with self.assertRaises(ImageDecodeError):
                    classify_image(
                        url, store=self.store, detector=detector,
                        downloader=lambda _: jpeg_bytes()[:-removed],
                    )
                detector.assert_not_called()
                saved = self.store.load(url)
                self.assertEqual(saved["state"], "failed")
                self.assertNotIn("result", saved)

    def test_truncated_product_is_excluded_and_image2_is_preserved(self):
        detector = Mock(return_value="문자없음")
        downloader = Mock()
        for repetition in range(3):
            with self.subTest(repetition=repetition + 1):
                bad_url = f"https://example.com/bad-{repetition}.jpg"
                good_url = f"https://example.com/good-{repetition}.jpg"
                secondary_url = "https://example.com/image2.jpg"
                sheet = pd.DataFrame({
                    "판매자 관리코드": ["FAILED", "GOOD"],
                    "목록 이미지*": [bad_url, good_url],
                    "이미지2": [secondary_url, secondary_url],
                }, index=[9, 9])
                downloader.reset_mock()
                downloader.side_effect = lambda url: jpeg_bytes()[:-2] if url == bad_url else jpeg_bytes()

                def inspect(url, seller_code):
                    return classify_image(
                        url, seller_code=seller_code, store=self.store,
                        detector=detector, downloader=downloader,
                    )

                with patch.object(processing, "classify_image", side_effect=inspect), patch.object(
                    processing, "load_dictionary",
                    side_effect=lambda urls, seller_codes: [("새로운이미지", url) for url in urls],
                ), patch.object(processing, "save_image_filter_dictionary") as save, patch.object(
                    processing, "run_filtering_item_process"
                ), patch.object(processing, "logger"):
                    result = processing.process_image_urls_xlsx(
                        sheet, "목록 이미지*", "판매자 관리코드", "auto"
                    )
                self.assertEqual(result["판매자 관리코드"].tolist(), ["GOOD"])
                self.assertEqual(result["목록 이미지*"].tolist(), [good_url])
                self.assertEqual(result["이미지2"].tolist(), [secondary_url])
                self.assertEqual([call.args[0] for call in downloader.call_args_list], [bad_url, good_url])
                save.assert_called_once_with([], [("GOOD", good_url)], [])

    def test_ocr_and_checkpoint_oserrors_keep_their_original_type(self):
        url = "https://example.com/valid.jpg"
        with self.assertRaises(OSError) as raised:
            classify_image(
                url, store=self.store, downloader=lambda _: jpeg_bytes(),
                detector=Mock(side_effect=OSError("image file is truncated")),
            )
        self.assertNotIsInstance(raised.exception, ImageDecodeError)
        failed_store = Mock()
        failed_store.load.return_value = {}
        failed_store.save.side_effect = OSError("storage write failed")
        with self.assertRaises(OSError) as raised:
            classify_image(url, store=failed_store, downloader=Mock(), detector=Mock())
        self.assertNotIsInstance(raised.exception, ImageDecodeError)


if __name__ == "__main__":
    unittest.main()

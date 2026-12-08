import base64
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import requests
from PIL import Image

from imageFilter import gpt_filter
from imageFilter.ocr_google.checkpoint import Checkpoints


def completed(decision):
    return {"status": "completed", "output": [
        {"type": "reasoning"},
        {"type": "message", "content": [{"type": "output_text", "text": json.dumps({"decision": decision})}]},
    ]}


class GptFilterTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "progress.sqlite3"
        self.post = self.enterContext(patch.object(gpt_filter.requests, "post"))
        self.enterContext(patch.object(gpt_filter, "_api_key", return_value="test"))
        self.response = MagicMock()
        self.response.status_code = 200
        self.post.return_value.__enter__.return_value = self.response
        with Image.new("RGB", (180, 90), "white") as photo, io.BytesIO() as data:
            photo.paste((240, 14, 19), (60, 30, 120, 60))
            photo.save(data, "PNG")
            self.downloader = Mock(return_value=data.getvalue())

    def classify(self, url):
        return gpt_filter.classify_image(url, store=Checkpoints(self.path, version=gpt_filter.POLICY_VERSION),
                                         downloader=self.downloader)

    def test_each_decision_survives_restart_and_entire_color_photo_is_sent_once(self):
        for i, (api_value, status) in enumerate(gpt_filter.DECISIONS.items()):
            url = f"https://example.test/photo-{i}"
            # A legacy SQLite crop is not a whole-image judgment for a URL missing from JSON.
            Checkpoints(self.path).save(url, {"state": "complete", "result": ""})
            self.response.json.return_value = completed(api_value)
            self.assertEqual(self.classify(url), status)
            self.assertEqual(self.classify(url), status)
            self.assertEqual(self.post.call_count, i + 1)
        self.assertEqual(self.downloader.call_count, 3)
        payload = self.post.call_args.kwargs["json"]
        self.assertFalse(payload["store"])
        image, = payload["input"][0]["content"]
        with Image.open(io.BytesIO(base64.b64decode(image["image_url"].split(",")[1]))) as photo:
            self.assertEqual(photo.size, (180, 90))
            self.assertGreater(photo.getpixel((90, 45))[0] - photo.getpixel((90, 45))[1], 180)
            self.assertGreater(min(photo.getpixel((3, 3))), 240)

    def test_failed_or_ambiguous_transport_is_never_a_successful_decision(self):
        url = "https://example.test/photo"
        for code in (401, 429, 503):
            self.response.status_code = code
            with self.assertRaisesRegex(gpt_filter.ImageClassificationError, str(code)):
                self.classify(url)
        self.response.status_code = 200
        for body in ({"status": "incomplete"}, completed("unrecognized"),
                     {"status": "completed", "output": [{"type": "message", "content": [{"type": "refusal"}]}]}):
            self.response.json.return_value = body
            with self.assertRaises(gpt_filter.ImageClassificationError):
                self.classify(url)
        self.post.side_effect = requests.Timeout()
        with self.assertRaises(gpt_filter.ImageClassificationError):
            self.classify(url)
        record = Checkpoints(self.path, version=gpt_filter.POLICY_VERSION).load(url)
        self.assertEqual(record["state"], "failed")
        self.assertNotIn("result", record)
        self.post.side_effect = None
        self.response.json.return_value = completed("uncertain")
        self.assertEqual(self.classify(url), "모호·통과")

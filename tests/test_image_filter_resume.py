import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
import requests
from PIL import Image
from imageFilter.ocr_google.checkpoint import Checkpoints
from imageFilter.ocr_google.myImageFiltering import is_text_in_image
from imageFilter.ocr_google.image_download import download_image, _http_until


def picture(color='white'):
    with Image.new('RGB', (40, 40), color) as image, io.BytesIO() as buffer:
        image.save(buffer, 'PNG')
        return buffer.getvalue()


def response(content=b'image'):
    result = Mock()
    result.content = content
    return result


class FilteringTests(unittest.TestCase):
    def setUp(self):
        _http_until.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'progress.sqlite3'

    def test_dh_failure_once_then_host_cache_and_expiry(self):
        url = 'https://callenge2000.shopon.biz/a.jpg'
        get = Mock(side_effect=[requests.exceptions.SSLError('DH_KEY_TOO_SMALL'), response(), response(), requests.exceptions.SSLError('DH_KEY_TOO_SMALL'), response()])
        sleep = Mock()
        for now in [0, 1, 3601]:
            self.assertEqual(download_image(url, get=get, sleep=sleep, clock=lambda: now), b'image')
        self.assertEqual([c.args[0].split(':')[0] for c in get.call_args_list], ['https', 'http', 'http', 'https', 'http'])
        sleep.assert_not_called()
        self.assertTrue(all(c.kwargs['verify'] for c in get.call_args_list))

    def test_no_certificate_or_other_host_downgrade(self):
        for host, error in [('callenge2000.shopon.biz', 'CERTIFICATE_VERIFY_FAILED'), ('example.com', 'DH_KEY_TOO_SMALL')]:
            get = Mock(side_effect=requests.exceptions.SSLError(error))
            with self.assertRaises(requests.exceptions.SSLError):
                download_image('https://' + host + '/x', get=get)
            self.assertEqual(get.call_count, 1)

    def test_transient_retry_and_response_closed(self):
        good = response()
        get = Mock(side_effect=[requests.exceptions.Timeout(), good])
        sleep = Mock()
        download_image('https://example.com/x', get=get, sleep=sleep)
        self.assertEqual(get.call_count, 2)
        sleep.assert_called_once()
        good.close.assert_called_once()

    def test_resume_crop_after_interrupt_and_full_result_after_restart(self):
        for i in range(3):
            url = f'https://example.com/{i}'
            store = Checkpoints(self.path)
            detector = Mock(side_effect=['TOP', KeyboardInterrupt()])
            with self.assertRaises(KeyboardInterrupt):
                is_text_in_image(url, 'GT_1', store=store, detector=detector, downloader=lambda _: picture())
            saved = Checkpoints(self.path).load(url)
            self.assertEqual(saved['state'], 'interrupted')
            self.assertEqual(saved['top'], 'TOP')
            detector = Mock(return_value='')
            result = is_text_in_image(url, store=Checkpoints(self.path), detector=detector, downloader=lambda _: picture())
            self.assertEqual(detector.call_count, 1)
            never = Mock(side_effect=AssertionError('completed image must not repeat work'))
            self.assertEqual(is_text_in_image(url, store=Checkpoints(self.path), detector=never, downloader=never), result)
            never.assert_not_called()

    def test_failure_not_saved_as_no_text_and_changed_bytes_restart_both_crops(self):
        store = Checkpoints(self.path)
        url = 'https://example.com/change'
        with self.assertRaises(RuntimeError):
            is_text_in_image(url, store=store, detector=Mock(side_effect=['old', RuntimeError('quota')]), downloader=lambda _: picture())
        self.assertEqual(store.load(url)['state'], 'failed')
        self.assertNotIn('result', store.load(url))
        detector = Mock(return_value='')
        self.assertEqual(is_text_in_image(url, store=store, detector=detector, downloader=lambda _: picture('black')), '')
        self.assertEqual(detector.call_count, 2)
        self.assertEqual(store.load(url)['state'], 'complete')

    def test_process_exit_preserves_committed_crop(self):
        import subprocess
        import sys
        code = """
import os, io, sys
from PIL import Image
from imageFilter.ocr_google.checkpoint import Checkpoints
from imageFilter.ocr_google.myImageFiltering import is_text_in_image
buffer=io.BytesIO()
Image.new('RGB',(40,40),'white').save(buffer,'PNG')
calls=0
def detector(_):
 global calls
 calls+=1
 if calls==2: os._exit(42)
 return 'saved'
is_text_in_image('https://example.com/exit',store=Checkpoints(sys.argv[1]),detector=detector,downloader=lambda _:buffer.getvalue())
"""
        child = subprocess.run([sys.executable, '-c', code, str(self.path)], timeout=15)
        self.assertEqual(child.returncode, 42)
        store = Checkpoints(self.path)
        self.assertEqual(store.load('https://example.com/exit')['top'], 'saved')
        detector = Mock(return_value='')
        result = is_text_in_image('https://example.com/exit', store=store, detector=detector, downloader=lambda _:picture())
        self.assertIn('saved', result)
        self.assertEqual(detector.call_count, 1)

    def test_corrupt_image_does_not_become_success(self):
        store = Checkpoints(self.path)
        detector = Mock()
        with self.assertRaises(Exception):
            is_text_in_image('https://example.com/bad', store=store, detector=detector, downloader=lambda _: b'bad')
        detector.assert_not_called()
        self.assertEqual(store.load('https://example.com/bad')['state'], 'failed')

if __name__ == '__main__':
    unittest.main()

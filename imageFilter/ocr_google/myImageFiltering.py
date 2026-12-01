"""OCR results are committed per image and per completed crop, before returning."""
import hashlib
import re
from io import BytesIO
from pathlib import Path
from PIL import Image, ImageEnhance
from .checkpoint import Checkpoints
from .image_download import download_image

_client = None


class ImageDecodeError(OSError):
    """Pillow could not decode a complete image from the downloaded bytes."""

def detect_text(content):
    global _client
    # Lazy initialization: importing/tests/resuming completed images costs no API call.
    from google.cloud import vision
    if _client is None:
        from config import settings
        import os
        os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = settings.GOOGLE_CREDENTIAL_PATH
        _client = vision.ImageAnnotatorClient()
    response = _client.text_detection(image=vision.Image(content=content), timeout=60)
    if response.error.message:
        raise RuntimeError("OCR 응답 오류: " + response.error.message)
    return response.text_annotations[0].description.strip() if response.text_annotations else ""

def is_text_in_image(image_url, seller_code="", *, store=None, detector=None, downloader=None):
    store = store or Checkpoints()
    detector = detector or detect_text
    downloader = downloader or download_image
    image_url = str(image_url).strip()
    key = image_url
    if not image_url.startswith(("http://", "https://")):
        path = Path(image_url).resolve()
        stat = path.stat()
        key = f"{path}|{stat.st_size}|{stat.st_mtime_ns}"
    data = store.load(key, seller_code)
    if data.get("state") == "complete":
        print("저장된 이미지 검사 결과 재사용:", image_url)
        return data["result"]
    try:
        data.update(state="downloading", error="")
        store.save(key, data)
        content = downloader(image_url) if image_url.startswith(("http://", "https://")) else Path(image_url).read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        if data.get("digest") != digest:
            data = {"digest": digest, "state": "downloaded"}
        else:
            data["state"] = "downloaded"
        store.save(key, data)
        try:
            with BytesIO(content) as buffer, Image.open(buffer) as source:
                with source.convert("L") as gray:
                    img = ImageEnhance.Contrast(gray).enhance(2)
        except OSError as error:
            raise ImageDecodeError(str(error)) from error
        try:
            width, height = img.size
            for name, box in (("top", (0, 0, width, max(1, int(height * .15)))), ("bottom", (0, int(height * .85), width, height))):
                if name in data:
                    continue
                data["state"] = "ocr_" + name
                store.save(key, data)
                with img.crop(box) as crop, BytesIO() as buffer:
                    crop.save(buffer, format="JPEG")
                    data[name] = detector(buffer.getvalue())
                # Empty text is a valid OCR response, saved distinctly from errors.
                store.save(key, data)
        finally:
            img.close()
        def clean(text):
            value = re.sub(r"[^A-Za-z0-9가-힣]", "", text)
            return value if len(value) > 1 else ""
        top, bottom = clean(data["top"]), clean(data["bottom"])
        result = f"상단: {top}, 하단: {bottom}".strip() if top or bottom else ""
        data.update(state="complete", result=result, error="")
        store.save(key, data)
        print("감지된 텍스트: " + result if result else "검사 완료: 상단·하단에 유효한 문자가 감지되지 않았습니다.")
        return result
    except BaseException as error:
        stage = data.get("state", "unknown")
        data.update(state="interrupted" if isinstance(error, (KeyboardInterrupt, SystemExit)) else "failed", failed_stage=stage, error=str(error)[:4000])
        store.save(key, data)
        raise

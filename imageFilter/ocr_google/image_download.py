"""Bounded retries; legacy HTTP fallback only for the known public Shopon host."""
import time
from urllib.parse import urlsplit, urlunsplit
import requests

LEGACY_HTTP_HOSTS = {"callenge2000.shopon.biz"}
_http_until = {}

def download_image(url, get=requests.get, sleep=time.sleep, clock=time.monotonic):
    parts = urlsplit(url)
    allowed = parts.hostname in LEGACY_HTTP_HOSTS and parts.username is None and parts.port in (None, 443)
    if parts.scheme == "https" and allowed and _http_until.get(parts.hostname, 0) > clock():
        url = urlunsplit(("http", parts.hostname, parts.path, parts.query, ""))
    for attempt in range(3):
        try:
            response = get(url, timeout=(10, 20), verify=True)
            try:
                response.raise_for_status()
                return response.content
            finally:
                response.close()
        except requests.exceptions.SSLError as error:
            # SSLError is also ConnectionError: handle it first, without pointless retry.
            if urlsplit(url).scheme == "https" and allowed and "DH_KEY_TOO_SMALL" in str(error):
                print("샵온 HTTPS 암호화 호환 오류: 공개 이미지에 한해 HTTP로 전환합니다 (암호화 없음).")
                fallback = urlunsplit(("http", parts.hostname, parts.path, parts.query, ""))
                content = download_image(fallback, get=get, sleep=sleep, clock=clock)
                _http_until[parts.hostname] = clock() + 3600
                return content
            raise
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
            if attempt == 2:
                raise
            print(f"일시 연결 실패 ({attempt + 1}/3), 재시도합니다: {url}")
            sleep(1.5)

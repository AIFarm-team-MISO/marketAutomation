"""Compare supplier image links without altering download or workbook URLs."""
from numbers import Number
from urllib.parse import urlsplit


def alternate_image_url(url, seller_code):
    # A blank Excel cell can arrive as None, pandas.NA, or numeric NaN.
    if not isinstance(seller_code, (str, Number)) or seller_code != seller_code or not str(seller_code).strip():
        return None
    scheme, _, rest = url.strip().partition("://")
    if scheme not in ("http", "https"):
        return None
    try:
        if not urlsplit(url.strip()).hostname:
            return None
    except ValueError:
        return None
    alternate = "http" if scheme == "https" else "https"
    return alternate + "://" + rest


def previous_batch_result(decisions, url, seller_code):
    if url in decisions:
        return decisions[url][1]
    alternate = alternate_image_url(url, seller_code)
    if alternate is not None and alternate in decisions and str(decisions[alternate][0]) == str(seller_code):
        return decisions[alternate][1]
    return None

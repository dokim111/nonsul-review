"""Flag a separately transcribed integer that cannot be found on the same answer page."""

import re
import unicodedata
from decimal import Decimal, InvalidOperation

_INTEGER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)"
_NUMBER = re.compile(rf"[+-]?(?:{_INTEGER}(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_PUNCTUATION = str.maketrans("＋﹢−－，．", "++--,.")


def _normalize(text):
    # Decimal digits only. Turning a circled problem number or superscript into a
    # normal digit could invent a match in a mathematical answer.
    text = "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in text)
    text = text.translate(_PUNCTUATION).replace("{,}", ",")
    return re.sub(r"(?<=[0-9])(?:\\,|[\u00a0\u2009\u202f])(?=[0-9]{3}(?![0-9]))", ",", text)


def final_number_notice(value, transcript):
    if not isinstance(value, str) or len(value) > 64:
        return None
    written = _normalize(value.strip())
    if not re.fullmatch(rf"[+-]?{_INTEGER}", written):
        return None
    target = Decimal(written.replace(",", ""))
    for match in _NUMBER.finditer(_normalize(transcript)):
        try:
            if Decimal(match[0].replace(",", "")) == target:
                return None
        except InvalidOperation:
            continue
    return f"전사문에서 별도 최종 숫자({value.strip()})를 찾지 못했습니다. 원본 확인을 권장합니다."

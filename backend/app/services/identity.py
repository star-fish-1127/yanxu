import re
import unicodedata

CODE_RE = re.compile(r"^(?:HK[.:\s]?)?(\d{1,5})(?:\.HK)?$")


def normalize_text(value: str) -> str:
    return unicodedata.normalize("NFKC", value or "").strip()


def normalize_alias(value: str) -> str:
    return "".join(normalize_text(value).lower().split())


def normalize_code(value: str) -> str:
    match = CODE_RE.match(normalize_text(value).upper())
    if not match:
        return ""
    number = int(match.group(1))
    return f"{number:05d}" if number else ""

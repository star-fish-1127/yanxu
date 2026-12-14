"""Shared redaction for text, URLs and nested JSON-compatible values."""
import re

SENSITIVE = r'(?:api[_-]?key|access_token|refresh_token|em_api_key|password|secret|token|authorization|cookie|set-cookie)'
ASSIGNMENT = re.compile(
    r'(?i)(["\']?' + SENSITIVE + r'["\']?\s*[:=]\s*)("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[^\s,;}"\']+)')
AUTHORIZATION = re.compile(r'(?i)(\bAuthorization\s*:\s*(?:Bearer|Basic)\s+)[A-Za-z0-9._~+/=-]+')
COOKIE = re.compile(r'(?i)(\b(?:Set-)?Cookie\s*:\s*)[^\r\n]+')
CLI_SECRET = re.compile(r'(?i)((?:--(?:api[_-]?key|access_token|refresh_token|password|secret|token))\s+)[^\s]+')
CLI_OPTION = re.compile(r'(?i)^--(?:api[_-]?key|access_token|refresh_token|password|secret|token)$')
URL_PASSWORD = re.compile(r'([A-Za-z][A-Za-z0-9+.-]*://[^:/\s"\']+:)[^@/\s"\']+(@)')
SENSITIVE_KEYS = re.compile(r'^(?:api[_-]?key|access_token|refresh_token|em_api_key|password|secret|token|authorization|cookie|set-cookie)$', re.I)


def redact_text(value):
    text = str(value)
    text = URL_PASSWORD.sub(r'\1<redacted>\2', text)
    text = AUTHORIZATION.sub(r'\1<redacted>', text)
    text = COOKIE.sub(r'\1<redacted>', text)
    text = CLI_SECRET.sub(r'\1<redacted>', text)

    def assignment(match):
        prefix, secret = match.groups()
        if secret.startswith('"'):
            replacement = '"<redacted>"'
        elif secret.startswith("'"):
            replacement = "'<redacted>'"
        else:
            replacement = '<redacted>'
        return prefix + replacement

    return ASSIGNMENT.sub(assignment, text)


def redact(value):
    """Recursively redact nested values while preserving ordinary diagnostic fields."""
    if isinstance(value, dict):
        return {key: ('<redacted>' if SENSITIVE_KEYS.fullmatch(str(key)) else redact(item))
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        cleaned = []
        redact_next = False
        for item in value:
            if redact_next:
                cleaned.append('<redacted>')
                redact_next = False
            else:
                cleaned.append(redact(item))
                redact_next = isinstance(item, str) and bool(CLI_OPTION.fullmatch(item))
        return type(value)(cleaned)
    if isinstance(value, str):
        return redact_text(value)
    return value

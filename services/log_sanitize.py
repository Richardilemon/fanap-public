"""
Log-injection defence (F-18): strip newlines/control chars from
user-controlled strings before they reach the logger, so a crafted value
can't forge extra log lines or smuggle terminal escapes.
"""


def safe_log(value, max_len: int = 200) -> str:
    """Return a single-line, length-capped representation of a user value."""
    s = str(value)
    for ch in ('\r', '\n', '\t', '\x1b'):
        s = s.replace(ch, ' ')
    return s[:max_len]

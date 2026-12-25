"""
Secret sanitizer — strips sensitive values from dicts/strings before
they reach audit logs, error messages, or API responses.
"""

import re
from typing import Any

# Keys whose values should always be redacted (case-insensitive match)
_SENSITIVE_KEY_PATTERNS = re.compile(
    r"(key|token|password|secret|api_key|apikey|credential|auth|bearer)",
    re.IGNORECASE,
)

# String patterns that look like known secret formats
_STRING_PATTERNS = [
    (re.compile(r"sk-ant-[A-Za-z0-9_\-]+"), "[REDACTED-ANTHROPIC-KEY]"),
    (re.compile(r"Bearer [^\s\"']+"), "Bearer [REDACTED]"),
    (re.compile(r"token=[^\s\"'&]+"), "token=[REDACTED]"),
    (re.compile(r"password=[^\s\"'&]+"), "password=[REDACTED]"),
]


class SecretSanitizer:
    """Recursively sanitize dicts/lists/strings to remove secrets."""

    def sanitize(self, obj: Any, keep_numbers: bool = False) -> Any:
        """keep_numbers: leave numeric values alone whatever their key is called, for
        metric data, where names like keyspace_hits are readings and not secrets."""
        if isinstance(obj, dict):
            return {k: self._sanitize_value(k, v, keep_numbers) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [self.sanitize(v, keep_numbers) for v in obj]
        if isinstance(obj, str):
            return self.scrub_string(obj)
        return obj

    def _sanitize_value(self, key: str, value: Any, keep_numbers: bool = False) -> Any:
        if isinstance(key, str) and _SENSITIVE_KEY_PATTERNS.search(key):
            if not (keep_numbers and isinstance(value, (int, float))):
                return "[REDACTED]"
        return self.sanitize(value, keep_numbers)

    def scrub_string(self, s: str) -> str:
        for pattern, replacement in _STRING_PATTERNS:
            s = pattern.sub(replacement, s)
        return s


# Module-level singleton
sanitizer = SecretSanitizer()

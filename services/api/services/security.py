import logging
import re
import threading
import time
from collections import defaultdict, deque
from typing import Any, Deque, Dict, List, Optional, Tuple

from packages.contracts.policy import PrivacyRedaction

# ---------------------------------------------------------------------------
# Sensitive Pattern Redaction (Tokens, Keys, PII, Raw Resumes)
# ---------------------------------------------------------------------------

_SECRET_PATTERNS: List[Tuple[re.Pattern[str], str, str]] = [
    (re.compile(r"\bgsk_[A-Za-z0-9]{12,}\b"), "token", "[REDACTED_GROQ_KEY]"),
    (re.compile(r"\btvly-[A-Za-z0-9_-]{12,}\b"), "token", "[REDACTED_TAVILY_KEY]"),
    (re.compile(r"\bhf_[A-Za-z0-9]{12,}\b"), "token", "[REDACTED_HF_KEY]"),
    (
        re.compile(r"(Bearer\s+)[A-Za-z0-9._-]{10,}", re.IGNORECASE),
        "token",
        r"\1[REDACTED_TOKEN]",
    ),
    (
        re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
        "ssn",
        "[REDACTED_SSN]",
    ),
    (
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "email",
        "[REDACTED_EMAIL]",
    ),
    (
        re.compile(r"(?<!\d)(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)"),
        "phone",
        "[REDACTED_PHONE]",
    ),
]

_SENSITIVE_KEY_TYPES: Dict[str, str] = {
    "password": "token",
    "passwd": "token",
    "secret": "token",
    "api_key": "token",
    "apikey": "token",
    "groq_api_key": "token",
    "tavily_api_key": "token",
    "hf_token": "token",
    "access_token": "token",
    "refresh_token": "token",
    "authorization": "token",
    "raw_resume_text": "resume",
    "raw_text": "resume",
    "ssn": "ssn",
    "phone": "phone",
    "email": "email",
}


def redact_sensitive_text(text: str) -> Tuple[str, List[PrivacyRedaction]]:
    """
    Scrub API tokens, bearer headers, emails, phone numbers, and SSNs from free text.
    Returns (redacted_text, redactions_recorded).
    """
    if not text:
        return text, []

    redacted = text
    redactions: List[PrivacyRedaction] = []
    for pattern, r_type, replacement in _SECRET_PATTERNS:
        matches = pattern.findall(redacted)
        if matches:
            redacted = pattern.sub(replacement, redacted)
            preview = replacement if not replacement.startswith(r"\1") else "Bearer [REDACTED_TOKEN]"
            redactions.append(
                PrivacyRedaction(
                    field_name="text",
                    redaction_type=r_type,
                    redacted_preview=preview,
                )
            )
    return redacted, redactions


def sanitize_for_log(value: Any, path: str = "root", _depth: int = 0) -> Tuple[Any, List[PrivacyRedaction]]:
    """
    Recursively sanitize nested dicts/lists/strings prior to logging or audit persistence.
    Truncates/masks raw resume text blobs, credentials, and PII fields.
    """
    if _depth > 8:
        return "[TRUNCATED]", []

    if isinstance(value, dict):
        sanitized: Dict[str, Any] = {}
        redactions: List[PrivacyRedaction] = []
        for k, v in value.items():
            key_lower = str(k).lower()
            child_path = f"{path}.{k}"
            if key_lower in _SENSITIVE_KEY_TYPES and v not in (None, "", []):
                r_type = _SENSITIVE_KEY_TYPES[key_lower]
                if r_type == "resume":
                    length = len(str(v))
                    sanitized[k] = f"[REDACTED_RESUME_TEXT:{length}_chars]"
                else:
                    sanitized[k] = f"[REDACTED_{r_type.upper()}]"
                redactions.append(
                    PrivacyRedaction(
                        field_name=child_path,
                        redaction_type=r_type,
                        redacted_preview=str(sanitized[k]),
                    )
                )
            else:
                clean_child, child_redactions = sanitize_for_log(v, path=child_path, _depth=_depth + 1)
                sanitized[k] = clean_child
                redactions.extend(child_redactions)
        return sanitized, redactions

    if isinstance(value, list):
        clean_list: List[Any] = []
        redactions = []
        for idx, item in enumerate(value):
            clean_item, item_redactions = sanitize_for_log(item, path=f"{path}[{idx}]", _depth=_depth + 1)
            clean_list.append(clean_item)
            redactions.extend(item_redactions)
        return clean_list, redactions

    if isinstance(value, str):
        clean_str, text_redactions = redact_sensitive_text(value)
        for r in text_redactions:
            r.field_name = path
        return clean_str, text_redactions

    return value, []


class PrivacyRedactionFilter(logging.Filter):
    """Logging filter that scrubs secrets, tokens, and PII from all log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            scrubbed, _ = redact_sensitive_text(rendered)
            record.msg = scrubbed
            record.args = ()
        except Exception:
            pass
        return True


def install_log_redaction_filter() -> None:
    """Attach PrivacyRedactionFilter idempotently to root and agentflow loggers."""
    for logger_name in ("", "agentflow", "uvicorn.access", "uvicorn.error"):
        target_logger = logging.getLogger(logger_name)
        if not any(isinstance(f, PrivacyRedactionFilter) for f in target_logger.filters):
            target_logger.addFilter(PrivacyRedactionFilter())


# ---------------------------------------------------------------------------
# Sliding-Window Rate Limiter
# ---------------------------------------------------------------------------


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter keyed by client/user + tier."""

    def __init__(self, general_rpm: int = 120, llm_rpm: int = 30, window_seconds: int = 60):
        self.general_rpm = general_rpm
        self.llm_rpm = llm_rpm
        self.window_seconds = window_seconds
        self._buckets: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check_and_record(
        self,
        key: str,
        *,
        is_llm_route: bool = False,
        now: Optional[float] = None,
    ) -> Tuple[bool, int, int]:
        """
        Check whether `key` is within its RPM allowance and record the hit if allowed.
        Returns (allowed, remaining, retry_after_seconds).
        """
        limit = self.llm_rpm if is_llm_route else self.general_rpm
        current = time.monotonic() if now is None else now
        cutoff = current - self.window_seconds

        with self._lock:
            bucket = self._buckets[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= limit:
                retry_after = max(1, int(bucket[0] + self.window_seconds - current) + 1)
                return False, 0, retry_after

            bucket.append(current)
            remaining = max(0, limit - len(bucket))
            return True, remaining, 0

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


# ---------------------------------------------------------------------------
# Model Request & Token Budget Guard
# ---------------------------------------------------------------------------


class BudgetExceededError(RuntimeError):
    """Raised when a user or workspace exceeds its daily LLM request or token budget."""


class ModelBudgetTracker:
    """Tracks daily LLM token & request budgets per user with deterministic accounting."""

    def __init__(
        self,
        daily_token_limit: int = 500_000,
        daily_request_limit: int = 250,
    ):
        self.daily_token_limit = daily_token_limit
        self.daily_request_limit = daily_request_limit
        self._usage: Dict[str, Dict[str, int]] = {}
        self._day_bucket: str = ""
        self._lock = threading.Lock()

    @staticmethod
    def _today_key() -> str:
        return time.strftime("%Y-%m-%d", time.gmtime())

    def _roll_day_if_needed(self) -> None:
        today = self._today_key()
        if self._day_bucket != today:
            self._usage.clear()
            self._day_bucket = today

    @staticmethod
    def estimate_tokens(text: str) -> int:
        if not text:
            return 0
        return max(1, len(text) // 4)

    def can_consume(self, user_id: str, estimated_prompt_tokens: int = 0) -> Tuple[bool, Optional[str]]:
        key = user_id or "global"
        with self._lock:
            self._roll_day_if_needed()
            entry = self._usage.get(key, {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0})
            if entry["requests"] >= self.daily_request_limit:
                return False, f"Daily LLM request limit ({self.daily_request_limit}) reached."
            total_tokens = entry["prompt_tokens"] + entry["completion_tokens"] + estimated_prompt_tokens
            if total_tokens > self.daily_token_limit:
                return False, f"Daily LLM token budget ({self.daily_token_limit}) exceeded."
            return True, None

    def record_usage(
        self,
        user_id: str,
        prompt_tokens: int,
        completion_tokens: int,
    ) -> Dict[str, int]:
        key = user_id or "global"
        with self._lock:
            self._roll_day_if_needed()
            entry = self._usage.setdefault(
                key,
                {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0},
            )
            entry["requests"] += 1
            entry["prompt_tokens"] += max(0, prompt_tokens)
            entry["completion_tokens"] += max(0, completion_tokens)
            return dict(entry)

    def get_summary(self, user_id: str) -> Dict[str, Any]:
        key = user_id or "global"
        with self._lock:
            self._roll_day_if_needed()
            entry = self._usage.get(key, {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0})
            total_tokens = entry["prompt_tokens"] + entry["completion_tokens"]
            return {
                "user_id": key,
                "date_utc": self._day_bucket or self._today_key(),
                "requests_used": entry["requests"],
                "daily_request_limit": self.daily_request_limit,
                "prompt_tokens_used": entry["prompt_tokens"],
                "completion_tokens_used": entry["completion_tokens"],
                "total_tokens_used": total_tokens,
                "daily_token_limit": self.daily_token_limit,
                "remaining_tokens": max(0, self.daily_token_limit - total_tokens),
                "remaining_requests": max(0, self.daily_request_limit - entry["requests"]),
            }

    def reset(self) -> None:
        with self._lock:
            self._usage.clear()
            self._day_bucket = ""


default_rate_limiter = SlidingWindowRateLimiter()
default_model_budget = ModelBudgetTracker()

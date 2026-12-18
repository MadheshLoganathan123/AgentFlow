import json
import logging
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from services.api.main import app
from services.api.services.groq_client import GroqClient
from services.api.services.security import (
    ModelBudgetTracker,
    PrivacyRedactionFilter,
    SlidingWindowRateLimiter,
    default_model_budget,
    default_rate_limiter,
    redact_sensitive_text,
    sanitize_for_log,
)


def test_redact_sensitive_text_masks_secrets_and_pii():
    """Verify API keys, bearer headers, emails, phones, and SSNs are masked."""
    sample = (
        "Using key gsk_AbCdEf1234567890, tvly-dev-AbCdEf123456, "
        "hf_AbCdEf1234567890, Authorization: Bearer my_secret_jwt_12345. "
        "Candidate jane.doe@example.com, phone (415) 555-0199, SSN 123-45-6789."
    )
    redacted, items = redact_sensitive_text(sample)

    assert "gsk_AbCdEf1234567890" not in redacted
    assert "tvly-dev-AbCdEf123456" not in redacted
    assert "hf_AbCdEf1234567890" not in redacted
    assert "my_secret_jwt_12345" not in redacted
    assert "jane.doe@example.com" not in redacted
    assert "(415) 555-0199" not in redacted
    assert "123-45-6789" not in redacted
    assert "[REDACTED_GROQ_KEY]" in redacted
    assert "[REDACTED_TAVILY_KEY]" in redacted
    assert "[REDACTED_HF_KEY]" in redacted
    assert "[REDACTED_EMAIL]" in redacted
    assert "[REDACTED_PHONE]" in redacted
    assert "[REDACTED_SSN]" in redacted
    assert len(items) >= 6


def test_sanitize_for_log_scrubs_resumes_and_credentials():
    """Verify recursive dict sanitization masks resume blobs and credential keys."""
    payload = {
        "user_id": "usr_demo_01",
        "password": "super-secret-password",
        "raw_resume_text": "Alex Rivera Senior Backend Engineer 6 years Python",
        "nested": {
            "groq_api_key": "gsk_AbCdEf1234567890",
            "note": "Contact alex@example.com for details",
        },
    }
    clean, redactions = sanitize_for_log(payload)

    assert clean["user_id"] == "usr_demo_01"
    assert clean["password"] == "[REDACTED_TOKEN]"
    assert clean["raw_resume_text"].startswith("[REDACTED_RESUME_TEXT:")
    assert clean["nested"]["groq_api_key"] == "[REDACTED_TOKEN]"
    assert "alex@example.com" not in clean["nested"]["note"]
    assert len(redactions) >= 4


def test_privacy_redaction_logging_filter():
    """Verify PrivacyRedactionFilter scrubs secrets before log emission."""
    filt = PrivacyRedactionFilter()
    record = logging.LogRecord(
        name="agentflow.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Request token=%s email=%s",
        args=("gsk_SecretToken123456", "alice@example.com"),
        exc_info=None,
    )
    assert filt.filter(record) is True
    assert "gsk_SecretToken123456" not in record.msg
    assert "alice@example.com" not in record.msg
    assert "[REDACTED_GROQ_KEY]" in record.msg
    assert "[REDACTED_EMAIL]" in record.msg


def test_sliding_window_rate_limiter_unit_and_middleware():
    """Verify rate limiter permits normal bursts and rejects excess traffic with 429 + CORS."""
    limiter = SlidingWindowRateLimiter(general_rpm=3, llm_rpm=2, window_seconds=60)
    assert limiter.check_and_record("u1:gen", is_llm_route=False, now=100.0)[0] is True
    assert limiter.check_and_record("u1:gen", is_llm_route=False, now=101.0)[0] is True
    assert limiter.check_and_record("u1:gen", is_llm_route=False, now=102.0)[0] is True
    allowed, remaining, retry_after = limiter.check_and_record("u1:gen", is_llm_route=False, now=103.0)
    assert allowed is False
    assert remaining == 0
    assert retry_after >= 1

    # Middleware enforcement via X-Enforce-Rate-Limit
    default_rate_limiter.reset()
    original_rpm = default_rate_limiter.general_rpm
    try:
        default_rate_limiter.general_rpm = 2
        client = TestClient(app)
        headers = {"Origin": "http://localhost:3000", "X-Enforce-Rate-Limit": "true"}
        assert client.get("/?t=1", headers=headers).status_code == 200
        assert client.get("/?t=2", headers=headers).status_code == 200
        limited = client.get("/?t=3", headers=headers)
        assert limited.status_code == 429
        assert int(limited.headers["Retry-After"]) >= 1
        assert limited.headers.get("access-control-allow-origin") == "http://localhost:3000"
    finally:
        default_rate_limiter.general_rpm = original_rpm
        default_rate_limiter.reset()


@pytest.mark.asyncio
async def test_model_budget_tracker_records_and_blocks_over_budget():
    """Verify GroqClient tracks token usage and halts live calls cleanly when daily budget is hit."""
    default_model_budget.reset()
    orig_req_limit = default_model_budget.daily_request_limit
    orig_tok_limit = default_model_budget.daily_token_limit
    try:
        tracker = ModelBudgetTracker(daily_token_limit=100, daily_request_limit=2)
        assert tracker.can_consume("usr_demo_01", 40)[0] is True
        tracker.record_usage("usr_demo_01", prompt_tokens=40, completion_tokens=30)
        assert tracker.can_consume("usr_demo_01", 40)[0] is False  # 40+30+40 > 100

        # Live GroqClient integration with default_model_budget
        default_model_budget.daily_request_limit = 1
        client = GroqClient(token="test-groq-token-000", model="qwen/qwen3.8-27b")
        mock_resp = httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "Tailored output"}}],
                "usage": {"prompt_tokens": 25, "completion_tokens": 12},
            },
        )
        with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=mock_resp)):
            out1 = await client.generate_text("Draft a cover letter paragraph.")
            assert out1 == "Tailored output"
            # Second call exceeds daily_request_limit=1 -> blocked cleanly without crashing
            out2 = await client.generate_text("Second call exceeds cap.")
            assert out2 is None

        summary = default_model_budget.get_summary("global")
        assert summary["requests_used"] == 1
        assert summary["total_tokens_used"] == 37
    finally:
        default_model_budget.daily_request_limit = orig_req_limit
        default_model_budget.daily_token_limit = orig_tok_limit
        default_model_budget.reset()


def test_cross_user_header_guard_and_security_headers():
    """Verify X-User-Id header mismatch returns 403 and responses include security headers."""
    client = TestClient(app)
    ok_res = client.get(
        "/api/v1/audit/security-summary?user_id=usr_demo_01",
        headers={"X-User-Id": "usr_demo_01", "Origin": "http://localhost:3000"},
    )
    assert ok_res.status_code == 200
    assert ok_res.headers.get("X-Content-Type-Options") == "nosniff"
    assert ok_res.headers.get("X-Frame-Options") == "DENY"
    assert ok_res.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
    assert ok_res.headers.get("Cache-Control") == "no-store"

    body = ok_res.json()
    assert body["log_redaction_active"] is True
    assert body["cross_user_header_guard_active"] is True
    assert "budget" in body
    assert "gsk_" not in json.dumps(body)

    # Mismatched X-User-Id vs query user_id -> 403 Forbidden with CORS intact
    forbidden_res = client.get(
        "/api/v1/audit/security-summary?user_id=usr_other_02",
        headers={"X-User-Id": "usr_demo_01", "Origin": "http://localhost:3000"},
    )
    assert forbidden_res.status_code == 403
    assert forbidden_res.headers.get("access-control-allow-origin") == "http://localhost:3000"

import logging

from app.log_redaction import TokenQueryRedactionFilter, redact_token_query


def test_access_log_args_redact_token_query_value() -> None:
    record = logging.LogRecord(
        "uvicorn.access", logging.INFO, __file__, 1,
        '%s - "WebSocket %s" [accepted]', ("10.0.0.5:1234", "/mobile/ws/zones/z1?token=SECRET123&x=1"), None,
    )
    assert TokenQueryRedactionFilter().filter(record)
    message = record.getMessage()
    assert "SECRET123" not in message
    assert "token=[REDACTED]&x=1" in message


def test_redaction_keeps_urls_without_token_unchanged() -> None:
    assert redact_token_query("/api/v2/ws?foo=bar") == "/api/v2/ws?foo=bar"

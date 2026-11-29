import logging
import re

_TOKEN_QUERY_PARAM = re.compile(r"(token=)[^&\s\"']+")
_REDACTED = r"\1[REDACTED]"


def redact_token_query(value: str) -> str:
    return _TOKEN_QUERY_PARAM.sub(_REDACTED, value)


class TokenQueryRedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_token_query(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(
                redact_token_query(arg) if isinstance(arg, str) else arg for arg in record.args
            )
        return True


def install_token_query_redaction(logger_name: str = "uvicorn.access") -> None:
    logger = logging.getLogger(logger_name)
    if not any(isinstance(f, TokenQueryRedactionFilter) for f in logger.filters):
        logger.addFilter(TokenQueryRedactionFilter())

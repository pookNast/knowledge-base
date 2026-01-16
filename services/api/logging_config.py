"""Structured JSON logging configuration.

Provides centralized logging configuration using python-json-logger
for consistent, machine-parseable log output across the API service.
"""

import logging
import sys
from datetime import datetime, timezone
from typing import Optional

from pythonjsonlogger import jsonlogger


# Context variable for request_id (thread-local storage)
import contextvars

request_id_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "request_id", default=None
)


class StructuredJsonFormatter(jsonlogger.JsonFormatter):
    """Custom JSON formatter with standard fields.

    Standard fields:
    - timestamp: ISO 8601 timestamp
    - level: Log level name
    - message: Log message
    - request_id: Request correlation ID (if available)
    - service: Service name
    """

    SERVICE_NAME = "engineer-team-api"

    def add_fields(self, log_record: dict, record: logging.LogRecord, message_dict: dict) -> None:
        """Add standard fields to log record."""
        super().add_fields(log_record, record, message_dict)

        # Timestamp in ISO 8601 format
        log_record["timestamp"] = datetime.now(timezone.utc).isoformat()

        # Log level
        log_record["level"] = record.levelname

        # Service name
        log_record["service"] = self.SERVICE_NAME

        # Request ID from context
        request_id = request_id_var.get()
        if request_id:
            log_record["request_id"] = request_id

        # Logger name
        log_record["logger"] = record.name

        # Source location for debugging
        if record.levelno >= logging.WARNING:
            log_record["source"] = {
                "file": record.pathname,
                "line": record.lineno,
                "function": record.funcName,
            }


def setup_logging(log_level: str = "INFO") -> logging.Logger:
    """Configure structured JSON logging.

    Args:
        log_level: Logging level (DEBUG, INFO, WARNING, ERROR, CRITICAL)

    Returns:
        Configured root logger
    """
    # Get numeric level
    numeric_level = getattr(logging, log_level.upper(), logging.INFO)

    # Create formatter
    formatter = StructuredJsonFormatter(
        fmt="%(timestamp)s %(level)s %(name)s %(message)s"
    )

    # Configure stream handler
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)
    handler.setLevel(numeric_level)

    # Configure root logger
    root_logger = logging.getLogger()
    root_logger.setLevel(numeric_level)

    # Remove existing handlers to avoid duplicate logs
    root_logger.handlers.clear()
    root_logger.addHandler(handler)

    # Suppress noisy third-party loggers
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    return root_logger


def get_logger(name: str) -> logging.Logger:
    """Get a logger with the given name.

    Args:
        name: Logger name (typically __name__)

    Returns:
        Configured logger instance
    """
    return logging.getLogger(name)


def set_request_id(request_id: str) -> None:
    """Set request ID in context for correlation.

    Args:
        request_id: Unique request identifier
    """
    request_id_var.set(request_id)


def clear_request_id() -> None:
    """Clear request ID from context."""
    request_id_var.set(None)

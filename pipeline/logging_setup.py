"""JSON logging. On Cloud Run a JSON line on stdout becomes a structured Cloud Logging entry: `severity` and
`message` are special fields, every other key lands in jsonPayload and can be used in log-based metrics."""
import json
import logging
import sys
from datetime import datetime, timezone

_RESERVED = set(logging.LogRecord("x", 0, "", 0, "", (), None).__dict__) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {"severity": record.levelname if record.levelname != "WARN" else "WARNING",
                 "message": record.getMessage(),
                 "time": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
                 "logger": record.name}
        entry.update({k: v for k, v in record.__dict__.items() if k not in _RESERVED and not k.startswith("_")})
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def setup_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)

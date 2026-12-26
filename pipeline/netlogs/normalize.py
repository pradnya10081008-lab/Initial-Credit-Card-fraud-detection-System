"""Detect the format of an incoming log payload and return normalised NetworkEvents."""
import json
import logging

from pipeline.netlogs import cloud_armor, syslog, vpc
from pipeline.netlogs.model import NetworkEvent

log = logging.getLogger("pipeline.netlogs")


def parse_entry(entry: dict) -> NetworkEvent | None:
    """A Cloud Logging LogEntry (what a log sink delivers to Pub/Sub)."""
    payload = entry.get("jsonPayload") or {}
    log_name = entry.get("logName", "")
    resource = (entry.get("resource") or {}).get("type", "")
    if "enforcedSecurityPolicy" in payload or "previewSecurityPolicy" in payload or resource == "http_load_balancer":
        return cloud_armor.parse(entry)
    if "connection" in payload or "firewall" in log_name or "vpc_flows" in log_name:
        return vpc.parse(entry)
    if entry.get("textPayload"):
        return syslog.parse_line(entry["textPayload"])
    return None


def parse_payload(data) -> list[NetworkEvent]:
    """bytes / str / dict -> events. Unrecognised content yields an empty list (it is logged, never raised)."""
    try:
        if isinstance(data, (bytes, bytearray)):
            data = data.decode("utf-8", errors="replace")
        if isinstance(data, dict):
            event = parse_entry(data)
            return [event] if event else []
        text = str(data).strip()
        if text.startswith("{") or text.startswith("["):
            parsed = json.loads(text)
            entries = parsed if isinstance(parsed, list) else [parsed]
            return [e for e in (parse_entry(x) for x in entries if isinstance(x, dict)) if e]
        return [e for e in (syslog.parse_line(line) for line in text.splitlines()) if e]
    except (ValueError, KeyError) as exc:
        log.warning("unparseable network log", extra={"event": "netlog_unparseable", "error": type(exc).__name__})
        return []

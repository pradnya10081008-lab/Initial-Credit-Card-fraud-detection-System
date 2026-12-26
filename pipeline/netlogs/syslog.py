"""Syslog lines from external firewalls (iptables / UFW key=value style, and generic `src=... dst=... action=...`).

Supported framing: RFC 3164 (`<134>Nov 26 10:15:32 host ...`), RFC 5424 (`<134>1 2026-11-26T10:15:32Z host ...`) or none.
Lines without a source IP are not firewall events and are skipped."""
import ipaddress
import re
from datetime import datetime, timezone

from pipeline.netlogs.model import NetworkEvent

_PRI = re.compile(r"^<(\d{1,3})>(\d\s)?")
_RFC3164 = re.compile(r"^(?P<mon>[A-Z][a-z]{2})\s+(?P<day>\d{1,2})\s+(?P<time>\d{2}:\d{2}:\d{2})\s+(?P<rest>.*)$")
_ISO = re.compile(r"^(?P<ts>\d{4}-\d{2}-\d{2}T[\d:.]+(?:Z|[+-]\d{2}:\d{2})?)\s+(?P<rest>.*)$")
_KV = re.compile(r"(\w+)=(\S+)")
_DENY_WORDS = re.compile(r"\b(BLOCK|DROP|DENY|DENIED|REJECT)\b", re.I)
_MONTHS = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}


def _valid_ip(value):
    try:
        return str(ipaddress.ip_address(value))
    except (ValueError, TypeError):
        return None


def parse_line(line: str, *, now: datetime | None = None) -> NetworkEvent | None:
    now = now or datetime.now(timezone.utc)
    text = line.strip()
    if not text:
        return None
    text = _PRI.sub("", text, count=1)
    when, rest = None, text
    iso = _ISO.match(text)
    old = _RFC3164.match(text)
    if iso:
        when, rest = datetime.fromisoformat(iso["ts"].replace("Z", "+00:00")), iso["rest"]
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
    elif old and old["mon"] in _MONTHS:
        h, m, s = map(int, old["time"].split(":"))
        year = now.year
        when = datetime(year, _MONTHS[old["mon"]], int(old["day"]), h, m, s, tzinfo=timezone.utc)
        if (when - now).days > 1:                       # RFC 3164 has no year: "Dec 31" read in January is last year's
            when = when.replace(year=year - 1)
        rest = old["rest"]
    kv = {k.lower(): v for k, v in _KV.findall(rest)}
    src = _valid_ip(kv.get("src") or kv.get("srcip") or kv.get("src_ip"))
    if not src:
        return None
    dst = _valid_ip(kv.get("dst") or kv.get("dstip") or kv.get("dst_ip"))
    verdict = (kv.get("action") or "").lower()
    if verdict in {"deny", "drop", "block", "blocked", "reject"} or _DENY_WORDS.search(rest):
        action = "DENY"
    elif verdict in {"allow", "accept", "pass", "permit"}:
        action = "ALLOW"
    else:
        action = "UNKNOWN"
    port = kv.get("dpt") or kv.get("dstport") or kv.get("dport")
    return NetworkEvent(event_time=when or now, source="syslog", action=action, src_ip=src, dst_ip=dst,
                        dst_port=int(port) if port and port.isdigit() else None,
                        protocol=(kv.get("proto") or kv.get("protocol") or "").upper() or None,
                        rule=kv.get("policyid") or kv.get("rule") or ("ufw" if "UFW" in rest else None),
                        raw={"line_sample": rest[:200]})

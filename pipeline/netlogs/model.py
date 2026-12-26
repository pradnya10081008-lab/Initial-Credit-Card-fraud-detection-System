"""The normalised network event every parser produces."""
import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime

ACTIONS = {"ALLOW", "DENY", "THROTTLE", "PREVIEW_DENY", "UNKNOWN"}
SOURCES = {"cloud_armor", "vpc_firewall", "vpc_flow", "syslog"}
PROTOCOLS = {1: "ICMP", 6: "TCP", 17: "UDP", 47: "GRE", 50: "ESP"}


@dataclass
class NetworkEvent:
    event_time: datetime
    source: str
    action: str
    src_ip: str | None = None          # the REMOTE party (the client for inbound traffic)
    dst_ip: str | None = None
    dst_port: int | None = None
    protocol: str | None = None
    rule: str | None = None
    country: str | None = None
    bytes: int | None = None
    raw: dict = field(default_factory=dict)
    insert_id: str | None = None

    def __post_init__(self):
        if self.source not in SOURCES or self.action not in ACTIONS:
            raise ValueError(f"bad network event: source={self.source!r} action={self.action!r}")

    @property
    def event_key(self) -> str:
        basis = "|".join(str(x) for x in (self.source, self.insert_id or "", self.event_time.isoformat(), self.src_ip,
                                          self.dst_ip, self.dst_port, self.action, self.rule))
        return hashlib.sha256(basis.encode()).hexdigest()

    def to_record(self) -> dict:
        return {"event_key": self.event_key, "event_time": self.event_time, "source": self.source, "src_ip": self.src_ip,
                "dst_ip": self.dst_ip, "dst_port": self.dst_port, "protocol": self.protocol, "action": self.action,
                "rule": self.rule, "country": self.country, "bytes": self.bytes,
                "raw": json.loads(json.dumps(self.raw, default=str))}

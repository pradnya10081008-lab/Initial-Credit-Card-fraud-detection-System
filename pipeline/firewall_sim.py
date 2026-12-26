"""SIMULATED firewall events for the local demonstration.

Every event produced here is stored with is_simulated = true and shown on the Firewall page as SIMULATED. They are generated
to look like WAF/firewall decisions so the monitoring page can be tried, but they describe no real network activity.
The source addresses are from RFC 5737 documentation ranges (203.0.113.0/24, 198.51.100.0/24), which are reserved for
examples and cannot be real hosts. Never mark these as REAL.

Real firewall events come only from the configured Cloud Armor / VPC / syslog sources (pipeline/netlogs). This module
never claims to be one of them.
"""
import random
from datetime import datetime, timedelta, timezone

import sqlalchemy as sa

from pipeline.netlogs.model import NetworkEvent

DOC_NETS = ["203.0.113.", "198.51.100."]     # RFC 5737 documentation addresses: not real hosts
RULES = ["demo-waf-sqli#1000", "demo-waf-xss#1010", "demo-rate-limit#2000", "demo-allow-https#3000"]


def make_events(n: int, *, now: datetime | None = None, rng: random.Random | None = None) -> list[NetworkEvent]:
    rng = rng or random.Random()
    now = now or datetime.now(timezone.utc)
    events = []
    for i in range(n):
        src = f"{rng.choice(DOC_NETS)}{rng.randrange(1, 255)}"
        rule = rng.choice(RULES)
        if rule.endswith("#3000"):
            action = "ALLOW"
        elif rule.endswith("#2000"):
            action = "THROTTLE"
        else:
            action = "DENY"
        events.append(NetworkEvent(
            event_time=now - timedelta(seconds=rng.randrange(0, 600)),
            source="cloud_armor", action=action, src_ip=src, dst_ip="10.0.0.10", dst_port=443,
            protocol="HTTPS", rule=rule, raw={"simulated": True, "seq": i}, insert_id=f"sim-{now:%H%M%S}-{i}"))
    return events


def store(engine, events: list[NetworkEvent]) -> int:
    """Store simulated events with is_simulated = true. Duplicates are ignored by the event key."""
    if not events:
        return 0
    records = []
    for e in events:
        rec = e.to_record()
        rec["is_simulated"] = True
        records.append(rec)
    with engine.begin() as c:
        res = c.execute(sa.text(
            "INSERT INTO network_events (event_key, event_time, source, src_ip, dst_ip, dst_port, protocol, action, rule, "
            "country, bytes, raw, is_simulated) VALUES (:event_key, :event_time, :source, CAST(:src_ip AS inet), "
            "CAST(:dst_ip AS inet), :dst_port, :protocol, :action, :rule, :country, :bytes, CAST(:raw AS jsonb), true) "
            "ON CONFLICT (event_key) DO NOTHING"),
            [{**r, "raw": __import__("json").dumps(r["raw"]), "src_ip": r["src_ip"], "dst_ip": r["dst_ip"]} for r in records])
        return res.rowcount or 0

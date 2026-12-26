"""VPC Firewall Rules Logging (has an allow/deny disposition) and VPC Flow Logs (sampled traffic, no verdict).

`src_ip` is always the REMOTE party: the client for INGRESS traffic and the server for EGRESS traffic."""
from datetime import datetime

from pipeline.netlogs.model import PROTOCOLS, NetworkEvent


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def parse(entry: dict) -> NetworkEvent | None:
    p = entry.get("jsonPayload") or {}
    c = p.get("connection") or {}
    if not c:
        return None
    client, server = c.get("client_ip") or c.get("src_ip"), c.get("server_ip") or c.get("dest_ip")
    sport_dst = c.get("server_port") if c.get("server_port") is not None else c.get("dest_port")
    when = entry.get("timestamp") or p.get("start_time")
    if not when or not (client or server):
        return None
    proto = c.get("protocol")
    proto = PROTOCOLS.get(proto, str(proto)) if isinstance(proto, int) else proto
    details = p.get("rule_details") or {}
    if "disposition" in p:                                             # Firewall Rules Logging
        action = {"ALLOWED": "ALLOW", "DENIED": "DENY"}.get(str(p["disposition"]).upper(), "UNKNOWN")
        direction = (details.get("direction") or "INGRESS").upper()
        remote = client if direction == "INGRESS" else server
        local = server if direction == "INGRESS" else client
        ref = details.get("reference", "firewall")
        return NetworkEvent(event_time=_ts(when), source="vpc_firewall", action=action, src_ip=remote, dst_ip=local,
                            dst_port=sport_dst, protocol=proto, rule=f"{ref.split('/')[-1]}#{details.get('priority', '?')}",
                            country=(p.get("remote_location") or {}).get("country"),
                            raw={"direction": direction, "rule": ref}, insert_id=entry.get("insertId"))
    return NetworkEvent(event_time=_ts(when), source="vpc_flow", action="ALLOW", src_ip=client, dst_ip=server,
                        dst_port=sport_dst, protocol=proto, bytes=p.get("bytes_sent"),
                        raw={"reporter": p.get("reporter")}, insert_id=entry.get("insertId"))

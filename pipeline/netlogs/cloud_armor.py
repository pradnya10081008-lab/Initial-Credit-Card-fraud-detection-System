"""Cloud Armor / external HTTP(S) load balancer request logs (LogEntry JSON delivered by a Cloud Logging sink)."""
from datetime import datetime

from pipeline.netlogs.model import NetworkEvent


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def parse(entry: dict) -> NetworkEvent | None:
    payload = entry.get("jsonPayload") or {}
    enforced = payload.get("enforcedSecurityPolicy") or {}
    preview = payload.get("previewSecurityPolicy") or {}
    policy = enforced or preview
    request = entry.get("httpRequest") or {}
    if not policy or not request.get("remoteIp") or not entry.get("timestamp"):
        return None
    outcome = (policy.get("outcome") or "").upper()
    configured = (policy.get("configuredAction") or "").upper()
    if enforced:
        if configured in {"THROTTLE", "RATE_BASED_BAN"} and outcome != "ACCEPT":
            action = "THROTTLE"
        elif outcome == "DENY":
            action = "DENY"
        else:
            action = "ALLOW"
    else:
        action = "PREVIEW_DENY" if outcome == "DENY" else "ALLOW"
    rule = f"{policy.get('name', 'policy')}#{policy.get('priority', '?')}"
    return NetworkEvent(event_time=_ts(entry["timestamp"]), source="cloud_armor", action=action, src_ip=request["remoteIp"],
                        dst_ip=request.get("serverIp"), dst_port=443, protocol="HTTPS", rule=rule,
                        raw={"status": request.get("status"), "method": request.get("requestMethod"),
                             "status_details": payload.get("statusDetails"),
                             "expr_ids": policy.get("preconfiguredExprIds")},      # no URL / user agent: may hold personal data
                        insert_id=entry.get("insertId"))

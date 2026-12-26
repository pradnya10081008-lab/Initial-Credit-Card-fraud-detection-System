"""Fraud alerting. Two channels, both free of personal data (no IP, no account, no raw payload):
  1. A structured log line with event="fraud_alert". Terraform turns these into a log-based metric and an alert policy in
     Cloud Monitoring (email / chat / pager through notification channels).
  2. Optionally a Pub/Sub message (FRAUD_ALERT_TOPIC) so other systems can react (ticketing, case management).
A failure to alert is logged but never rolls back ingestion: the transaction and its flag are already safely stored."""
import json
import logging

log = logging.getLogger("pipeline.alerts")


def emit_fraud_alerts(flags: list[dict], *, model_version: str, source: str, publisher=None, topic: str | None = None) -> int:
    sent = 0
    for f in flags:
        level = logging.ERROR if f["severity"] == "critical" else logging.WARNING
        log.log(level, "fraud alert", extra={"event": "fraud_alert", "alert_severity": f["severity"], "txn_id": f["txn_id"],
                                              "probability": round(float(f["probability"]), 4),
                                              "model_version": model_version, "source": source})
        sent += 1
        if publisher is not None and topic:
            try:
                payload = {"txn_id": f["txn_id"], "probability": round(float(f["probability"]), 4),
                           "severity": f["severity"], "model_version": model_version, "source": source}
                publisher.publish(topic, json.dumps(payload).encode(), event="fraud_alert", severity=f["severity"]).result(timeout=10)
            except Exception as exc:
                log.error("could not publish fraud alert", extra={"event": "fraud_alert_publish_failed", "error": type(exc).__name__})
    return sent


def make_publisher(topic_name: str | None):
    """Returns (publisher, full_topic_path) or (None, None) when alert publishing is not configured."""
    if not topic_name:
        return None, None
    from google.cloud import pubsub_v1
    publisher = pubsub_v1.PublisherClient()
    return publisher, topic_name if topic_name.startswith("projects/") else None

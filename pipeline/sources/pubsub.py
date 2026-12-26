"""Pub/Sub source (scheduled synchronous pull) and the shared message decoder used by the push endpoint too.

Acknowledgement happens only AFTER the database commit, so a crash redelivers the messages and the unique txn_key
makes the redelivery harmless (at-least-once delivery + idempotent writes = effectively once)."""
import json
import logging

import pandas as pd

from pipeline.sources.base import PulledBatch, Source

log = logging.getLogger("pipeline.sources.pubsub")
MAX_RECORDS_PER_MESSAGE = 1000


def decode_transactions(data: bytes | str) -> list[dict]:
    """A message may hold one JSON object, a JSON array, {"transactions": [...]}, or JSON Lines. Raises ValueError."""
    text = data.decode("utf-8") if isinstance(data, bytes) else data
    text = text.strip()
    if not text:
        raise ValueError("empty message")
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        parsed = [json.loads(line) for line in text.splitlines() if line.strip()]     # JSON Lines
    if isinstance(parsed, dict):
        parsed = parsed.get("transactions", [parsed])
    if not isinstance(parsed, list) or not all(isinstance(r, dict) for r in parsed):
        raise ValueError("message must contain JSON objects")
    if len(parsed) > MAX_RECORDS_PER_MESSAGE:
        raise ValueError(f"too many records in one message ({len(parsed)})")
    return parsed


class PubSubPullSource(Source):
    kind = "pubsub"
    poison_on_mapping_error = True

    def __init__(self, subscription: str, *, source_id: str | None = None, client=None, max_messages: int = 100):
        self.subscription = subscription
        self.source_id = source_id or f"pubsub:{subscription.split('/')[-1]}"
        self.max_messages = max_messages
        if client is None:
            from google.cloud import pubsub_v1
            client = pubsub_v1.SubscriberClient()
        self.client = client

    def pull(self, cursor, limit):
        try:
            response = self.client.pull(request={"subscription": self.subscription,
                                                 "max_messages": min(limit, self.max_messages)}, timeout=15)
        except Exception as exc:
            if type(exc).__name__ in {"DeadlineExceeded", "ServiceUnavailable"}:
                return None
            raise
        received = list(response.received_messages)
        if not received:
            return None
        records, rejects, ack_ids = [], [], []
        for item in received:
            ack_ids.append(item.ack_id)
            try:
                records.extend(decode_transactions(item.message.data))
            except ValueError as exc:       # poison message: store it, acknowledge it, never retry forever
                rejects.append(("undecodable_message", f"{exc} (messageId={item.message.message_id})"))

        def ack():
            self.client.acknowledge(request={"subscription": self.subscription, "ack_ids": ack_ids})

        return PulledBatch(frame=pd.DataFrame(records), ack=ack, rejects=rejects)

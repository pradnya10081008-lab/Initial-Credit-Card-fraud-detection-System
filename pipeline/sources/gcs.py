"""Cloud Storage source: new objects (JSON Lines, JSON array or CSV) dropped by an upstream system into a bucket.
Read-only access (roles/storage.objectViewer): processed objects are tracked in the database, never moved or deleted."""
import io
import json
import logging

import pandas as pd

from pipeline.sources.base import PulledBatch, Source, SourceError, safe_identifier

log = logging.getLogger("pipeline.sources.gcs")
MAX_OBJECT_BYTES = 50 * 1024 * 1024


def parse_object(name: str, data: bytes) -> pd.DataFrame:
    lower = name.lower()
    if lower.endswith(".csv"):
        return pd.read_csv(io.BytesIO(data))
    if lower.endswith(".jsonl") or lower.endswith(".ndjson"):
        return pd.DataFrame([json.loads(line) for line in data.decode("utf-8").splitlines() if line.strip()])
    if lower.endswith(".json"):
        parsed = json.loads(data.decode("utf-8"))
        if isinstance(parsed, dict):
            parsed = parsed.get("transactions", [parsed])
        return pd.DataFrame(parsed)
    raise SourceError(f"Unsupported object type: {name}")


class GcsSource(Source):
    kind = "gcs"

    def __init__(self, bucket: str, prefix: str = "", *, source_id: str | None = None, client=None, is_processed=None,
                 max_bytes: int = MAX_OBJECT_BYTES):
        self.bucket = safe_identifier(bucket, "bucket")
        self.prefix = prefix
        self.source_id = source_id or f"gcs:{self.bucket}/{prefix}"
        self.is_processed = is_processed or (lambda *_: False)
        self.max_bytes = max_bytes
        if client is None:
            from google.cloud import storage
            client = storage.Client()
        self.client = client

    def _candidates(self):
        blobs = [b for b in self.client.list_blobs(self.bucket, prefix=self.prefix)
                 if b.name.lower().endswith((".csv", ".json", ".jsonl", ".ndjson"))]
        return sorted(blobs, key=lambda b: (b.updated, b.name))

    def _read(self, blob) -> PulledBatch:
        if (blob.size or 0) > self.max_bytes:
            return PulledBatch(frame=pd.DataFrame(), file=(blob.name, blob.generation, 0),
                               rejects=[("object_too_large", f"{blob.name} ({blob.size} bytes)")])
        try:
            frame = parse_object(blob.name, blob.download_as_bytes())
        except Exception as exc:     # a malformed file is recorded and skipped, it must not block newer files
            log.warning("unreadable object", extra={"event": "gcs_unreadable", "object": blob.name, "error": str(exc)})
            return PulledBatch(frame=pd.DataFrame(), file=(blob.name, blob.generation, 0),
                               rejects=[("object_unreadable", f"{blob.name}: {type(exc).__name__}")])
        return PulledBatch(frame=frame, file=(blob.name, blob.generation, len(frame)))

    def pull(self, cursor, limit):
        for blob in self._candidates():
            if not self.is_processed(self.source_id, blob.name, str(blob.generation)):
                return self._read(blob)
        return None

    def pull_range(self, state, start, end, limit):
        """Backfill: every object last updated inside [start, end), whether or not it was processed before."""
        after = tuple(state["after"]) if state and state.get("after") else None
        for blob in self._candidates():
            if not (start <= blob.updated < end):
                continue
            key = (blob.updated.isoformat(), blob.name)
            if after and key <= after:
                continue
            batch = self._read(blob)
            batch.cursor = {"after": list(key)}
            return batch
        return None

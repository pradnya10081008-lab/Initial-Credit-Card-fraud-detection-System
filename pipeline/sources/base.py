"""Common source interface. A source turns "something in Google Cloud" into batches of raw rows.

The worker owns everything after that (mapping, validation, scoring, database) so every source gets identical
de-duplication, validation and alerting. A source only has to say what to read next and how to acknowledge it.
"""
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Callable

import pandas as pd

_IDENT = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]*$")


class SourceError(RuntimeError):
    """A problem with the source itself (missing table, changed header, no permission)."""


class BackfillNotSupported(SourceError):
    pass


def safe_identifier(value: str, what: str = "identifier") -> str:
    """Table and column names cannot be bound as query parameters, so they are validated strictly instead."""
    if not value or not _IDENT.match(value):
        raise SourceError(f"Unsafe {what}: {value!r}")
    return value


@dataclass
class PulledBatch:
    frame: pd.DataFrame                              # raw rows, in the source's own column names
    cursor: dict | None = None                       # new watermark, committed in the same DB transaction as the rows
    file: tuple | None = None                        # (object_name, generation, rows) for object sources
    ack: Callable[[], None] | None = None            # called only after the database commit (Pub/Sub)
    rejects: list = field(default_factory=list)      # [(reason, payload)] for things that could not even be parsed


class Source(ABC):
    source_id: str
    kind: str
    poison_on_mapping_error = False     # True for message queues: a message that can never be mapped must not loop forever

    @abstractmethod
    def pull(self, cursor: dict | None, limit: int) -> PulledBatch | None:
        """Return the next batch after `cursor`, or None when there is nothing new."""

    def pull_range(self, state: dict | None, start, end, limit: int) -> PulledBatch | None:
        raise BackfillNotSupported(f"{self.kind} does not support time-range backfill.")

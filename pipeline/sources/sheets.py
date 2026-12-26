"""Google Sheets source. The sheet must be APPEND-ONLY with a header row: rows are read in order and the cursor is the
next row number, so editing or deleting old rows is not picked up. Share the sheet (viewer) with the service account."""
import hashlib
import logging

import pandas as pd

from pipeline.sources.base import PulledBatch, Source, SourceError, safe_identifier

log = logging.getLogger("pipeline.sources.sheets")


class SheetsSource(Source):
    kind = "sheets"

    def __init__(self, spreadsheet_id: str, *, sheet_name: str = "Transactions", header_row: int = 1,
                 source_id: str | None = None, service=None, min_filled_cells: int | None = None):
        self.spreadsheet_id = safe_identifier(spreadsheet_id, "spreadsheet id")
        self.sheet = sheet_name.replace("'", "''")
        self.header_row = header_row
        self.source_id = source_id or f"sheets:{self.spreadsheet_id}:{sheet_name}"
        self.min_filled = min_filled_cells
        if service is None:
            from googleapiclient.discovery import build
            from pipeline.gauth import sheets_credentials
            service = build("sheets", "v4", credentials=sheets_credentials(), cache_discovery=False)
        self.service = service

    def _values(self, a1: str) -> list:
        try:
            res = self.service.spreadsheets().values().get(spreadsheetId=self.spreadsheet_id, range=f"'{self.sheet}'!{a1}",
                                                           valueRenderOption="UNFORMATTED_VALUE",
                                                           dateTimeRenderOption="FORMATTED_STRING").execute()
        except Exception as exc:
            raise SourceError(f"Sheets read failed: {type(exc).__name__}: {exc}") from exc
        return res.get("values", [])

    def _read(self, next_row: int, limit: int, header_hash: str | None):
        header = (self._values(f"{self.header_row}:{self.header_row}") or [[]])[0]
        if not header:
            raise SourceError("The sheet has no header row.")
        current_hash = hashlib.sha256("|".join(map(str, header)).encode()).hexdigest()[:16]
        if header_hash and header_hash != current_hash:
            raise SourceError("The sheet header changed since the last read. Refusing to guess a new mapping.")
        rows = self._values(f"A{next_row}:ZZ{next_row + limit - 1}")
        usable = []
        for row in rows:
            filled = sum(1 for cell in row if cell not in ("", None))
            if self.min_filled and filled < self.min_filled:
                log.warning("incomplete row: waiting for it to be completed", extra={"event": "sheet_incomplete_row",
                            "source_id": self.source_id, "row": next_row + len(usable)})
                break           # do not move past a half-typed row
            usable.append(row)
        if not usable:
            return None
        width = len(header)
        frame = pd.DataFrame([(r + [None] * width)[:width] for r in usable], columns=[str(h) for h in header])
        return frame, {"next_row": next_row + len(usable), "header_hash": current_hash}

    def pull(self, cursor, limit):
        cursor = cursor or {}
        got = self._read(cursor.get("next_row", self.header_row + 1), limit, cursor.get("header_hash"))
        return PulledBatch(frame=got[0], cursor=got[1]) if got else None

    def pull_range(self, state, start, end, limit):
        """Backfill = re-read from the first data row. Rows already stored are dropped by the database."""
        state = state or {}
        got = self._read(state.get("next_row", self.header_row + 1), limit, state.get("header_hash"))
        return PulledBatch(frame=got[0], cursor=got[1]) if got else None

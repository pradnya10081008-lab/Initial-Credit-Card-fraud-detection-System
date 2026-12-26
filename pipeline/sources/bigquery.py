"""BigQuery source: incremental reads with a keyset cursor (watermark column + id), parameterised queries and a cost cap."""
from datetime import datetime, timedelta, timezone

import pandas as pd

from pipeline.sources.base import PulledBatch, Source, SourceError, safe_identifier

DEFAULT_MAX_BYTES = 10 * 1000 ** 3     # a single query may scan at most 10 GB (cost guard)


class BigQuerySource(Source):
    kind = "bigquery"

    def __init__(self, table: str, *, watermark_column: str = "ingested_at", id_column: str | None = None,
                 source_id: str | None = None, project: str | None = None, client=None,
                 initial_lookback_hours: int = 24, max_bytes_billed: int = DEFAULT_MAX_BYTES):
        self.table = safe_identifier(table, "table name")
        self.wm = safe_identifier(watermark_column, "watermark column")
        self.id = safe_identifier(id_column, "id column") if id_column else None
        self.source_id = source_id or f"bigquery:{self.table}"
        self.initial_lookback = timedelta(hours=initial_lookback_hours)
        self.max_bytes = max_bytes_billed
        if client is None:
            from google.cloud import bigquery
            client = bigquery.Client(project=project)
        self.client = client

    def _query(self, since, last_id, limit, *, inclusive: bool, end=None):
        from google.cloud import bigquery
        id_expr = f"CAST({self.id} AS STRING)" if self.id else "''"
        if inclusive:
            where = f"`{self.wm}` >= @since"
        elif self.id:
            where = f"(`{self.wm}` > @since OR (`{self.wm}` = @since AND {id_expr} > @last_id))"
        else:
            where = f"`{self.wm}` > @since"
        params = [bigquery.ScalarQueryParameter("since", "TIMESTAMP", since),
                  bigquery.ScalarQueryParameter("limit", "INT64", int(limit))]
        if self.id and not inclusive:
            params.append(bigquery.ScalarQueryParameter("last_id", "STRING", last_id or ""))
        if end is not None:
            where += f" AND `{self.wm}` < @end"
            params.append(bigquery.ScalarQueryParameter("end", "TIMESTAMP", end))
        order = f"`{self.wm}`" + (f", {id_expr}" if self.id else "")
        sql = f"SELECT * FROM `{self.table}` WHERE {where} ORDER BY {order} LIMIT @limit"
        job_config = bigquery.QueryJobConfig(query_parameters=params, maximum_bytes_billed=self.max_bytes,
                                             labels={"app": "fraud-pipeline", "source": "bigquery"})
        try:
            rows = list(self.client.query(sql, job_config=job_config).result())
        except Exception as exc:       # google.api_core errors: not found, forbidden, bytes-billed exceeded ...
            raise SourceError(f"BigQuery query failed: {type(exc).__name__}: {exc}") from exc
        return pd.DataFrame([dict(r.items()) for r in rows])

    def _batch(self, frame: pd.DataFrame) -> PulledBatch | None:
        if frame.empty:
            return None
        last = frame.iloc[-1]
        wm_value = pd.Timestamp(last[self.wm])
        if wm_value.tzinfo is None:
            wm_value = wm_value.tz_localize("UTC")
        cursor = {"since": wm_value.isoformat(), "last_id": str(last[self.id]) if self.id else None}
        return PulledBatch(frame=frame, cursor=cursor)

    def pull(self, cursor, limit):
        if cursor and cursor.get("since"):
            since, last_id, inclusive = pd.Timestamp(cursor["since"]).to_pydatetime(), cursor.get("last_id"), False
        else:      # first run: start a little in the past instead of reading the whole table
            since, last_id, inclusive = datetime.now(timezone.utc) - self.initial_lookback, None, True
        return self._batch(self._query(since, last_id, limit, inclusive=inclusive))

    def pull_range(self, state, start, end, limit):
        if state and state.get("since"):
            since, last_id, inclusive = pd.Timestamp(state["since"]).to_pydatetime(), state.get("last_id"), False
        else:
            since, last_id, inclusive = start, None, True
        return self._batch(self._query(since, last_id, limit, inclusive=inclusive, end=end))

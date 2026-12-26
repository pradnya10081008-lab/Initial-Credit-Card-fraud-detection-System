"""Source adapters and log parsers. Google services are replaced by small fakes, so these run offline."""
import base64
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd
import pytest

from pipeline import alerts
from pipeline.netlogs import cloud_armor, normalize, syslog, vpc
from pipeline.sources import base, gcs, pubsub
from pipeline.sources.bigquery import BigQuerySource
from pipeline.sources.sheets import SheetsSource
from pipeline.sources.base import SourceError


# ---------------------------------------------------------------- safe identifiers (SQL-injection guard)
@pytest.mark.parametrize("bad", ["x; DROP TABLE t", "a b", "", "t'--", "../etc"])
def test_identifiers_with_unsafe_characters_are_refused(bad):
    with pytest.raises(SourceError):
        base.safe_identifier(bad, "table")
    with pytest.raises(SourceError):
        BigQuerySource(bad, client=object())


def test_bigquery_uses_parameters_not_string_formatting():
    seen = {}

    class FakeClient:
        def query(self, sql, job_config):
            seen["sql"], seen["params"], seen["cap"] = sql, job_config.query_parameters, job_config.maximum_bytes_billed
            return SimpleNamespace(result=lambda: [])
    src = BigQuerySource("proj.ds.transactions", id_column="txn_id", client=FakeClient(), max_bytes_billed=123)
    src.pull({"since": "2026-01-01T00:00:00+00:00", "last_id": "9"}, 100)
    assert "@since" in seen["sql"] and "2026-01-01" not in seen["sql"]          # value is bound, not spliced in
    assert {p.name for p in seen["params"]} >= {"since", "limit", "last_id"}
    assert seen["cap"] == 123                                                      # cost guard is set


def test_bigquery_cursor_is_the_last_row_watermark():
    rows = [SimpleNamespace(items=lambda: [("ingested_at", datetime(2026, 1, 1, 10, tzinfo=timezone.utc)), ("txn_id", 1)]),
            SimpleNamespace(items=lambda: [("ingested_at", datetime(2026, 1, 1, 11, tzinfo=timezone.utc)), ("txn_id", 2)])]
    src = BigQuerySource("p.d.t", id_column="txn_id", client=SimpleNamespace(query=lambda *a, **k: SimpleNamespace(result=lambda: rows)))
    batch = src.pull(None, 10)
    assert batch.cursor["since"].startswith("2026-01-01T11:00")
    assert batch.cursor["last_id"] == "2"


def test_bigquery_query_errors_are_wrapped():
    class Boom:
        def query(self, *a, **k):
            raise RuntimeError("403 Access Denied")
    with pytest.raises(SourceError, match="403"):
        BigQuerySource("p.d.t", client=Boom()).pull(None, 5)


# ---------------------------------------------------------------- Sheets
class FakeSheets:
    def __init__(self, header, rows):
        self.header, self.rows = header, rows

    def spreadsheets(self):
        return self

    def values(self):
        return self

    def get(self, spreadsheetId, range, **k):
        class R:
            def __init__(s, v): s.v = v
            def execute(s): return {"values": s.v}
        if range.endswith("1:1") or range.endswith(":1"):
            return R([self.header])
        start = int(range.split("!")[1].split(":")[0][1:])
        return R(self.rows[start - 2: start - 2 + 50])


def test_sheets_reads_new_rows_from_the_cursor_and_stops_at_a_half_typed_row():
    fake = FakeSheets(["txn_id", "event_time", "V1"], [["a", "2026-01-01", "1.0"], ["b", "", ""]])
    src = SheetsSource("sheetid123", service=fake, min_filled_cells=2)
    batch = src.pull(None, 10)
    assert len(batch.frame) == 1 and batch.cursor["next_row"] == 3


def test_sheets_refuses_when_the_header_changed():
    fake = FakeSheets(["txn_id", "time"], [["a", "x"]])
    src = SheetsSource("sheetid123", service=fake)
    first = src.pull(None, 10)
    fake.header = ["txn_id", "moved_column"]
    with pytest.raises(SourceError, match="header changed"):
        src.pull(first.cursor, 10)


# ---------------------------------------------------------------- Cloud Storage
class FakeBlob:
    def __init__(self, name, data, gen=1, updated=None):
        self.name, self._data, self.generation = name, data, gen
        self.size, self.updated = len(data), updated or datetime(2026, 1, 1, tzinfo=timezone.utc)

    def download_as_bytes(self):
        return self._data


class FakeBucket:
    def __init__(self, blobs):
        self.blobs = blobs

    def list_blobs(self, bucket, prefix=""):
        return [b for b in self.blobs if b.name.startswith(prefix)]


def test_gcs_processes_each_object_once_and_skips_unreadable_ones():
    csv = b"txn_id,event_time,Time,V1,V2,V3,V4,V5,V6,V7,V8,V9,V10,V11,V12,V13,V14,V15,V16,V17,V18,V19,V20,V21,V22,V23,V24,V25,V26,V27,V28,Amount\n"
    row = b"t1,2026-01-01T00:00:00Z," + b",".join([b"1"] * 30) + b"\n"
    done = set()
    src = gcs.GcsSource("b", client=FakeBucket([FakeBlob("in/a.csv", csv + row), FakeBlob("in/bad.json", b"{not json")]),
                        is_processed=lambda s, n, g: (n, g) in done)
    first = src.pull(None, 10)
    assert first.file[0] == "in/a.csv" and len(first.frame) == 1
    done.add(("in/a.csv", "1"))
    bad = src.pull(None, 10)
    assert bad.file[0] == "in/bad.json" and bad.rejects[0][0] == "object_unreadable"
    done.add(("in/bad.json", "1"))
    assert src.pull(None, 10) is None


def test_gcs_refuses_oversized_objects():
    src = gcs.GcsSource("b", client=FakeBucket([FakeBlob("in/huge.csv", b"x" * 100)]), max_bytes=10)
    batch = src.pull(None, 10)
    assert batch.rejects[0][0] == "object_too_large" and len(batch.frame) == 0


def test_gcs_parses_jsonl_and_json():
    assert len(gcs.parse_object("x.jsonl", b'{"a":1}\n{"a":2}\n')) == 2
    assert len(gcs.parse_object("x.json", b'{"transactions": [{"a":1}]}')) == 1
    with pytest.raises(SourceError):
        gcs.parse_object("x.exe", b"")


# ---------------------------------------------------------------- Pub/Sub
def test_message_decoder_accepts_object_array_and_jsonl_and_rejects_junk():
    assert pubsub.decode_transactions('{"a":1}') == [{"a": 1}]
    assert pubsub.decode_transactions('[{"a":1},{"a":2}]') == [{"a": 1}, {"a": 2}]
    assert pubsub.decode_transactions('{"transactions": [{"a":1}]}') == [{"a": 1}]
    assert len(pubsub.decode_transactions('{"a":1}\n{"a":2}\n')) == 2
    for bad in ("", "42", '"text"', "[1,2]"):
        with pytest.raises(ValueError):
            pubsub.decode_transactions(bad)
    with pytest.raises(ValueError, match="too many"):
        pubsub.decode_transactions("[" + ",".join(['{"a":1}'] * (pubsub.MAX_RECORDS_PER_MESSAGE + 1)) + "]")


def test_pull_source_acks_only_when_asked_and_stores_poison_messages():
    acked = []

    class FakeSub:
        def pull(self, request, timeout):
            ok = SimpleNamespace(ack_id="a1", message=SimpleNamespace(data=b'{"txn_id":"x"}', message_id="1"))
            bad = SimpleNamespace(ack_id="a2", message=SimpleNamespace(data=b"not json", message_id="2"))
            return SimpleNamespace(received_messages=[ok, bad])

        def acknowledge(self, request):
            acked.append(request["ack_ids"])
    src = pubsub.PubSubPullSource("projects/p/subscriptions/s", client=FakeSub())
    batch = src.pull(None, 10)
    assert len(batch.frame) == 1 and batch.rejects[0][0] == "undecodable_message"
    assert acked == []                       # not acknowledged yet
    batch.ack()
    assert acked == [["a1", "a2"]]          # both acknowledged after the commit, poison included


# ---------------------------------------------------------------- Cloud Armor / VPC / syslog parsers
NOW = datetime(2026, 11, 26, 10, 0, tzinfo=timezone.utc)


def test_cloud_armor_denied_and_preview_and_throttled():
    base_entry = {"timestamp": "2026-11-26T09:59:00Z", "insertId": "i1",
                  "httpRequest": {"remoteIp": "203.0.113.5", "requestMethod": "POST", "status": 403, "serverIp": "10.1.1.1"}}
    deny = cloud_armor.parse({**base_entry, "jsonPayload": {"enforcedSecurityPolicy": {"name": "waf", "priority": 1000,
                             "outcome": "DENY", "configuredAction": "DENY"}}})
    assert deny.action == "DENY" and deny.rule == "waf#1000" and deny.src_ip == "203.0.113.5"
    prev = cloud_armor.parse({**base_entry, "jsonPayload": {"previewSecurityPolicy": {"name": "waf", "outcome": "DENY"}}})
    assert prev.action == "PREVIEW_DENY"
    thr = cloud_armor.parse({**base_entry, "jsonPayload": {"enforcedSecurityPolicy": {"name": "rate", "priority": 5,
                             "outcome": "DENY", "configuredAction": "THROTTLE"}}})
    assert thr.action == "THROTTLE"
    assert "url" not in json.dumps(deny.raw).lower() and "user" not in json.dumps(deny.raw).lower()   # no personal fields kept


def test_vpc_firewall_disposition_and_direction():
    entry = {"timestamp": "2026-11-26T09:59:00Z", "insertId": "f1",
             "jsonPayload": {"disposition": "DENIED", "connection": {"src_ip": "198.51.100.4", "dest_ip": "10.0.0.9",
                             "dest_port": 22, "protocol": 6}, "rule_details": {"direction": "INGRESS", "priority": 900,
                             "reference": "projects/p/global/firewalls/deny-ssh"}}}
    e = vpc.parse(entry)
    assert e.action == "DENY" and e.src_ip == "198.51.100.4" and e.protocol == "TCP" and e.dst_port == 22
    egress = vpc.parse({**entry, "jsonPayload": {**entry["jsonPayload"], "rule_details": {"direction": "EGRESS", "priority": 1,
                        "reference": "x/y/fw"}}})
    assert egress.src_ip == "10.0.0.9"                           # for egress the remote party is the destination


def test_vpc_flow_log_is_allow_with_bytes():
    flow = vpc.parse({"timestamp": "2026-11-26T09:59:00Z", "jsonPayload": {"connection": {"src_ip": "1.2.3.4",
                      "dest_ip": "10.0.0.2", "dest_port": 443, "protocol": 17}, "bytes_sent": "512"}})
    assert flow.source == "vpc_flow" and flow.action == "ALLOW" and flow.protocol == "UDP"


@pytest.mark.parametrize("line, action, ip, port", [
    ("<134>Nov 26 09:58:12 fw01 kernel: [UFW BLOCK] IN=eth0 SRC=203.0.113.9 DST=10.0.0.5 PROTO=TCP DPT=22", "DENY", "203.0.113.9", 22),
    ("<134>1 2026-11-26T09:58:12Z fw01 - - - action=deny src=192.0.2.44 dst=10.1.1.1 dpt=443 proto=tcp", "DENY", "192.0.2.44", 443),
    ("2026-11-26T09:58:12Z fw01 action=allow src=10.9.9.9 dst=10.1.1.2 dpt=80", "ALLOW", "10.9.9.9", 80),
])
def test_syslog_formats(line, action, ip, port):
    e = syslog.parse_line(line, now=NOW)
    assert e.action == action and e.src_ip == ip and e.dst_port == port


def test_syslog_ignores_lines_without_a_valid_source_ip():
    assert syslog.parse_line("<13>Nov 26 09:58:12 host sshd: session opened", now=NOW) is None
    assert syslog.parse_line("action=deny src=999.1.1.1", now=NOW) is None
    assert syslog.parse_line("", now=NOW) is None


def test_normalize_detects_format_and_never_raises():
    assert normalize.parse_payload(b"") == []
    assert normalize.parse_payload(b"{not valid json") == []
    assert normalize.parse_payload(b"<13>Nov 26 09:58:12 h x src=1.1.1.1 action=deny") != []
    entry = {"logName": "projects/p/logs/compute.googleapis.com%2Ffirewall", "jsonPayload": {"disposition": "ALLOWED",
             "connection": {"src_ip": "1.1.1.1", "dest_ip": "10.0.0.1", "dest_port": 80, "protocol": 6}},
             "timestamp": "2026-11-26T09:58:00Z"}
    events = normalize.parse_payload(json.dumps(entry).encode())
    assert len(events) == 1 and events[0].source == "vpc_firewall"


# ---------------------------------------------------------------- alerts
def test_alerts_are_logged_and_published_without_personal_data(caplog):
    published = []

    class Pub:
        def publish(self, topic, data, **attrs):
            published.append((topic, json.loads(data), attrs))
            return SimpleNamespace(result=lambda timeout: "id")
    flags = [{"txn_id": 7, "txn_key": "k" * 64, "probability": 0.93, "severity": "critical"}]
    with caplog.at_level("ERROR"):
        n = alerts.emit_fraud_alerts(flags, model_version="RF-abc", source="bigquery", publisher=Pub(), topic="projects/p/topics/t")
    assert n == 1 and published
    body = published[0][1]
    assert set(body) == {"txn_id", "probability", "severity", "model_version", "source"}
    assert "client_ip" not in json.dumps(body) and "account" not in json.dumps(body)


def test_publish_failure_does_not_raise():
    class Broken:
        def publish(self, *a, **k):
            raise RuntimeError("topic gone")
    n = alerts.emit_fraud_alerts([{"txn_id": 1, "probability": 0.95, "severity": "critical"}], model_version="m",
                                 source="s", publisher=Broken(), topic="projects/p/topics/t")
    assert n == 1

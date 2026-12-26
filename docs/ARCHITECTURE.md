# Architecture

```mermaid
flowchart LR
  subgraph Sources["Google sources and firewalls"]
    SH[Google Sheets<br/>append-only]
    BQ[BigQuery<br/>transactions table]
    GCS[Cloud Storage<br/>JSON / CSV drops]
    PS[Pub/Sub<br/>transactions topic]
    FW[Cloud Armor / VPC firewall logs<br/>via log sink to Pub/Sub]
    SL[External firewalls<br/>syslog UDP 514]
  end

  subgraph Ingest["Ingestion (Cloud Run, private VPC)"]
    W[Worker jobs<br/>pull + backfill + rescore]
    API[Push API<br/>/pubsub/transactions<br/>/pubsub/netlogs]
    VAL[Map + validate<br/>card-number guard<br/>de-duplicate]
    MOD[Trained Random Forest<br/>+ version stamp]
  end

  subgraph Data["Data (private IP only)"]
    PG[(Cloud SQL PostgreSQL 16<br/>transactions · fraud_flags<br/>network_events · rejects)]
  end

  subgraph Serve["Serving"]
    DASH[Streamlit dashboard<br/>Cloud Run, behind IAP]
    OPS[Cloud Logging +<br/>Cloud Monitoring alerts]
    ALT[Pub/Sub fraud-alerts topic]
  end

  SH --> W
  BQ --> W
  GCS --> W
  PS --> API
  FW -. log sink .-> API
  SL -. syslog .-> W
  W --> VAL
  API --> VAL
  VAL --> MOD --> PG
  API -. netlogs .-> PG
  W -. netlogs .-> PG
  PG --> DASH
  MOD -- "fraud_alert log" --> OPS
  MOD -- "critical alert" --> ALT
  OPS -- "email / pager" --> OnCall[On-call]
```

## Data flow for one transaction
1. A source delivers raw rows: a Sheets range, a BigQuery incremental query, a Cloud Storage object, or a Pub/Sub message.
2. The **mapping** (`pipeline/mappings/default.yaml`) renames producer columns to the 30 model features and the metadata fields.
3. **Validation** rejects a row with a reason if it has a negative amount, a missing or non-numeric feature, an unparseable or
   out-of-window time, or a card number anywhere in the row. Rejected rows are stored (the card-number ones redacted).
4. **De-duplication**: each row gets a key, the producer's id when it has one, otherwise a hash of its content. The database
   enforces uniqueness, so the same transaction arriving twice (retry, redelivery, overlapping backfill) is stored once.
5. The **trained model** scores the row. The score and the model version are stored with it.
6. In the same database transaction: the rows, the fraud flags for anything at or above the threshold, and the source cursor
   are committed together. A crash rolls all of it back; a retry then does the work once.
7. Only after the commit: Pub/Sub messages are acknowledged, and fraud alerts are logged (Cloud Monitoring turns them into
   notifications) and optionally published to the `fraud-alerts` topic.
8. Network events (Cloud Armor, VPC firewall, flow logs, syslog) are normalised and stored. For recent flagged transactions the
   pipeline counts firewall blocks from the same client IP in the 15 minutes before and 5 minutes after, and escalates the flag
   to *critical* at three or more blocks. This is rule-based context; the model never sees network data.

## Security boundaries
| Boundary | Control |
|---|---|
| Internet → dashboard | Cloud Run ingress limited to the internal load balancer; IAP authenticates every user; optional e-mail allow-list |
| Internet → push API | Cloud Run IAM: only the Pub/Sub push service account has `run.invoker` |
| App → database | Private IP only, `ENCRYPTED_ONLY`, no public IP; firewall allows 5432 from the app only |
| Database roles | `fraud_app` reads and reviews; `fraud_ingest` writes and never deletes; `fraud_migrator` owns the schema |
| Secrets | Secret Manager; mounted into Cloud Run as environment variables at start; never in the repository or logs |
| Card data | Rejected on arrival (Luhn-checked pattern); never stored; rejected payloads are redacted |
| Personal data | Client IP and account token are pseudonymous identifiers; alerts carry no IP or account; firewall payloads keep no URLs or user agents |
| Audit | Admin activity to a 90-day retention bucket via a log sink; database slow-query and connection logs |

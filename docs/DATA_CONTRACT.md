# Data contract: what a producer must send

The model needs 30 numeric features. Producers may name them however they like; `pipeline/mappings/default.yaml` maps names.

| Field | Required | Type | Notes |
|---|---|---|---|
| `Time` | yes (`time_mode: payload`) | number | Seconds since the first transaction in the feature dataset. Must be produced by the upstream feature pipeline. Alternative: `time_mode: event_time_seconds_of_day` (approximation). |
| `V1` … `V28` | yes | number | PCA components (anonymised upstream). Non-finite values reject the row. |
| `Amount` | yes | number ≥ 0 | Transaction amount. Stored as `numeric(18,4)`. |
| `transaction_id` (or `id`, `txn_id`) | recommended | string | Used for de-duplication. Without it the pipeline hashes the content. |
| `timestamp` (or `event_time`, `created_at`) | recommended | ISO-8601 or epoch seconds/ms | Must be within 10 minutes in the future and 7 days in the past (backfill is exempt). |
| `client_ip` (or `ip`) | optional | IPv4 / IPv6 | Invalid values are dropped; the row is kept. Used for firewall correlation. |
| `account_id` / `account_ref` | optional | string | Pseudonymous token. **Never send a raw card number.** |
| `merchant_id` | optional | string | |

**Forbidden in any field:** card numbers (PAN), CVV, PIN, passwords. A value that passes the Luhn check and looks like a 13–19 digit
card number causes the whole row to be rejected and its payload redacted.

Rejection reasons you will see on the *Pipeline health* tab: `negative_amount`, `non_numeric_or_missing:<feature>`,
`event_time_unparseable`, `event_time_in_future`, `event_time_too_old`, `card_number_detected`, `undecodable_message`,
`mapping_error`, `object_unreadable`, `object_too_large`.

**Pub/Sub message format**: one JSON object, a JSON array, `{"transactions": [...]}`, or JSON Lines. At most 1000 records per message.
**Cloud Storage objects**: `.csv`, `.json` or `.jsonl` up to 50 MB. A file is processed once per generation (re-uploads are new generations).
**Google Sheets**: append-only, header in row 1. Editing or deleting old rows is not picked up. A changed header stops the source
until someone reviews the mapping.

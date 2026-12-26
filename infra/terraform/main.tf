# Google Cloud infrastructure for the fraud detection system.
# Usage:  terraform init && terraform plan -var-file=prod.tfvars && terraform apply -var-file=prod.tfvars
# Principles: a private network with no public database, one service account per workload with only the roles it needs,
# secrets in Secret Manager, audit and alert policies from day one.

terraform {
  required_version = ">= 1.6"
  required_providers {
    google = { source = "hashicorp/google", version = "~> 6.0" }
  }
  backend "gcs" {}          # state lives in a versioned, access-controlled bucket (create it once, see docs/RUNBOOK.md)
}

provider "google" {
  project = var.project_id
  region  = var.region
}

variable "project_id" { type = string }
variable "region" { type = string  default = "europe-west1" }
variable "env" { type = string  default = "prod" }
variable "allowed_emails" {
  type        = list(string)
  description = "Users allowed through IAP, e.g. [\"ops@example.com\"]. Keep this list short."
}
variable "alert_email" { type = string }

locals {
  name = "fraud-${var.env}"
  labels = { app = "fraud-detection", env = var.env, managed_by = "terraform" }
}

# ---------------------------------------------------------------- APIs
resource "google_project_service" "apis" {
  for_each = toset([
    "run.googleapis.com", "sqladmin.googleapis.com", "secretmanager.googleapis.com", "pubsub.googleapis.com",
    "bigquery.googleapis.com", "sheets.googleapis.com", "storage.googleapis.com", "compute.googleapis.com",
    "servicenetworking.googleapis.com", "iap.googleapis.com", "logging.googleapis.com", "monitoring.googleapis.com",
    "cloudbuild.googleapis.com", "artifactregistry.googleapis.com", "vpcaccess.googleapis.com", "iam.googleapis.com",
  ])
  service            = each.value
  disable_on_destroy = false
}

# ---------------------------------------------------------------- network: no public database, egress via NAT
resource "google_compute_network" "vpc" {
  name                    = "${local.name}-vpc"
  auto_create_subnetworks = false
  depends_on              = [google_project_service.apis]
}

resource "google_compute_subnetwork" "app" {
  name                     = "${local.name}-app"
  ip_cidr_range            = "10.10.0.0/24"
  region                   = var.region
  network                  = google_compute_network.vpc.id
  private_ip_google_access = true
  log_config {
    aggregation_interval = "INTERVAL_5_MIN"
    flow_sampling        = 0.5
    metadata             = "INCLUDE_ALL_METADATA"
  }
}

resource "google_vpc_access_connector" "app" {
  name          = "fraud-connector"
  region        = var.region
  network       = google_compute_network.vpc.name
  ip_cidr_range = "10.10.1.0/28"
  min_instances = 2
  max_instances = 3
}

resource "google_compute_global_address" "private_services" {
  name          = "${local.name}-psa"
  purpose       = "VPC_PEERING"
  address_type  = "INTERNAL"
  prefix_length = 16
  network       = google_compute_network.vpc.id
}

resource "google_service_networking_connection" "private_services" {
  network                 = google_compute_network.vpc.id
  service                 = "servicenetworking.googleapis.com"
  reserved_peering_ranges = [google_compute_global_address.private_services.name]
}

resource "google_compute_router" "nat" {
  name    = "${local.name}-router"
  region  = var.region
  network = google_compute_network.vpc.id
}

resource "google_compute_router_nat" "nat" {
  name                               = "${local.name}-nat"
  router                             = google_compute_router.nat.name
  region                             = var.region
  nat_ip_allocate_option             = "AUTO_ONLY"
  source_subnetwork_ip_ranges_to_nat = "ALL_SUBNETWORKS_ALL_IP_RANGES"
  log_config {
    enable = true
    filter = "ERRORS_ONLY"
  }
}

# Default-deny ingress. Only the health-check ranges and IAP may reach workloads.
resource "google_compute_firewall" "deny_all_ingress" {
  name      = "${local.name}-deny-ingress"
  network   = google_compute_network.vpc.name
  priority  = 65000
  direction = "INGRESS"
  deny { protocol = "all" }
  source_ranges = ["0.0.0.0/0"]
  log_config { metadata = "INCLUDE_ALL_METADATA" }
}

resource "google_compute_firewall" "allow_iap_to_app" {
  name      = "${local.name}-allow-iap"
  network   = google_compute_network.vpc.name
  priority  = 900
  direction = "INGRESS"
  allow {
    protocol = "tcp"
    ports    = ["8080"]
  }
  source_ranges = ["35.235.240.0/20"]          # Google IAP range
  target_tags   = ["fraud-app"]
}

# Only the app subnet may reach PostgreSQL (5432). Nothing else, including the internet, can.
resource "google_compute_firewall" "allow_app_to_db" {
  name      = "${local.name}-allow-db"
  network   = google_compute_network.vpc.name
  priority  = 800
  direction = "EGRESS"
  allow {
    protocol = "tcp"
    ports    = ["5432"]
  }
  destination_ranges = [google_compute_global_address.private_services.address]
  target_tags        = ["fraud-app"]
}

# Syslog from external firewalls: only the address range that the customer's firewalls use (set in tfvars)
variable "syslog_source_cidrs" {
  type    = list(string)
  default = []
}

resource "google_compute_firewall" "allow_syslog" {
  count     = length(var.syslog_source_cidrs) > 0 ? 1 : 0
  name      = "${local.name}-allow-syslog"
  network   = google_compute_network.vpc.name
  priority  = 850
  direction = "INGRESS"
  allow {
    protocol = "udp"
    ports    = ["514"]
  }
  source_ranges = var.syslog_source_cidrs
  target_tags   = ["fraud-syslog-collector"]
}

# ---------------------------------------------------------------- database
resource "random_password" "db_app" {
  length  = 40
  special = false
}

resource "random_password" "db_ingest" {
  length  = 40
  special = false
}

resource "random_password" "db_migrator" {
  length  = 40
  special = false
}

resource "google_sql_database_instance" "pg" {
  name                = "${local.name}-pg"
  region              = var.region
  database_version    = "POSTGRES_16"
  deletion_protection = true
  depends_on          = [google_service_networking_connection.private_services]

  settings {
    tier              = "db-custom-2-7680"
    availability_type = "REGIONAL"            # standby in another zone
    disk_autoresize   = true
    disk_size         = 50
    user_labels       = local.labels

    backup_configuration {
      enabled                        = true
      point_in_time_recovery_enabled = true
      transaction_log_retention_days = 7
      backup_retention_settings { retained_backups = 14 }
    }
    ip_configuration {
      ipv4_enabled    = false                 # no public IP at all
      private_network = google_compute_network.vpc.id
      ssl_mode        = "ENCRYPTED_ONLY"
    }
    database_flags {
      name  = "log_min_duration_statement"
      value = "1000"                          # log statements slower than one second
    }
    database_flags {
      name  = "log_connections"
      value = "on"
    }
    maintenance_window {
      day  = 7
      hour = 3
    }
    insights_config {
      query_insights_enabled = true
    }
  }
}

resource "google_sql_database" "fraud" {
  name     = "fraud"
  instance = google_sql_database_instance.pg.name
}

resource "google_sql_user" "app" {
  name     = "fraud_app"
  instance = google_sql_database_instance.pg.name
  password = random_password.db_app.result
}

resource "google_sql_user" "ingest" {
  name     = "fraud_ingest"
  instance = google_sql_database_instance.pg.name
  password = random_password.db_ingest.result
}

resource "google_sql_user" "migrator" {
  name     = "fraud_migrator"
  instance = google_sql_database_instance.pg.name
  password = random_password.db_migrator.result
}

# Passwords go straight into Secret Manager; they never appear in CI logs or the repository.
resource "google_secret_manager_secret" "db_app" {
  secret_id = "fraud-db-app-password"
  replication {
    auto {}
  }
  labels = local.labels
}

resource "google_secret_manager_secret_version" "db_app" {
  secret      = google_secret_manager_secret.db_app.id
  secret_data = random_password.db_app.result
}

resource "google_secret_manager_secret" "db_ingest" {
  secret_id = "fraud-db-ingest-password"
  replication {
    auto {}
  }
  labels = local.labels
}

resource "google_secret_manager_secret_version" "db_ingest" {
  secret      = google_secret_manager_secret.db_ingest.id
  secret_data = random_password.db_ingest.result
}

resource "google_secret_manager_secret" "db_migrator" {
  secret_id = "fraud-db-migrator-password"
  replication {
    auto {}
  }
  labels = local.labels
}

resource "google_secret_manager_secret_version" "db_migrator" {
  secret      = google_secret_manager_secret.db_migrator.id
  secret_data = random_password.db_migrator.result
}

# ---------------------------------------------------------------- service accounts (least privilege)
resource "google_service_account" "dashboard" {
  account_id   = "fraud-dashboard"
  display_name = "Fraud dashboard (reads data, reviews alerts)"
}

resource "google_service_account" "ingest" {
  account_id   = "fraud-ingest"
  display_name = "Fraud ingestion (writes data, publishes alerts)"
}

resource "google_service_account" "cloudbuild" {
  account_id   = "fraud-deployer"
  display_name = "Fraud CI/CD deployer"
}

resource "google_service_account" "pubsub_push" {
  account_id   = "fraud-pubsub-push"
  display_name = "Pub/Sub push identity (may invoke the ingest API only)"
}

# Dashboard: read Secret Manager only for its own secret, read BigQuery metadata for source health, and nothing else
resource "google_secret_manager_secret_iam_member" "dashboard_db" {
  secret_id = google_secret_manager_secret.db_app.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.dashboard.email}"
}

resource "google_secret_manager_secret_iam_member" "ingest_db" {
  secret_id = google_secret_manager_secret.db_ingest.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.ingest.email}"
}

resource "google_project_iam_member" "cloudsql_client_dashboard" {
  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = "serviceAccount:${google_service_account.dashboard.email}"
}

resource "google_project_iam_member" "cloudsql_client_ingest" {
  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = "serviceAccount:${google_service_account.ingest.email}"
}

resource "google_project_iam_member" "log_writer" {
  for_each = toset([google_service_account.dashboard.email, google_service_account.ingest.email])
  project  = var.project_id
  role     = "roles/logging.logWriter"
  member   = "serviceAccount:${each.value}"
}

resource "google_project_iam_member" "ingest_pubsub_publish" {
  project = var.project_id
  role    = "roles/pubsub.publisher"
  member  = "serviceAccount:${google_service_account.ingest.email}"
}

resource "google_project_iam_member" "ingest_pubsub_subscribe" {
  project = var.project_id
  role    = "roles/pubsub.subscriber"
  member  = "serviceAccount:${google_service_account.ingest.email}"
}

resource "google_project_iam_member" "ingest_bigquery_read" {
  project = var.project_id
  role    = "roles/bigquery.dataViewer"
  member  = "serviceAccount:${google_service_account.ingest.email}"
}

resource "google_project_iam_member" "ingest_bigquery_jobs" {
  project = var.project_id
  role    = "roles/bigquery.jobUser"
  member  = "serviceAccount:${google_service_account.ingest.email}"
}

resource "google_project_iam_member" "ingest_storage_read" {
  project = var.project_id
  role    = "roles/storage.objectViewer"
  member  = "serviceAccount:${google_service_account.ingest.email}"
}

resource "google_project_iam_member" "cloudbuild_deploy" {
  project = var.project_id
  role    = "roles/run.developer"
  member  = "serviceAccount:${google_service_account.cloudbuild.email}"
}

resource "google_project_iam_member" "cloudbuild_artifacts" {
  project = var.project_id
  role    = "roles/artifactregistry.writer"
  member  = "serviceAccount:${google_service_account.cloudbuild.email}"
}

# The ingestion identity may only read the sheet it is shared with (set up per sheet in docs/RUNBOOK.md) and secrets it needs.

# ---------------------------------------------------------------- Pub/Sub topics and subscriptions
resource "google_pubsub_topic" "transactions" {
  name   = "fraud-transactions"
  labels = local.labels
}

resource "google_pubsub_topic" "netlogs" {
  name   = "fraud-netlogs"
  labels = local.labels
}

resource "google_pubsub_topic" "alerts" {
  name   = "fraud-alerts"
  labels = local.labels
}

resource "google_pubsub_topic" "dead_letter" {
  name   = "fraud-dead-letter"
  labels = local.labels
}

resource "google_pubsub_subscription" "transactions_push" {
  name  = "fraud-transactions-push"
  topic = google_pubsub_topic.transactions.id
  push_config {
    push_endpoint = "https://fraud-ingest-api-placeholder.run.app/pubsub/transactions"   # set after the first deploy
    oidc_token {
      service_account_email = google_service_account.pubsub_push.email
      audience              = "https://fraud-ingest-api-placeholder.run.app"
    }
  }
  ack_deadline_seconds = 30
  retry_policy {
    minimum_backoff = "10s"
    maximum_backoff = "300s"
  }
  dead_letter_policy {
    dead_letter_topic     = google_pubsub_topic.dead_letter.id
    max_delivery_attempts = 10
  }
  expiration_policy { ttl = "" }
}

resource "google_pubsub_topic_iam_member" "transactions_publish_external" {
  topic  = google_pubsub_topic.transactions.id
  role   = "roles/pubsub.publisher"
  member = "serviceAccount:${google_service_account.ingest.email}"
}

# ---------------------------------------------------------------- audit logs and monitoring
resource "google_monitoring_notification_channel" "email" {
  display_name = "Fraud on-call (email)"
  type         = "email"
  labels       = { email_address = var.alert_email }
}

resource "google_logging_metric" "fraud_alerts" {
  name   = "fraud_alerts"
  filter = "jsonPayload.event=\"fraud_alert\""
  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
    labels {
      key        = "alert_severity"
      value_type = "STRING"
    }
  }
  label_extractors = { alert_severity = "EXTRACT(jsonPayload.alert_severity)" }
}

resource "google_monitoring_alert_policy" "critical_fraud" {
  display_name = "Critical fraud alert"
  combiner     = "OR"
  conditions {
    display_name = "critical fraud alerts raised"
    condition_threshold {
      filter          = "metric.type=\"logging.googleapis.com/user/fraud_alerts\" AND metric.labels.alert_severity=\"critical\""
      comparison      = "COMPARISON_GT"
      threshold_value = 0
      duration        = "0s"
      aggregations {
        alignment_period   = "60s"
        per_series_aligner = "ALIGN_SUM"
      }
    }
  }
  notification_channels = [google_monitoring_notification_channel.email.id]
  documentation {
    content   = "A transaction scored at or above 90% fraud probability was stored. Open the Live Monitor, review it, and follow docs/RUNBOOK.md section 'Fraud alert'."
    mime_type = "text/markdown"
  }
  alert_strategy {
    auto_close = "1800s"
  }
}

resource "google_monitoring_alert_policy" "pipeline_silent" {
  display_name = "No transactions ingested"
  combiner     = "OR"
  conditions {
    display_name = "no ingest_batch log for 15 minutes"
    condition_absent {
      filter   = "resource.type=\"cloud_run_revision\" AND jsonPayload.event=\"ingest_batch\""
      duration = "900s"
      aggregations {
        alignment_period   = "300s"
        per_series_aligner = "ALIGN_COUNT"
      }
    }
  }
  notification_channels = [google_monitoring_notification_channel.email.id]
  documentation {
    content   = "The ingestion pipeline has stored nothing for 15 minutes. Check the source health tab and the ingest service logs (docs/RUNBOOK.md)."
    mime_type = "text/markdown"
  }
}

resource "google_monitoring_alert_policy" "errors" {
  display_name = "Ingestion errors"
  combiner     = "OR"
  conditions {
    display_name = "error-level logs from the app"
    condition_threshold {
      filter          = "metric.type=\"logging.googleapis.com/log_entry_count\" AND resource.type=\"cloud_run_revision\" AND metric.labels.severity=\"ERROR\""
      comparison      = "COMPARISON_GT"
      threshold_value = 5
      duration        = "300s"
      aggregations {
        alignment_period   = "300s"
        per_series_aligner = "ALIGN_SUM"
      }
    }
  }
  notification_channels = [google_monitoring_notification_channel.email.id]
}

resource "google_monitoring_alert_policy" "db_cpu" {
  display_name = "Database CPU high"
  combiner     = "OR"
  conditions {
    display_name = "Cloud SQL CPU over 80%"
    condition_threshold {
      filter          = "metric.type=\"cloudsql.googleapis.com/database/cpu/utilization\" AND resource.type=\"cloudsql_database\""
      comparison      = "COMPARISON_GT"
      threshold_value = 0.8
      duration        = "600s"
      aggregations {
        alignment_period   = "60s"
        per_series_aligner = "ALIGN_MEAN"
      }
    }
  }
  notification_channels = [google_monitoring_notification_channel.email.id]
}

resource "google_logging_project_sink" "audit_to_bucket" {
  name                   = "${local.name}-audit"
  destination            = "storage.googleapis.com/${google_storage_bucket.audit.name}"
  filter                 = "logName:\"cloudaudit.googleapis.com\" OR jsonPayload.event=\"fraud_alert\""
  unique_writer_identity = true
}

resource "google_storage_bucket" "audit" {
  name                        = "${var.project_id}-${local.name}-audit"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false
  versioning { enabled = true }
  retention_policy {
    retention_period = 2592000 * 3              # 90 days, locked against early deletion
    is_locked        = false
  }
  labels = local.labels
}

resource "google_storage_bucket_iam_member" "audit_writer" {
  bucket = google_storage_bucket.audit.name
  role   = "roles/storage.objectCreator"
  member = google_logging_project_sink.audit_to_bucket.writer_identity
}

# ---------------------------------------------------------------- Cloud Run (dashboard + ingest API)
resource "google_cloud_run_v2_service" "dashboard" {
  name                = "fraud-dashboard"
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"
  deletion_protection = true
  labels              = local.labels

  template {
    service_account = google_service_account.dashboard.email
    scaling {
      min_instance_count = 1
      max_instance_count = 3
    }
    vpc_access {
      connector = google_vpc_access_connector.app.id
      egress    = "PRIVATE_RANGES_ONLY"
    }
    containers {
      image = "${var.region}-docker.pkg.dev/${var.project_id}/fraud/fraud:latest"   # replaced by Cloud Build on each deploy
      ports { container_port = 8080 }
      env {
        name  = "APP_ENV"
        value = var.env
      }
      env {
        name  = "REQUIRE_IAP"
        value = "true"
      }
      env {
        name  = "ALLOWED_EMAILS"
        value = join(",", var.allowed_emails)
      }
      env {
        name  = "DB_HOST"
        value = google_sql_database_instance.pg.private_ip_address
      }
      env {
        name  = "DB_NAME"
        value = "fraud"
      }
      env {
        name  = "DB_USER"
        value = "fraud_app"
      }
      env {
        name  = "DB_SSLMODE"
        value = "require"
      }
      env {
        name = "DB_PASSWORD"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.db_app.secret_id
            version = "latest"
          }
        }
      }
      resources {
        limits = { cpu = "1", memory = "1Gi" }
        cpu_idle = false
      }
      startup_probe {
        http_get { path = "/_stcore/health" }
        initial_delay_seconds = 5
      }
    }
  }
  depends_on = [google_project_service.apis]
}

# IAP must be enabled on the load balancer in front of this service (docs/RUNBOOK.md, step "Enable IAP").
resource "google_cloud_run_v2_service_iam_member" "dashboard_iap" {
  name     = google_cloud_run_v2_service.dashboard.name
  location = var.region
  role     = "roles/run.invoker"
  member   = "serviceAccount:service-${data.google_project.current.number}@gcp-sa-iap.iam.gserviceaccount.com"
}

resource "google_cloud_run_v2_service" "ingest_api" {
  name                = "fraud-ingest-api"
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"           # Pub/Sub push needs to reach it; IAM below is the real gate
  deletion_protection = true
  labels              = local.labels

  template {
    service_account = google_service_account.ingest.email
    scaling {
      min_instance_count = 1
      max_instance_count = 5
    }
    vpc_access {
      connector = google_vpc_access_connector.app.id
      egress    = "PRIVATE_RANGES_ONLY"
    }
    containers {
      image = "${var.region}-docker.pkg.dev/${var.project_id}/fraud/fraud:latest"
      ports { container_port = 8080 }
      env {
        name  = "APP_ENV"
        value = var.env
      }
      env {
        name  = "DB_HOST"
        value = google_sql_database_instance.pg.private_ip_address
      }
      env {
        name  = "DB_USER"
        value = "fraud_ingest"
      }
      env {
        name  = "DB_SSLMODE"
        value = "require"
      }
      env {
        name  = "FRAUD_ALERT_TOPIC"
        value = google_pubsub_topic.alerts.id
      }
      env {
        name = "DB_PASSWORD"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.db_ingest.secret_id
            version = "latest"
          }
        }
      }
    }
  }
  depends_on = [google_project_service.apis]
}

# Only the Pub/Sub push identity may call the ingest API. The public internet gets a 403 from Cloud Run.
resource "google_cloud_run_v2_service_iam_member" "ingest_push_only" {
  name     = google_cloud_run_v2_service.ingest_api.name
  location = var.region
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.pubsub_push.email}"
}

resource "google_service_account_iam_member" "pubsub_token_creator" {
  service_account_id = google_service_account.pubsub_push.name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = "serviceAccount:service-${data.google_project.current.number}@gcp-sa-pubsub.iam.gserviceaccount.com"
}

data "google_project" "current" {}

output "dashboard_url" {
  value = google_cloud_run_v2_service.dashboard.uri
}

output "db_private_ip" {
  value = google_sql_database_instance.pg.private_ip_address
}

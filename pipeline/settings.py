"""Runtime settings. Everything comes from environment variables so the same image runs locally and on Cloud Run.

Secrets are never read from files in the repository: Cloud Run maps Secret Manager secrets into environment
variables (see infra/terraform/cloudrun.tf) and `pipeline.secrets.get_secret` is the fallback for secrets that
must be fetched at runtime.
"""
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy.engine import URL

from pipeline.secrets import get_secret

# The Windows launch scripts run Python directly, so load the ignored local
# configuration file here. Existing process variables (for example Cloud Run
# secrets) always take precedence over values in .env.
load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)


def _flag(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    env: str                    # local | dev | prod
    gcp_project: str | None
    db_host: str
    db_port: int
    db_name: str
    db_user: str
    db_sslmode: str
    database_url_override: str | None
    require_iap: bool
    iap_audience: str | None
    allowed_emails: tuple
    allow_synthetic: bool
    fraud_alert_topic: str | None
    max_event_age_days: int
    max_future_seconds: int

    @property
    def is_prod(self) -> bool:
        return self.env == "prod"


def load_settings() -> Settings:
    allowed = tuple(e.strip().lower() for e in os.environ.get("ALLOWED_EMAILS", "").split(",") if e.strip())
    return Settings(
        env=os.environ.get("APP_ENV", "local").lower(),
        gcp_project=os.environ.get("GCP_PROJECT") or os.environ.get("GOOGLE_CLOUD_PROJECT"),
        db_host=os.environ.get("DB_HOST", "localhost"),
        db_port=int(os.environ.get("DB_PORT", "5432")),
        db_name=os.environ.get("DB_NAME", "fraud"),
        db_user=os.environ.get("DB_USER", "fraud_app"),
        db_sslmode=os.environ.get("DB_SSLMODE", "prefer"),
        database_url_override=os.environ.get("DATABASE_URL"),
        require_iap=_flag("REQUIRE_IAP"),
        iap_audience=os.environ.get("IAP_AUDIENCE"),
        allowed_emails=allowed,
        allow_synthetic=_flag("ALLOW_SYNTHETIC_DATA"),
        fraud_alert_topic=os.environ.get("FRAUD_ALERT_TOPIC") or None,
        max_event_age_days=int(os.environ.get("MAX_EVENT_AGE_DAYS", "7")),
        max_future_seconds=int(os.environ.get("MAX_FUTURE_SECONDS", "600")),
    )


def database_url(settings: Settings | None = None) -> str | URL:
    """SQLAlchemy URL. The password is looked up at call time and never logged or stored on the Settings object."""
    s = settings or load_settings()
    if s.database_url_override:
        return s.database_url_override
    password = get_secret("DB_PASSWORD")
    if password is None:
        if s.env == "local" and os.environ.get("USE_EMBEDDED_DB", "true").lower() in {"1", "true", "yes"}:
            # No password configured on a local PC: use the embedded PostgreSQL in ./local_pgdata (no Docker needed).
            from pipeline import local_db
            return local_db.start()
        raise RuntimeError("DB_PASSWORD is not set. Provide it through the environment or Secret Manager.")
    return URL.create("postgresql+psycopg", username=s.db_user, password=password, host=s.db_host,
                      port=s.db_port, database=s.db_name, query={"sslmode": s.db_sslmode})

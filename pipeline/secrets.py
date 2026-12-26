"""Secret access. Order: environment variable (local development, or a Cloud Run secret mapped to an env var),
then Secret Manager. Secret values are never logged."""
import os
import re
from functools import lru_cache

_NAME = re.compile(r"^[A-Za-z0-9_-]{1,255}$")


def get_secret(name: str, *, env_var: str | None = None, project: str | None = None, version: str = "latest"):
    """Return the secret value, or None if it is not configured anywhere."""
    if not _NAME.match(name):
        raise ValueError("Invalid secret name.")
    value = os.environ.get(env_var or name.upper().replace("-", "_"))
    if value:
        return value
    project = project or os.environ.get("GCP_PROJECT") or os.environ.get("GOOGLE_CLOUD_PROJECT")
    if not project:
        return None
    return _fetch(project, name, version)


@lru_cache(maxsize=32)
def _fetch(project: str, name: str, version: str) -> str:
    from google.cloud import secretmanager   # imported lazily: not needed for local development
    client = secretmanager.SecretManagerServiceClient()
    response = client.access_secret_version(name=f"projects/{project}/secrets/{name}/versions/{version}")
    return response.payload.data.decode("utf-8")


def clear_cache() -> None:
    _fetch.cache_clear()

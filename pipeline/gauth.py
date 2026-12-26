"""Google credentials. Preferred: the workload's own service account (Application Default Credentials: no key file,
nothing to leak or rotate). Optional: OAuth2 refresh token for a sheet owned by a person, kept in Secret Manager."""
import google.auth

from pipeline.secrets import get_secret

SHEETS_SCOPES = ["https://www.googleapis.com/auth/spreadsheets.readonly"]


def sheets_credentials():
    refresh = get_secret("SHEETS_OAUTH_REFRESH_TOKEN")
    if refresh:
        from google.oauth2.credentials import Credentials
        return Credentials(None, refresh_token=refresh, client_id=get_secret("OAUTH_CLIENT_ID"),
                           client_secret=get_secret("OAUTH_CLIENT_SECRET"),
                           token_uri="https://oauth2.googleapis.com/token", scopes=SHEETS_SCOPES)
    credentials, _ = google.auth.default(scopes=SHEETS_SCOPES)
    return credentials

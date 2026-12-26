"""Who is using the dashboard? On Google Cloud the answer comes from Identity-Aware Proxy (IAP).

IAP puts a signed JWT in the X-Goog-IAP-JWT-Assertion header. We verify its signature, issuer and audience ourselves
(defence in depth: a request that somehow bypasses the load balancer is still rejected) and optionally restrict access to
an allow-list of e-mail addresses. Locally (REQUIRE_IAP unset) there is no login and the user is "local-dev"."""
import logging

import streamlit as st

from pipeline.settings import load_settings

log = logging.getLogger("app.auth")
IAP_CERTS_URL = "https://www.gstatic.com/iap/verify/public_key"
IAP_ISSUER = "https://cloud.google.com/iap"


def verify_iap_jwt(token: str, audience: str) -> dict:
    """Returns the verified claims or raises ValueError."""
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token
    claims = id_token.verify_token(token, google_requests.Request(), audience=audience, certs_url=IAP_CERTS_URL)
    if claims.get("iss") != IAP_ISSUER:
        raise ValueError("unexpected issuer")
    return claims


def identify(headers, settings=None, verifier=verify_iap_jwt) -> str:
    """Pure function (easy to test): returns the user's e-mail or raises PermissionError."""
    s = settings or load_settings()
    if not s.require_iap:
        return "local-dev"
    token = headers.get("X-Goog-IAP-JWT-Assertion") or headers.get("x-goog-iap-jwt-assertion")
    if not token or not s.iap_audience:
        raise PermissionError("Sign-in required.")
    try:
        email = str(verifier(token, s.iap_audience).get("email", "")).lower()
    except Exception as exc:
        log.warning("IAP token rejected", extra={"event": "auth_denied", "error": type(exc).__name__})
        raise PermissionError("Sign-in could not be verified.") from exc
    if s.allowed_emails and email not in s.allowed_emails:
        log.warning("user not on the allow-list", extra={"event": "auth_denied"})
        raise PermissionError("Your account does not have access to this dashboard.")
    return email


def require_user() -> str:
    """Call once at the top of the app. Stops the page (nothing else renders) when access is denied."""
    try:
        user = identify(st.context.headers)
    except PermissionError as exc:
        st.error(str(exc))
        st.stop()
    st.session_state["user_email"] = user
    return user

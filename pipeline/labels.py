"""One place for the wording the dashboard uses for alerts, so every page says the same thing.

Severity  -> risk label:   high -> "High Risk",  critical -> "Critical"
Status    -> review label: pending/reviewed -> "Under Review", confirmed -> "Confirmed", dismissed -> "Dismissed"
Every flagged transaction is also "Potential Fraud" until a reviewer has decided it.
"""
SEVERITY_LABEL = {"high": "High Risk", "critical": "Critical"}
STATUS_LABEL = {"pending": "Under Review", "reviewed": "Under Review", "confirmed": "Confirmed", "dismissed": "Dismissed"}


def risk_label(severity: str | None) -> str:
    return SEVERITY_LABEL.get(severity or "", "Potential Fraud")


def review_label(status: str | None) -> str:
    return STATUS_LABEL.get(status or "", "Under Review")

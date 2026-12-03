"""Synthetic counterparty-credit-risk guidance used by the MVP demo."""

from typing import Any

_GUIDANCE: dict[str, dict[str, Any]] = {
    "credit_deterioration": {"title": "Counterparty credit deterioration", "recommended_checks": ["Review current exposure and unsettled obligations.", "Check internal credit-watch indicators.", "Identify collateral coverage and pending margin obligations."], "next_step": "Escalate to the credit-risk team under the approved process."},
    "uncollateralized_exposure": {"title": "Uncollateralized exposure", "recommended_checks": ["Calculate synthetic net exposure.", "Confirm collateral eligibility and valuation timestamps.", "Identify pending collateral movements or disputes."], "next_step": "Escalate the uncovered exposure for approved collateral or margin action."},
    "margin_shortfall": {"title": "Margin shortfall", "recommended_checks": ["Compare required and posted margin.", "Review collateral valuation and haircuts.", "Confirm the margin-call status and deadline."], "next_step": "Follow the approved margin-call escalation process before the deadline."},
    "collateral_concentration": {"title": "Collateral concentration risk", "recommended_checks": ["Review concentration by issuer and asset type.", "Confirm eligibility limits and haircuts.", "Assess substitution or diversification needs."], "next_step": "Escalate concentration-limit exceptions to the responsible risk team."},
    "wrong_way_risk": {"title": "Wrong-way risk", "recommended_checks": ["Identify links between counterparty credit quality and collateral value.", "Review synthetic stress-scenario sensitivity.", "Check whether current controls address the correlation."], "next_step": "Document the correlation and escalate for approved risk review."},
}


def get_counterparty_credit_guidance(risk_scenario: str) -> dict[str, Any]:
    """Return safe, synthetic guidance for a supported risk scenario."""
    normalized = risk_scenario.strip().lower().replace(" ", "_").replace("-", "_")
    if normalized not in _GUIDANCE:
        return {"error": "Unknown counterparty credit-risk scenario.", "supported_risk_scenarios": sorted(_GUIDANCE), "limitation": "This MVP uses synthetic educational guidance only."}
    return {"risk_scenario": normalized, **_GUIDANCE[normalized], "limitation": "This is synthetic educational guidance, not a credit decision, risk rating, or official DTCC procedure."}

"""The application status model and its transition rules (no database access here)."""
from __future__ import annotations

from typing import Any

from app.models import APPLICATION_STATUSES, DRAFT_STAGES

# Progress order. Closing states (rejected, withdrawn, closed) sit outside the order.
ORDER = ["draft", "ready_to_apply", "submitted", "confirmed", "recruiter_response", "screening_requested",
         "interview_scheduled", "technical_assessment", "technical_interview", "final_interview", "offer_received"]
RANK = {s: i for i, s in enumerate(ORDER)}
TERMINAL = frozenset({"rejected", "withdrawn", "closed"})
PRE_SUBMISSION = ("draft", "ready_to_apply")
SUBMITTED = frozenset(ORDER[2:])
RESPONSE_STATUSES = frozenset({"recruiter_response", "screening_requested", "interview_scheduled",
                               "technical_assessment", "technical_interview", "final_interview", "offer_received"})
INTERVIEW_STATUSES = frozenset({"interview_scheduled", "technical_interview", "final_interview", "offer_received"})
OUTCOME_STATUSES = frozenset({"offer_received", "rejected", "withdrawn", "closed"})
NEEDS_SUBMISSION = frozenset({"submitted", "confirmed", *RESPONSE_STATUSES})
# Statuses an employer can only reach after receiving the application.
EMPLOYER_SIDE = frozenset({"confirmed", *RESPONSE_STATUSES, "rejected"})

LABELS = {
    "draft": "Draft", "ready_to_apply": "Ready to apply", "submitted": "Submitted", "confirmed": "Confirmed",
    "recruiter_response": "Recruiter response", "screening_requested": "Screening requested",
    "interview_scheduled": "Interview scheduled", "technical_assessment": "Technical assessment",
    "technical_interview": "Technical interview", "final_interview": "Final interview",
    "offer_received": "Offer received", "rejected": "Rejected", "withdrawn": "Withdrawn", "closed": "Closed",
}
assert set(LABELS) == set(APPLICATION_STATUSES)


class TransitionError(ValueError):
    pass


def phase(app: Any) -> str:
    """The finer-grained position: the draft stage while a draft, otherwise the status."""
    return (app.draft_stage or "shortlisted") if app.status == "draft" else app.status


def check_transition(current: str, target: str) -> None:
    """Valid forward moves. Corrections (any direction) go through correct_status instead."""
    if target == current:
        return
    if current in TERMINAL:
        raise TransitionError(f"The application is {current}. A manager can correct the status if this was a "
                              "mistake.")
    if current in PRE_SUBMISSION and target in PRE_SUBMISSION:
        return  # preparation can go back and forth (e.g. corrections requested on a ready application)
    if target in TERMINAL:
        if target == "rejected" and current in PRE_SUBMISSION:
            raise TransitionError("An application that was never submitted cannot be rejected; withdraw or close "
                                  "it instead")
        return
    if current in SUBMITTED and target in PRE_SUBMISSION:
        raise TransitionError("A submitted application cannot move back to a preparation stage")
    if RANK[target] < RANK[current]:
        raise TransitionError(f"Moving from {LABELS[current]} back to {LABELS[target]} is a correction; a manager "
                              "can make it with a reason")


def allowed_next(current: str) -> list[str]:
    out = []
    for s in APPLICATION_STATUSES:
        try:
            check_transition(current, s)
        except TransitionError:
            continue
        if s != current:
            out.append(s)
    return out


__all__ = ["DRAFT_STAGES", "EMPLOYER_SIDE", "INTERVIEW_STATUSES", "LABELS", "NEEDS_SUBMISSION", "ORDER",
           "OUTCOME_STATUSES", "PRE_SUBMISSION", "RANK", "RESPONSE_STATUSES", "SUBMITTED", "TERMINAL",
           "TransitionError", "allowed_next", "check_transition", "phase"]

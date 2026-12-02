from collections.abc import Callable
from dataclasses import dataclass

from .models import TicketType


@dataclass(frozen=True)
class TicketTypeConfig:
    """How one kind of ticket behaves. Adding a new type means adding a TicketType value and a
    config here: the views, thread and notifications are shared."""

    intro: str  # first system message in the thread
    can_create: Callable  # (user) -> a reason the user can't open this ticket, or None
    on_approve: Callable  # (ticket, staff, **data) -> applies the approved change
    on_deny: Callable | None = None
    needs_expiry: bool = False  # approval must come with an expiry date
    allow_multiple_open: bool = False  # may one user have several of these open at once?


def _student_can_create(user):
    if not user.is_senior:
        return "Student status is only available to adult (18+) accounts."
    if user.has_valid_student_discount:
        return "Your student status is already active."
    return None


def _student_on_approve(ticket, staff, expires=None, **_):
    requester = ticket.requester
    requester.is_student = True
    requester.student_status_expires = expires
    requester.save(update_fields=["is_student", "student_status_expires"])


TICKET_TYPES = {
    TicketType.STUDENT_STATUS: TicketTypeConfig(
        intro=(
            "Thanks for requesting student status! To verify it, please attach a clear photo of your current "
            "student ID (or other proof of enrollment) using the attach button below. You're welcome to cover "
            "any numbers on it that we don't need.\n\n"
            "A staff member will review your request and reply here if they need anything else. Once it's "
            "approved, the student discount applies to Senior events until your status expires.\n\n"
            "Only you and our staff can see this conversation."
        ),
        can_create=_student_can_create,
        on_approve=_student_on_approve,
        needs_expiry=True,
    ),
}

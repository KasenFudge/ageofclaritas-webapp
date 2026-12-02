import logging

from django.contrib.auth import get_user_model
from django.contrib.sites.models import Site
from django.urls import reverse

from accounts.utils import _send, _site_context, email_recipients

logger = logging.getLogger(__name__)

# Message bodies are encrypted at rest, so emails only say that something happened and link to the ticket.


def _base_url(request):
    if request is not None:
        context = _site_context(request)
        return f"{context['protocol']}://{context['domain']}"
    return f"https://{Site.objects.get_current().domain}"


def _safely(send, *args, **kwargs):
    """A mail outage must never undo or block the ticket action that triggered it."""
    try:
        send(*args, **kwargs)
    except Exception:
        logger.exception("Could not send a ticket notification email")


def _notify_requester(request, ticket, subject, line):
    url = _base_url(request) + reverse("tickets:detail", args=[ticket.pk])
    for recipient in email_recipients(ticket.requester):
        context = {"recipient": recipient, "line": line, "url": url}
        _safely(_send, subject, "ticket_requester_email", context, [recipient.email])


def _notify_staff(request, ticket, subject, line):
    url = _base_url(request) + reverse("tickets:detail", args=[ticket.pk])
    staff = get_user_model().objects.filter(is_staff=True, is_active=True).exclude(pk=ticket.requester_id)
    for member in staff:
        if member.has_real_email:
            context = {"recipient": member, "line": line, "url": url}
            _safely(_send, subject, "ticket_staff_email", context, [member.email])


def ticket_created(request, ticket):
    label = ticket.get_ticket_type_display()
    _notify_requester(
        request,
        ticket,
        f"We received your request: {label}",
        f"Your {label.lower()} is open. Add any details or attachments on the ticket page, and we'll reply there.",
    )
    _notify_staff(request, ticket, f"New ticket: {label}", f"{ticket.requester} opened a {label.lower()}.")


def requester_replied(request, ticket):
    label = ticket.get_ticket_type_display()
    _notify_staff(
        request,
        ticket,
        f"New message on a ticket: {label}",
        f"{ticket.requester} posted a new message on their {label.lower()}.",
    )


def staff_replied(request, ticket):
    label = ticket.get_ticket_type_display()
    _notify_requester(
        request,
        ticket,
        f"New message on your request: {label}",
        f"Our staff replied to your {label.lower()}.",
    )


def ticket_resolved(request, ticket):
    label = ticket.get_ticket_type_display()
    outcome = ticket.get_outcome_display().lower()
    _notify_requester(
        request,
        ticket,
        f"Your request was {outcome}: {label}",
        f"Your {label.lower()} has been {outcome}. Open the ticket to see the details.",
    )

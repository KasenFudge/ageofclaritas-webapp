from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST
from django_ratelimit.core import is_ratelimited
from django_ratelimit.exceptions import Ratelimited

from . import notifications, panels
from .crypto import decrypt_bytes
from .forms import TicketMessageForm, TicketResolveForm
from .models import Ticket, TicketAttachment, TicketStatus, TicketType
from .services import TicketError, close_ticket, create_ticket, post_message, resolve_ticket
from .types import TICKET_TYPES


def _tickets_modal_url():
    return f"{reverse('accounts:dashboard')}?open=tickets"


def _is_household(user, ticket):
    """True for the requester and, for a child's ticket, their linked parent or guardian."""
    return user.id in (ticket.requester_id, ticket.requester.parent_account_id)


def _can_post(user, ticket):
    return user.is_staff or _is_household(user, ticket) or ticket.has_participant(user)


def _get_visible_ticket(user, pk):
    """Requesters and their linked parent or guardian see a ticket, and so does every staff member,
    so a conversation with a minor is never visible to just one adult. A General ticket is also
    visible to the participants staff added to it and, view only, to the parents of any Juniors
    among them."""
    ticket = get_object_or_404(Ticket.objects.select_related("requester", "resolved_by"), pk=pk)
    if not _can_post(user, ticket) and not ticket.juniors_of(user):
        raise PermissionDenied
    return ticket


def _author_label(message, viewer):
    if message.is_system:
        return "Age of Claritas"
    if message.author is None:
        return "Former user"
    name = message.author.get_full_name() or message.author.username
    if message.author_id == viewer.id:
        return "You"
    return f"{name} (Staff)" if message.author.is_staff else name


def _thread(ticket, viewer):
    queryset = ticket.messages.select_related("author").prefetch_related("attachments")
    return [
        {
            "message": message,
            "label": _author_label(message, viewer),
            "kind": "system" if message.is_system else "mine" if message.author_id == viewer.id else "theirs",
        }
        for message in queryset
    ]


@login_required
@require_POST
def create_student_status_view(request):
    try:
        ticket = create_ticket(request.user, TicketType.STUDENT_STATUS)
    except TicketError as error:
        messages.error(request, str(error))
        existing = Ticket.objects.filter(
            requester=request.user, ticket_type=TicketType.STUDENT_STATUS, status=TicketStatus.OPEN
        ).first()
        return redirect("tickets:detail", pk=existing.pk) if existing else redirect(_tickets_modal_url())

    notifications.ticket_created(request, ticket)
    messages.success(request, "Your student status request is open. Attach a photo of your student ID to get started.")
    return redirect("tickets:detail", pk=ticket.pk)


def _last_message_id(ticket):
    return ticket.messages.order_by("-id").values_list("id", flat=True).first() or 0


@login_required
def thread_view(request, pk):
    """The thread's HTML for the page's polling, or 204 when nothing is newer than `after`."""
    ticket = _get_visible_ticket(request.user, pk)
    last_id = _last_message_id(ticket)
    if request.GET.get("after") == str(last_id):
        return HttpResponse(status=204)
    response = render(request, "tickets/_thread.html", {"thread": _thread(ticket, request.user)})
    response["X-Last-Message-Id"] = str(last_id)
    response["Cache-Control"] = "private, no-store"
    return response


@login_required
def ticket_detail_view(request, pk, message_form=None, resolve_form=None):
    ticket = _get_visible_ticket(request.user, pk)
    config = TICKET_TYPES[ticket.ticket_type]
    in_household = _is_household(request.user, ticket)
    can_post = _can_post(request.user, ticket)
    # Anyone who can see it but not post is a parent watching, and it's listed on their dashboard too.
    is_member = in_household or ticket.has_participant(request.user) or not can_post
    # Nobody may decide their own request; closing a ticket decides nothing, so any staff member can.
    can_resolve = request.user.is_staff and ticket.is_open and not (config.has_decision and in_household)
    context = {
        "ticket": ticket,
        "thread": _thread(ticket, request.user),
        "last_message_id": _last_message_id(ticket),
        "message_form": message_form or TicketMessageForm(),
        "can_resolve": can_resolve,
        "in_household": in_household,
        "is_member": is_member,
        "can_post": can_post,
        "has_decision": config.has_decision,
        "panels": panels.panels_for(request, ticket),
        "resolve_form": resolve_form or TicketResolveForm(needs_expiry=config.needs_expiry),
        "needs_expiry": config.needs_expiry,
        "back_url": _tickets_modal_url() if is_member else reverse("tickets:queue"),
    }
    return render(request, "tickets/detail.html", context)


@login_required
@require_POST
def post_message_view(request, pk):
    ticket = _get_visible_ticket(request.user, pk)
    if not _can_post(request.user, ticket):
        raise PermissionDenied
    if is_ratelimited(request, group="tickets.message", key="user", rate="30/h", method="POST", increment=True):
        raise Ratelimited

    form = TicketMessageForm(request.POST, request.FILES)
    if not form.is_valid():
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, error)
        return redirect("tickets:detail", pk=ticket.pk)

    try:
        post_message(ticket, request.user, form.cleaned_data["body"], form.cleaned_data["image"] or None)
    except TicketError as error:
        messages.error(request, str(error))
        return redirect("tickets:detail", pk=ticket.pk)

    if TICKET_TYPES[ticket.ticket_type].sends_email:
        if _is_household(request.user, ticket):
            notifications.requester_replied(request, ticket)
        else:
            notifications.staff_replied(request, ticket)
    return redirect("tickets:detail", pk=ticket.pk)


@login_required
def attachment_view(request, pk):
    attachment = get_object_or_404(TicketAttachment.objects.select_related("message__ticket"), pk=pk)
    _get_visible_ticket(request.user, attachment.message.ticket_id)

    with attachment.file.open("rb") as stored:
        data = decrypt_bytes(stored.read())
    response = HttpResponse(data, content_type=attachment.content_type)
    response["Content-Disposition"] = "inline"
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


def _require_staff(user):
    if not user.is_staff:
        raise PermissionDenied


@login_required
def queue_view(request):
    _require_staff(request.user)
    tickets = Ticket.objects.select_related("requester")
    return render(
        request,
        "tickets/queue.html",
        {
            "open_tickets": tickets.filter(status=TicketStatus.OPEN).order_by("created_at"),
            "resolved_tickets": tickets.exclude(status=TicketStatus.OPEN).order_by("-resolved_at")[:50],
        },
    )


@login_required
@require_POST
def resolve_view(request, pk):
    _require_staff(request.user)
    ticket = get_object_or_404(Ticket, pk=pk)
    config = TICKET_TYPES[ticket.ticket_type]

    if not config.has_decision:
        try:
            close_ticket(ticket, request.user, request.POST.get("note", "")[:1000])
        except TicketError as error:
            messages.error(request, str(error))
            return redirect("tickets:detail", pk=ticket.pk)
        messages.success(request, "Ticket closed.")
        return redirect("tickets:queue")

    form = TicketResolveForm(request.POST, needs_expiry=config.needs_expiry)
    if not form.is_valid():
        return ticket_detail_view(request, pk, resolve_form=form)

    try:
        resolved = resolve_ticket(
            ticket,
            request.user,
            approve=form.cleaned_data["decision"] == "approve",
            note=form.cleaned_data["note"],
            expires=form.cleaned_data["expires"],
        )
    except TicketError as error:
        messages.error(request, str(error))
        return redirect("tickets:detail", pk=ticket.pk)

    notifications.ticket_resolved(request, resolved)
    messages.success(request, f"Ticket {resolved.get_outcome_display().lower()}.")
    return redirect("tickets:queue")

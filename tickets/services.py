from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone
from PIL import Image, ImageOps, UnidentifiedImageError

from .crypto import encrypt_bytes
from .models import Ticket, TicketAttachment, TicketMessage, TicketOutcome, TicketStatus, TicketType
from .types import TICKET_TYPES

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_DIMENSION = 2000
ALLOWED_IMAGE_FORMATS = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}


class TicketError(Exception):
    """A problem the user can be shown as-is."""


def process_image(upload):
    """Validates an uploaded image and returns (bytes, content_type) re-encoded from the pixels
    alone, which drops EXIF/GPS and any non-image data hidden in the file."""
    if upload.size > MAX_IMAGE_BYTES:
        raise TicketError("That image is too large. Please keep it under 5 MB.")
    try:
        image = Image.open(upload)
        image_format = image.format
        image.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise TicketError("That file isn't a valid image.") from None
    if image_format not in ALLOWED_IMAGE_FORMATS:
        raise TicketError("Please upload a JPEG, PNG, or WebP image.")

    image = ImageOps.exif_transpose(image)
    image.thumbnail((MAX_IMAGE_DIMENSION, MAX_IMAGE_DIMENSION))
    if image_format == "JPEG" and image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    output = BytesIO()
    image.save(output, format=image_format)
    return output.getvalue(), ALLOWED_IMAGE_FORMATS[image_format]


@transaction.atomic
def create_ticket(requester, ticket_type, payload=None):
    config = TICKET_TYPES[ticket_type]
    error = config.can_create(requester)
    if error:
        raise TicketError(error)

    if not config.allow_multiple_open:
        # Lock the requester's row so two simultaneous requests can't both pass the check below.
        get_user_model().objects.select_for_update().get(pk=requester.pk)
        if Ticket.objects.filter(requester=requester, ticket_type=ticket_type, status=TicketStatus.OPEN).exists():
            raise TicketError(f"You already have an open {TicketType(ticket_type).label.lower()}.")

    ticket = Ticket.objects.create(requester=requester, ticket_type=ticket_type, payload=payload or {})
    TicketMessage.objects.create(ticket=ticket, is_system=True, body=config.intro)
    return ticket


@transaction.atomic
def post_message(ticket, author, body="", image=None):
    if not ticket.is_open:
        raise TicketError("This ticket is closed, so it can't take new messages.")
    body = (body or "").strip()
    if not body and image is None:
        raise TicketError("Write a message or attach an image.")
    image_data = process_image(image) if image is not None else None

    message = TicketMessage.objects.create(ticket=ticket, author=author, body=body)
    if image_data is not None:
        data, content_type = image_data
        attachment = TicketAttachment(message=message, content_type=content_type)
        attachment.file.save("attachment", ContentFile(encrypt_bytes(data)), save=False)
        attachment.save()
    ticket.save(update_fields=["updated_at"])
    return message


@transaction.atomic
def resolve_ticket(ticket, staff, *, approve, note="", **data):
    ticket = Ticket.objects.select_for_update().select_related("requester").get(pk=ticket.pk)
    if not ticket.is_open:
        raise TicketError("This ticket has already been resolved.")
    if staff.pk == ticket.requester_id:
        raise TicketError("You can't resolve your own ticket. Ask another staff member.")

    config = TICKET_TYPES[ticket.ticket_type]
    if not config.has_decision:
        raise TicketError("This ticket can only be closed.")
    if approve:
        config.on_approve(ticket, staff, **data)
    elif config.on_deny:
        config.on_deny(ticket, staff, **data)

    note = note.strip()
    ticket.status = TicketStatus.CLOSED
    ticket.outcome = TicketOutcome.APPROVED if approve else TicketOutcome.DENIED
    ticket.resolved_by = staff
    ticket.resolved_at = timezone.now()
    ticket.resolution_note = note
    ticket.save()

    outcome = "approved" if approve else "denied"
    text = f"This request was {outcome}."
    if note:
        text += f"\n\n{note}"
    TicketMessage.objects.create(ticket=ticket, is_system=True, body=text)
    return ticket


@transaction.atomic
def close_ticket(ticket, staff, note=""):
    """Ends a ticket that has nothing to approve or deny."""
    ticket = Ticket.objects.select_for_update().get(pk=ticket.pk)
    if not ticket.is_open:
        raise TicketError("This ticket has already been closed.")

    note = note.strip()
    ticket.status = TicketStatus.CLOSED
    ticket.resolved_by = staff
    ticket.resolved_at = timezone.now()
    ticket.resolution_note = note
    ticket.save()

    text = "This ticket was closed."
    if note:
        text += f"\n\n{note}"
    TicketMessage.objects.create(ticket=ticket, is_system=True, body=text)
    return ticket

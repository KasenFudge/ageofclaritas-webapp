import uuid

from django.conf import settings
from django.db import models

from .fields import EncryptedTextField
from .storage import private_storage


class TicketType(models.TextChoices):
    STUDENT_STATUS = "student_status", "Student Status Request"


class TicketStatus(models.TextChoices):
    OPEN = "open", "Open"
    CLOSED = "closed", "Closed"


class TicketOutcome(models.TextChoices):
    APPROVED = "approved", "Approved"
    DENIED = "denied", "Denied"


class Ticket(models.Model):
    requester = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="tickets")
    ticket_type = models.CharField(max_length=32, choices=TicketType.choices)
    status = models.CharField(max_length=16, choices=TicketStatus.choices, default=TicketStatus.OPEN)
    # How a closed ticket was decided; blank while it's open.
    outcome = models.CharField(max_length=16, choices=TicketOutcome.choices, blank=True)
    # Structured detail for tickets created by the system (e.g. a character sheet diff later on).
    payload = models.JSONField(default=dict, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="resolved_tickets"
    )
    resolution_note = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_ticket_type_display()} #{self.pk} ({self.requester})"

    @property
    def is_open(self):
        return self.status == TicketStatus.OPEN


class TicketMessage(models.Model):
    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name="messages")
    # Null for system messages, and kept (as "former user") if the author's account is deleted.
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="ticket_messages"
    )
    is_system = models.BooleanField(default=False)
    body = EncryptedTextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"Message {self.pk} on ticket {self.ticket_id}"


def attachment_upload_path(instance, filename):
    # Content is encrypted, so the stored name carries no meaning (or extension) of its own.
    return f"tickets/{uuid.uuid4().hex}.enc"


class TicketAttachment(models.Model):
    message = models.ForeignKey(TicketMessage, on_delete=models.CASCADE, related_name="attachments")
    file = models.FileField(upload_to=attachment_upload_path, storage=private_storage)
    content_type = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Attachment {self.pk} on message {self.message_id}"

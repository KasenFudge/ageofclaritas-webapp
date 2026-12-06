from django.contrib import admin

from .models import Ticket, TicketMessage, TicketType
from .types import TICKET_TYPES


class ReadOnlyAdmin(admin.ModelAdmin):
    """Tickets are an audit trail: staff work them through the queue, so admin only lets them look."""

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class TicketMessageInline(admin.TabularInline):
    model = TicketMessage
    extra = 0
    fields = ["created_at", "author", "is_system", "body"]
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Ticket)
class TicketAdmin(admin.ModelAdmin):
    """Tickets are an audit trail that staff work through the queue. The one thing admin does is
    open General tickets and manage who is on them; everything else is look-only."""

    list_display = ["id", "title", "requester", "status", "outcome", "created_at", "resolved_by", "resolved_at"]
    list_filter = ["ticket_type", "status", "outcome"]
    search_fields = [
        "subject",
        "requester__username",
        "requester__email",
        "requester__first_name",
        "requester__last_name",
    ]
    autocomplete_fields = ["participants"]

    def has_change_permission(self, request, obj=None):
        if obj is not None and not (obj.is_general and obj.is_open):
            return False
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False

    def get_fields(self, request, obj=None):
        if obj is None:
            return ["subject", "participants"]
        details = ["ticket_type", "requester", "status", "outcome", "created_at", "resolved_by", "resolved_at"]
        return ["subject", "participants", *details, "resolution_note"]

    def get_readonly_fields(self, request, obj=None):
        if obj is None:
            return []
        locked = [name for name in self.get_fields(request, obj) if name not in ("subject", "participants")]
        if not self.has_change_permission(request, obj):
            locked += ["subject", "participants"]
        return locked

    def get_inlines(self, request, obj):
        return [TicketMessageInline] if obj else []

    def save_model(self, request, obj, form, change):
        if not change:
            obj.ticket_type = TicketType.GENERAL
            obj.requester = request.user
        super().save_model(request, obj, form, change)
        if not change:
            TicketMessage.objects.create(ticket=obj, is_system=True, body=TICKET_TYPES[obj.ticket_type].intro)

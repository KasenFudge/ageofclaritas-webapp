from django.contrib import admin

from .models import Ticket, TicketMessage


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
class TicketAdmin(ReadOnlyAdmin):
    list_display = ["id", "ticket_type", "requester", "status", "outcome", "created_at", "resolved_by", "resolved_at"]
    list_filter = ["ticket_type", "status", "outcome"]
    search_fields = ["requester__username", "requester__email", "requester__first_name", "requester__last_name"]
    inlines = [TicketMessageInline]

from .models import Ticket, TicketStatus, TicketType


def staff_ticket_count(request):
    """Count of tickets awaiting staff, for the navbar link. Costs nothing for everyone else.
    General tickets are ongoing conversations, so they don't count."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated or not user.is_staff:
        return {}
    waiting = Ticket.objects.filter(status=TicketStatus.OPEN).exclude(ticket_type=TicketType.GENERAL)
    return {"open_ticket_count": waiting.count()}

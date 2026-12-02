from .models import Ticket, TicketStatus


def staff_ticket_count(request):
    """Open-ticket count for the staff link in the navbar. Costs nothing for everyone else."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated or not user.is_staff:
        return {}
    return {"open_ticket_count": Ticket.objects.filter(status=TicketStatus.OPEN).count()}

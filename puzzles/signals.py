from django.db.models.signals import m2m_changed, post_save
from django.dispatch import receiver

from surveys.models import Answer
from tickets.models import Ticket

from .models import SlidePuzzle
from .services import refresh_daily_moves, sync_participants


@receiver(m2m_changed, sender=Ticket.participants.through)
def follow_ticket_participants(sender, instance, action, reverse, pk_set, **kwargs):
    if action not in ("post_add", "post_remove", "post_clear"):
        return
    if reverse:  # changed from the user's side: instance is a user
        puzzles = SlidePuzzle.objects.filter(ticket_id__in=pk_set) if pk_set else SlidePuzzle.objects.all()
    else:
        puzzles = SlidePuzzle.objects.filter(ticket=instance)
    for puzzle in puzzles:
        sync_participants(puzzle)


@receiver(post_save, sender=SlidePuzzle)
def set_up_players(sender, instance, created, raw=False, update_fields=None, **kwargs):
    # Moves save with update_fields; only creation and admin edits need a resync.
    if raw or update_fields:
        return
    sync_participants(instance)


@receiver(post_save, sender=Answer)
def update_daily_moves(sender, instance, raw=False, **kwargs):
    if raw or instance.number_response is None or instance.response.user_id is None:
        return
    user_id = instance.response.user_id
    for puzzle in SlidePuzzle.objects.filter(moves_question_id=instance.question_id).select_related("ticket"):
        participant = puzzle.players.filter(user_id=user_id).first()
        if participant:
            refresh_daily_moves(participant)
        elif instance.number_response > 0 and puzzle.ticket.is_open:
            # Only staff can assign the survey, so answering it is enough to join. Adding them to
            # the ticket creates the player row, with their moves filled in.
            puzzle.ticket.participants.add(user_id)

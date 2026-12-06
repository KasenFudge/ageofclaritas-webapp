from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from accounts.models import CustomUser
from surveys.models import Answer
from tickets.models import TicketMessage

from . import board as rules
from .models import PuzzleMove, PuzzleParticipant, SlidePuzzle


class PuzzleError(Exception):
    """A problem the user can be shown as-is."""


class StaleBoard(PuzzleError):
    pass


def daily_moves_for(puzzle: SlidePuzzle, user_id: int) -> int:
    answers = Answer.objects.filter(question_id=puzzle.moves_question_id, response__user_id=user_id)
    return answers.aggregate(total=Sum("number_response"))["total"] or 0


def refresh_daily_moves(participant: PuzzleParticipant) -> None:
    participant.daily_moves = daily_moves_for(participant.puzzle, participant.user_id)
    participant.save(update_fields=["daily_moves"])


def sync_participants(puzzle: SlidePuzzle) -> None:
    """Makes the puzzle's players match the ticket's participants. Existing rows are left as
    they are, so an allowance staff adjusted by hand survives."""
    wanted = set(puzzle.ticket.participants.values_list("pk", flat=True))
    existing = set(puzzle.players.values_list("user_id", flat=True))
    puzzle.players.exclude(user_id__in=wanted).delete()
    for user_id in wanted - existing:
        participant, created = PuzzleParticipant.objects.get_or_create(puzzle=puzzle, user_id=user_id)
        if created:
            refresh_daily_moves(participant)


def player_for(puzzle: SlidePuzzle, user: CustomUser) -> PuzzleParticipant | None:
    return puzzle.players.select_related("user").filter(user=user).first()


def can_view_board(puzzle: SlidePuzzle, user: CustomUser) -> bool:
    if user.is_staff:
        return True
    player = player_for(puzzle, user)
    if player and player.is_eligible:
        return True
    # A parent sees what their Junior sees; with no player row of their own they can't move.
    juniors = puzzle.ticket.juniors_of(user)
    return any(row.is_eligible for row in puzzle.players.filter(user__in=juniors))


@transaction.atomic
def make_move(puzzle: SlidePuzzle, user: CustomUser, kind: str, cell: int, version: int) -> SlidePuzzle:
    """Plays one move. The puzzle row stays locked throughout, so two moves never interleave
    and nobody can spend more than their daily allowance."""
    puzzle = SlidePuzzle.objects.select_for_update().select_related("ticket").get(pk=puzzle.pk)
    player = player_for(puzzle, user)
    if player is None or not player.is_eligible:
        raise PuzzleError("You can't move pieces on this puzzle.")
    if puzzle.is_solved:
        raise PuzzleError("The puzzle is already solved.")
    if not puzzle.ticket.is_open:
        raise PuzzleError("This ticket is closed, so the puzzle is locked.")
    # The player's screen was out of date, so refuse the move without spending it.
    if version != puzzle.version:
        raise StaleBoard("The board changed before your move landed. Check it and try again.")
    if player.moves_left() <= 0:
        raise PuzzleError("You're out of moves for today. They reset at midnight Central.")

    # The board rules decide whether the move itself is legal.
    try:
        puzzle.board, piece = rules.apply_move(puzzle.board, kind, cell)
    except rules.IllegalMove as error:
        raise PuzzleError(str(error)) from None

    # Logging the move is also what spends it: moves left is counted from this history.
    PuzzleMove.objects.create(puzzle=puzzle, user=user, kind=kind, cell=cell, piece=piece)
    puzzle.version += 1
    solved = rules.is_solved(puzzle.board, puzzle.set_aside_cell)
    if solved:
        puzzle.solved_at = timezone.now()
    puzzle.save(update_fields=["board", "version", "solved_at"])

    if solved:
        name = user.get_full_name() or user.username
        TicketMessage.objects.create(
            ticket=puzzle.ticket,
            is_system=True,
            body=f"The puzzle is solved! {name} made the final move and the last piece fell into place.",
        )
        puzzle.ticket.save(update_fields=["updated_at"])
    return puzzle

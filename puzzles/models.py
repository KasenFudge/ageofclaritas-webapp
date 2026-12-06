import uuid
from datetime import datetime, time

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.utils import timezone

from surveys.models import Question, QuestionType, Survey, SurveyQuestion, SurveyType
from tickets.models import Ticket, TicketType
from tickets.storage import private_storage

from . import board as rules

DEFAULT_QUESTION_TEXT = "How many dungeons have you completed?"


def puzzle_image_path(instance, filename):
    # Only ever read server side and sent out a piece at a time.
    extension = filename.rsplit(".", 1)[-1].lower()
    return f"puzzles/{uuid.uuid4().hex}.{extension}"


class SlidePuzzle(models.Model):
    ticket = models.OneToOneField(
        Ticket,
        on_delete=models.CASCADE,
        related_name="slide_puzzle",
        limit_choices_to={"ticket_type": TicketType.GENERAL},
        help_text="The General ticket this puzzle is played on. Its participants are the players.",
    )
    moves_question = models.ForeignKey(
        "surveys.Question",
        on_delete=models.PROTECT,
        related_name="+",
        limit_choices_to={"question_type": QuestionType.INTEGER},
        # Created along with the puzzle. A player's answers to it set their daily moves.
        editable=False,
    )
    image = models.FileField(upload_to=puzzle_image_path, storage=private_storage, help_text="Must be square.")
    set_aside_piece = models.PositiveSmallIntegerField(
        default=16,
        validators=[MinValueValidator(1), MaxValueValidator(rules.CELLS)],
        help_text="The piece held out until the end, numbered 1-16 left to right, top to bottom.",
    )
    scramble_slides = models.PositiveSmallIntegerField(
        default=60, validators=[MaxValueValidator(1000)], help_text="Random slides used to scramble. More is harder."
    )
    scramble_turned_pieces = models.PositiveSmallIntegerField(
        default=11, validators=[MaxValueValidator(15)], help_text="How many pieces start rotated (0-15)."
    )
    board = models.JSONField(default=list, editable=False)
    # Goes up with every change, so a move made against an out-of-date board can be refused.
    version = models.PositiveIntegerField(default=0, editable=False)
    solved_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Slide puzzle on {self.ticket}"

    @property
    def set_aside_cell(self):
        return self.set_aside_piece - 1

    @property
    def is_solved(self):
        return self.solved_at is not None

    def scramble(self):
        self.board = rules.scramble(self.set_aside_cell, self.scramble_slides, self.scramble_turned_pieces)
        self.solved_at = None
        self.version += 1

    def _create_moves_survey(self):
        """Makes this puzzle's own question, in a new survey ready for staff to assign."""
        text = getattr(self, "question_text", "") or DEFAULT_QUESTION_TEXT
        question = Question.objects.create(question_type=QuestionType.INTEGER, text=text)
        survey = Survey.objects.create(
            survey_type=SurveyType.OTHER,
            title=f"Puzzle Survey: {self.ticket.title}"[:80],
            description="Answer 1 or more to join the puzzle. Your answer is how many moves you get each day.",
        )
        SurveyQuestion.objects.create(survey=survey, question=question)
        self.moves_question = question

    @transaction.atomic
    def save(self, *args, **kwargs):
        if self.moves_question_id is None:
            self._create_moves_survey()
        if not self.board:
            self.scramble()
        super().save(*args, **kwargs)


class PuzzleParticipant(models.Model):
    """One player's standing in one puzzle. Rows follow the ticket's participant list."""

    puzzle = models.ForeignKey(SlidePuzzle, on_delete=models.CASCADE, related_name="players")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="puzzle_participations")
    daily_moves = models.PositiveIntegerField(
        default=0, help_text="Filled in from the survey. Submitting another linked survey recalculates it."
    )

    class Meta:
        constraints = [models.UniqueConstraint(fields=["puzzle", "user"], name="uq_puzzle_participant_once")]

    def __str__(self):
        return str(self.user)

    @property
    def is_eligible(self):
        return self.daily_moves > 0

    def moves_used_today(self):
        # "Today" runs midnight to midnight in the site's time zone, so nothing has to reset it.
        midnight = timezone.make_aware(datetime.combine(timezone.localdate(), time.min))
        return self.puzzle.moves.filter(user_id=self.user_id, created_at__gte=midnight).count()

    def moves_left(self):
        # Never negative, even if staff lower the allowance after moves were made.
        return max(self.daily_moves - self.moves_used_today(), 0)


class PuzzleMove(models.Model):
    class Kind(models.TextChoices):
        SLIDE = rules.SLIDE, "Slide"
        ROTATE = rules.ROTATE, "Rotate"

    puzzle = models.ForeignKey(SlidePuzzle, on_delete=models.CASCADE, related_name="moves")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="puzzle_moves"
    )
    kind = models.CharField(max_length=8, choices=Kind.choices)
    cell = models.PositiveSmallIntegerField(help_text="Where the piece was when moved, 0-15.")
    piece = models.PositiveSmallIntegerField(help_text="Which piece, by the cell it belongs in, 0-15.")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["puzzle", "user", "created_at"])]

    def __str__(self):
        return f"{self.user} {self.kind} at {self.cell}"

    @property
    def position_label(self):
        row, column = divmod(self.cell, rules.SIZE)
        return f"row {row + 1}, column {column + 1}"

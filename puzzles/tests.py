import random
from datetime import timedelta
from io import BytesIO

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from surveys.forms import SurveyResponseForm
from surveys.models import Survey, SurveyAssignment, SurveyQuestion
from tickets.models import Ticket, TicketStatus, TicketType
from tickets.services import TicketError, create_ticket
from tickets.tests import PrivateMediaTestCase, make_user

from . import board as rules
from .images import tile_token
from .models import PuzzleMove, PuzzleParticipant, SlidePuzzle
from .services import PuzzleError, StaleBoard, make_move


def square_upload():
    buffer = BytesIO()
    Image.new("RGB", (400, 400), "red").save(buffer, format="PNG")
    return SimpleUploadedFile("map.png", buffer.getvalue(), content_type="image/png")


class BoardRuleTests(SimpleTestCase):
    def test_only_a_neighbour_of_the_gap_can_slide(self):
        board = rules.solved_board(15)
        moved, piece = rules.apply_move(board, rules.SLIDE, 14)
        self.assertEqual((piece, moved[15], moved[14]), (14, [14, 0], None))
        self.assertEqual(board, rules.solved_board(15))  # the original is untouched
        with self.assertRaises(rules.IllegalMove):
            rules.apply_move(board, rules.SLIDE, 0)
        with self.assertRaises(rules.IllegalMove):
            rules.apply_move(board, rules.SLIDE, 15)

    def test_slides_do_not_wrap_around_a_row(self):
        self.assertNotIn(4, rules.neighbours(3))

    def test_four_rotations_return_a_piece_upright(self):
        board = rules.solved_board(15)
        for turns in (1, 2, 3, 0):
            board, _ = rules.apply_move(board, rules.ROTATE, 0)
            self.assertEqual(board[0][1], turns)

    def test_scramble_keeps_every_piece_and_turns_the_requested_number(self):
        for set_aside in (0, 3, 15):
            board = rules.scramble(set_aside, 60, 11, random.Random(set_aside))
            self.assertEqual(sorted(entry[0] for entry in board if entry), [c for c in range(16) if c != set_aside])
            self.assertEqual(sum(1 for entry in board if entry and entry[1]), 11)
            self.assertFalse(rules.is_solved(board, set_aside))


class PuzzleTestCase(PrivateMediaTestCase):
    def setUp(self):
        self.staff = make_user("gm", age=40, is_staff=True)
        self.player = make_user("player", age=25)
        self.other = make_user("other", age=30)
        self.ticket = create_ticket(self.staff, TicketType.GENERAL)
        self.ticket.participants.add(self.player)
        self.puzzle = SlidePuzzle.objects.create(ticket=self.ticket, image=square_upload())
        self.question = self.puzzle.moves_question

    def answer_survey(self, user, count, title="Moves"):
        survey = Survey.objects.create(title=f"{title} {user.pk}")
        link = SurveyQuestion.objects.create(survey=survey, question=self.question)
        SurveyAssignment.objects.create(survey=survey, user=user)
        form = SurveyResponseForm({f"question_{link.pk}": str(count)}, survey=survey)
        self.assertTrue(form.is_valid(), form.errors)
        form.save(user=user)

    def daily_moves_for_user(self, user):
        return PuzzleParticipant.objects.get(puzzle=self.puzzle, user=user).daily_moves

    def one_move_from_solved(self):
        board, _ = rules.apply_move(rules.solved_board(15), rules.SLIDE, 14)
        self.puzzle.board = board
        self.puzzle.save(update_fields=["board"])


class DailyMovesTests(PuzzleTestCase):
    def test_survey_answer_sets_daily_moves_and_adds_up(self):
        self.answer_survey(self.player, 2)
        self.assertEqual(self.daily_moves_for_user(self.player), 2)
        self.answer_survey(self.player, 3, title="Later")
        self.assertEqual(self.daily_moves_for_user(self.player), 5)

    def test_answers_given_before_joining_still_count(self):
        self.answer_survey(self.other, 4)
        self.ticket.participants.add(self.other)
        self.assertEqual(self.daily_moves_for_user(self.other), 4)

    def test_answering_with_moves_joins_the_ticket(self):
        self.answer_survey(self.other, 3)
        self.assertTrue(self.ticket.has_participant(self.other))
        self.assertEqual(self.daily_moves_for_user(self.other), 3)

    def test_answering_zero_or_after_closing_does_not_join(self):
        self.answer_survey(self.other, 0)
        self.assertFalse(self.ticket.has_participant(self.other))
        Ticket.objects.filter(pk=self.ticket.pk).update(status=TicketStatus.CLOSED)
        self.answer_survey(self.staff, 3)
        self.assertFalse(self.ticket.has_participant(self.staff))

    def test_players_follow_the_ticket_participants(self):
        self.ticket.participants.add(self.other)
        self.ticket.participants.remove(self.player)
        self.assertEqual([row.user for row in self.puzzle.players.all()], [self.other])
        self.player.shared_tickets.add(self.ticket)
        self.assertEqual(self.puzzle.players.count(), 2)

    def test_only_whole_numbers_are_accepted(self):
        survey = Survey.objects.create(title="Check")
        link = SurveyQuestion.objects.create(survey=survey, question=self.question)
        for bad in ("1.5", "-1", "lots", "1001", ""):
            form = SurveyResponseForm({f"question_{link.pk}": bad}, survey=survey)
            self.assertFalse(form.is_valid(), bad)


class MoveTests(PuzzleTestCase):
    def setUp(self):
        super().setUp()
        self.answer_survey(self.player, 2)

    def rotate(self, user=None, version=None):
        self.puzzle.refresh_from_db()
        cell = next(i for i, entry in enumerate(self.puzzle.board) if entry)
        return make_move(
            self.puzzle,
            user or self.player,
            rules.ROTATE,
            cell,
            self.puzzle.version if version is None else version,
        )

    def test_daily_moves_limit_moves_per_day(self):
        self.rotate()
        self.rotate()
        with self.assertRaisesMessage(PuzzleError, "out of moves"):
            self.rotate()
        self.assertEqual(PuzzleMove.objects.count(), 2)

    def test_moves_reset_at_midnight(self):
        self.rotate()
        self.rotate()
        PuzzleMove.objects.update(created_at=timezone.now() - timedelta(days=1))
        self.rotate()
        self.assertEqual(self.puzzle.players.get(user=self.player).moves_left(), 1)

    def test_a_move_against_an_old_board_is_refused_and_not_spent(self):
        old_version = self.puzzle.version
        self.rotate()
        with self.assertRaises(StaleBoard):
            self.rotate(version=old_version)
        self.assertEqual(PuzzleMove.objects.count(), 1)

    def test_outsiders_and_players_without_daily_moves_cannot_move(self):
        with self.assertRaises(PuzzleError):
            self.rotate(user=self.other)
        self.ticket.participants.add(self.other)
        with self.assertRaises(PuzzleError):
            self.rotate(user=self.other)

    def test_final_move_solves_locks_and_announces(self):
        self.one_move_from_solved()
        solved = make_move(self.puzzle, self.player, rules.SLIDE, 15, self.puzzle.version)
        self.assertTrue(solved.is_solved)
        self.assertIn("solved", self.ticket.messages.last().body)
        with self.assertRaisesMessage(PuzzleError, "already solved"):
            self.rotate()

    def test_closed_ticket_locks_the_puzzle(self):
        Ticket.objects.filter(pk=self.ticket.pk).update(status=TicketStatus.CLOSED)
        with self.assertRaisesMessage(PuzzleError, "closed"):
            self.rotate()


class PuzzleViewTests(PuzzleTestCase):
    def setUp(self):
        super().setUp()
        self.answer_survey(self.player, 2)
        self.detail_url = reverse("tickets:detail", args=[self.ticket.pk])
        self.state_url = reverse("puzzles:state", args=[self.puzzle.pk])

    def tile_url(self, piece):
        return reverse("puzzles:tile", args=[self.puzzle.pk, tile_token(self.puzzle, piece)])

    def test_player_sees_the_board_on_the_ticket(self):
        self.client.force_login(self.player)
        response = self.client.get(self.detail_url)
        self.assertContains(response, "Slide Puzzle")
        self.assertContains(response, "slide-puzzle-state")

    def test_participant_without_daily_moves_sees_the_thread_but_no_pieces(self):
        self.ticket.participants.add(self.other)
        self.client.force_login(self.other)
        response = self.client.get(self.detail_url)
        self.assertContains(response, "puzzle is locked for you")
        self.assertNotContains(response, "/tiles/")
        self.assertEqual(self.client.get(self.state_url).status_code, 403)
        self.assertEqual(self.client.get(self.tile_url(0)).status_code, 403)

    def test_non_participant_sees_nothing(self):
        self.client.force_login(self.other)
        for url in (self.detail_url, self.state_url, self.tile_url(0)):
            self.assertEqual(self.client.get(url).status_code, 403, url)

    def test_tiles_are_served_as_separate_pieces(self):
        self.client.force_login(self.player)
        response = self.client.get(self.tile_url(5))
        self.assertEqual(response["Content-Type"], "image/jpeg")
        self.assertEqual(Image.open(BytesIO(response.content)).size, (100, 100))
        wrong = reverse("puzzles:tile", args=[self.puzzle.pk, "0" * 24])
        self.assertEqual(self.client.get(wrong).status_code, 404)

    def test_move_endpoint_returns_the_new_state(self):
        self.one_move_from_solved()
        self.client.force_login(self.player)
        url = reverse("puzzles:move", args=[self.puzzle.pk])
        stale = self.client.post(url, {"kind": "slide", "cell": 15, "version": self.puzzle.version + 1})
        self.assertEqual(stale.status_code, 409)

        response = self.client.post(url, {"kind": "slide", "cell": 15, "version": self.puzzle.version})
        state = response.json()["state"]
        self.assertTrue(state["solved"])
        self.assertEqual(state["movesLeft"], 1)
        self.assertNotIn(None, state["cells"])  # the held-out piece is in place

    def test_everyone_shares_one_board_and_one_history(self):
        self.ticket.participants.add(self.other)
        self.answer_survey(self.other, 1, title="Second")
        for user in (self.player, self.other):
            self.puzzle.refresh_from_db()
            cell = next(i for i, entry in enumerate(self.puzzle.board) if entry)
            make_move(self.puzzle, user, rules.ROTATE, cell, self.puzzle.version)

        seen = []
        for viewer in (self.player, self.other, self.staff):
            self.client.force_login(viewer)
            state = self.client.get(self.state_url).json()
            self.assertEqual(len(state["history"]), 2)
            self.assertEqual(len({move["who"] for move in state["history"]}), 2)
            seen.append((state["version"], [cell and cell["turns"] for cell in state["cells"]]))
        self.assertEqual(seen, [seen[0]] * 3)

    def test_staff_can_watch_but_not_move(self):
        watcher = make_user("gm2", age=40, is_staff=True)
        self.client.force_login(watcher)
        self.assertFalse(self.client.get(self.state_url).json()["isPlayer"])


class GeneralTicketTests(PuzzleTestCase):
    def test_only_staff_can_open_one(self):
        with self.assertRaises(TicketError):
            create_ticket(self.player, TicketType.GENERAL)

    def test_participants_can_chat_without_emailing_anyone(self):
        self.client.force_login(self.player)
        self.client.post(reverse("tickets:post_message", args=[self.ticket.pk]), {"body": "Move the corner?"})
        self.assertEqual(self.ticket.messages.filter(author=self.player).count(), 1)
        self.assertEqual(mail.outbox, [])

    def test_shared_ticket_is_listed_on_a_participants_dashboard(self):
        self.client.force_login(self.player)
        response = self.client.get(reverse("accounts:dashboard"))
        self.assertEqual(response.context["open_tickets"], [self.ticket])

    def test_staff_who_opened_it_can_close_it(self):
        self.client.force_login(self.staff)
        self.client.post(reverse("tickets:resolve", args=[self.ticket.pk]), {"note": "Thanks all"})
        self.ticket.refresh_from_db()
        self.assertEqual((self.ticket.status, self.ticket.outcome), (TicketStatus.CLOSED, ""))
        self.assertContains(self.client.get(reverse("tickets:detail", args=[self.ticket.pk])), "Closed")

    def test_participants_cannot_close_it(self):
        self.client.force_login(self.player)
        response = self.client.post(reverse("tickets:resolve", args=[self.ticket.pk]))
        self.assertEqual(response.status_code, 403)


class ParentViewTests(PuzzleTestCase):
    def setUp(self):
        super().setUp()
        self.parent = make_user("parent", age=45)
        self.junior = make_user("junior", age=15, parent_account=self.parent)
        self.ticket.participants.add(self.junior)
        self.detail_url = reverse("tickets:detail", args=[self.ticket.pk])
        self.state_url = reverse("puzzles:state", args=[self.puzzle.pk])
        self.client.force_login(self.parent)

    def test_linked_parent_can_view_but_not_post_or_move(self):
        self.answer_survey(self.junior, 2)
        response = self.client.get(self.detail_url)
        self.assertContains(response, "your child is on it")
        self.assertContains(response, "slide-puzzle-state")
        state = self.client.get(self.state_url).json()
        self.assertEqual((state["isPlayer"], state["movesLeft"]), (False, 0))

        post = self.client.post(reverse("tickets:post_message", args=[self.ticket.pk]), {"body": "Hello"})
        self.assertEqual(post.status_code, 403)
        move = self.client.post(
            reverse("puzzles:move", args=[self.puzzle.pk]),
            {"kind": "rotate", "cell": 0, "version": self.puzzle.version},
        )
        self.assertEqual(move.status_code, 400)
        self.assertEqual(PuzzleMove.objects.count(), 0)
        self.assertEqual(self.puzzle.players.filter(user=self.parent).count(), 0)

        dashboard = self.client.get(reverse("accounts:dashboard"))
        self.assertEqual(dashboard.context["household_tickets"], [self.ticket])

    def test_board_stays_hidden_until_the_junior_has_moves(self):
        self.assertContains(self.client.get(self.detail_url), "once your child has")
        self.assertEqual(self.client.get(self.state_url).status_code, 403)

    def test_unconfirmed_or_former_links_see_nothing(self):
        self.junior.parent_account = None
        self.junior.pending_guardian = self.parent
        self.junior.save()
        self.assertEqual(self.client.get(self.detail_url).status_code, 403)

    def test_parent_of_a_senior_sees_nothing(self):
        self.ticket.participants.remove(self.junior)
        self.player.parent_account = self.parent
        self.player.save()
        self.assertEqual(self.client.get(self.detail_url).status_code, 403)


class AdminTests(PuzzleTestCase):
    def setUp(self):
        super().setUp()
        self.admin = make_user("boss", age=40, is_staff=True, is_superuser=True)
        self.client.force_login(self.admin)

    def test_staff_open_a_general_ticket_with_participants(self):
        url = reverse("admin:tickets_ticket_add")
        self.assertEqual(self.client.get(url).status_code, 200)
        data = {"subject": "Map puzzle", "participants": [self.player.pk, self.other.pk]}
        data.update({"messages-TOTAL_FORMS": 0, "messages-INITIAL_FORMS": 0})
        self.client.post(url, data)
        ticket = Ticket.objects.get(subject="Map puzzle")
        self.assertEqual((ticket.requester, ticket.ticket_type), (self.admin, TicketType.GENERAL))
        self.assertEqual(ticket.participants.count(), 2)
        self.assertEqual(ticket.messages.count(), 1)

    def test_juniors_can_be_added_and_play(self):
        junior = make_user("junior", age=15)
        self.client.post(
            reverse("admin:tickets_ticket_add"),
            {
                "subject": "All ages",
                "participants": [junior.pk],
                "messages-TOTAL_FORMS": 0,
                "messages-INITIAL_FORMS": 0,
            },
        )
        self.assertTrue(Ticket.objects.get(subject="All ages").has_participant(junior))

        self.ticket.participants.add(junior)
        self.answer_survey(junior, 1)
        cell = next(i for i, entry in enumerate(self.puzzle.board) if entry)
        make_move(self.puzzle, junior, rules.ROTATE, cell, self.puzzle.version)
        self.assertEqual(PuzzleMove.objects.get().user, junior)

    def test_tickets_that_cannot_be_edited_still_open_read_only(self):
        student = create_ticket(self.other, TicketType.STUDENT_STATUS)
        Ticket.objects.filter(pk=self.ticket.pk).update(status=TicketStatus.CLOSED)
        for ticket in (student, self.ticket):
            response = self.client.get(reverse("admin:tickets_ticket_change", args=[ticket.pk]))
            self.assertFalse(response.context["has_change_permission"])
            self.assertNotContains(response, 'name="participants"')

    def test_adding_a_puzzle_creates_its_survey(self):
        ticket = create_ticket(self.staff, TicketType.GENERAL)
        ticket.participants.add(self.player)
        response = self.client.post(
            reverse("admin:puzzles_slidepuzzle_add"),
            {
                "ticket": ticket.pk,
                "question_text": "How many quests?",
                "image": square_upload(),
                "set_aside_piece": 16,
                "scramble_slides": 5,
                "scramble_turned_pieces": 0,
            },
            follow=True,
        )
        puzzle = ticket.slide_puzzle
        self.assertNotEqual(puzzle.moves_question, self.question)
        self.assertEqual(puzzle.moves_question.text, "How many quests?")
        survey = Survey.objects.get(survey_questions__question=puzzle.moves_question)
        self.assertContains(response, reverse("admin:surveys_survey_change", args=[survey.pk]))

        # Answering that survey is what gives a player their moves.
        link = survey.survey_questions.get()
        form = SurveyResponseForm({f"question_{link.pk}": "3"}, survey=survey)
        self.assertTrue(form.is_valid(), form.errors)
        form.save(user=self.player)
        self.assertEqual(puzzle.players.get(user=self.player).daily_moves, 3)

        change_url = reverse("admin:puzzles_slidepuzzle_change", args=[puzzle.pk])
        self.assertContains(self.client.get(change_url), "Puzzle Survey:")

    def test_puzzle_pages_load_and_reject_a_non_square_image(self):
        for url in (
            reverse("admin:puzzles_slidepuzzle_add"),
            reverse("admin:puzzles_slidepuzzle_change", args=[self.puzzle.pk]),
            reverse("admin:tickets_ticket_change", args=[self.ticket.pk]),
        ):
            self.assertEqual(self.client.get(url).status_code, 200, url)

        buffer = BytesIO()
        Image.new("RGB", (500, 400), "red").save(buffer, format="PNG")
        ticket = create_ticket(self.staff, TicketType.GENERAL)
        response = self.client.post(
            reverse("admin:puzzles_slidepuzzle_add"),
            {
                "ticket": ticket.pk,
                "question_text": "",
                "image": SimpleUploadedFile("wide.png", buffer.getvalue(), content_type="image/png"),
                "set_aside_piece": 16,
                "scramble_slides": 5,
                "scramble_turned_pieces": 0,
            },
        )
        self.assertContains(response, "must be square")

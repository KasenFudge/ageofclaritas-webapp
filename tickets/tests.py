import shutil
import tempfile
from dataclasses import replace
from datetime import date, timedelta
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from .crypto import decrypt_bytes
from .models import Ticket, TicketAttachment, TicketMessage, TicketOutcome, TicketStatus, TicketType
from .services import TicketError, create_ticket, post_message, resolve_ticket
from .types import TICKET_TYPES

User = get_user_model()


def born_years_ago(years):
    today = timezone.localdate()
    return today.replace(year=today.year - years) - timedelta(days=1)


def make_user(username, age=30, **extra):
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="pw12345!",
        date_of_birth=born_years_ago(age),
        **extra,
    )


def png_upload(name="id.png", size=(40, 30)):
    buffer = BytesIO()
    Image.new("RGB", size, "red").save(buffer, format="PNG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")


class PrivateMediaTestCase(TestCase):
    """Points attachment storage at a throwaway directory."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._private_root = tempfile.mkdtemp()
        cls._override = override_settings(PRIVATE_MEDIA_ROOT=cls._private_root)
        cls._override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._override.disable()
        shutil.rmtree(cls._private_root, ignore_errors=True)
        super().tearDownClass()


class CreateTicketTests(PrivateMediaTestCase):
    def test_senior_can_open_student_status_ticket_with_intro_message(self):
        user = make_user("senior", age=22)
        ticket = create_ticket(user, TicketType.STUDENT_STATUS)

        self.assertEqual(ticket.status, TicketStatus.OPEN)
        intro = ticket.messages.get()
        self.assertTrue(intro.is_system)
        self.assertIsNone(intro.author)
        self.assertIn("student ID", intro.body)

    def test_junior_cannot_open_student_status_ticket(self):
        with self.assertRaises(TicketError):
            create_ticket(make_user("junior", age=15), TicketType.STUDENT_STATUS)

    def test_cannot_open_a_second_ticket_while_one_is_open(self):
        user = make_user("senior", age=22)
        create_ticket(user, TicketType.STUDENT_STATUS)
        with self.assertRaises(TicketError):
            create_ticket(user, TicketType.STUDENT_STATUS)

    def test_types_that_allow_it_can_have_several_open_tickets(self):
        user = make_user("senior", age=22)
        config = replace(TICKET_TYPES[TicketType.STUDENT_STATUS], allow_multiple_open=True)
        with patch.dict(TICKET_TYPES, {TicketType.STUDENT_STATUS: config}):
            create_ticket(user, TicketType.STUDENT_STATUS)
            create_ticket(user, TicketType.STUDENT_STATUS)
        self.assertEqual(Ticket.objects.filter(requester=user).count(), 2)

    def test_active_student_cannot_request_again(self):
        user = make_user("student", age=22, is_student=True)
        with self.assertRaises(TicketError):
            create_ticket(user, TicketType.STUDENT_STATUS)


class ResolveTicketTests(PrivateMediaTestCase):
    def setUp(self):
        self.user = make_user("senior", age=22)
        self.staff = make_user("gm", age=40, is_staff=True)
        self.ticket = create_ticket(self.user, TicketType.STUDENT_STATUS)

    def test_approve_grants_student_status_until_expiry(self):
        expires = date.today() + timedelta(days=200)
        resolve_ticket(self.ticket, self.staff, approve=True, note="Looks good.", expires=expires)

        self.user.refresh_from_db()
        self.assertTrue(self.user.is_student)
        self.assertEqual(self.user.student_status_expires, expires)
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, TicketStatus.CLOSED)
        self.assertEqual(self.ticket.outcome, TicketOutcome.APPROVED)
        self.assertEqual(self.ticket.resolved_by, self.staff)
        self.assertIn("Looks good.", self.ticket.messages.last().body)

    def test_deny_leaves_the_user_unchanged(self):
        resolve_ticket(self.ticket, self.staff, approve=False, note="Photo was blurry.")

        self.user.refresh_from_db()
        self.assertFalse(self.user.is_student)
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, TicketStatus.CLOSED)
        self.assertEqual(self.ticket.outcome, TicketOutcome.DENIED)

    def test_resolved_ticket_cannot_be_resolved_again_or_take_messages(self):
        resolve_ticket(self.ticket, self.staff, approve=False)
        with self.assertRaises(TicketError):
            resolve_ticket(self.ticket, self.staff, approve=False)
        self.ticket.refresh_from_db()
        with self.assertRaises(TicketError):
            post_message(self.ticket, self.user, "hello?")

    def test_staff_cannot_resolve_their_own_ticket(self):
        own = create_ticket(make_user("gm_student", age=30, is_staff=True), TicketType.STUDENT_STATUS)
        with self.assertRaises(TicketError):
            resolve_ticket(own, own.requester, approve=True, expires=date.today())

    def test_new_ticket_allowed_after_previous_one_resolved(self):
        resolve_ticket(self.ticket, self.staff, approve=False)
        create_ticket(self.user, TicketType.STUDENT_STATUS)


class EncryptionTests(PrivateMediaTestCase):
    def test_message_body_round_trips_but_is_ciphertext_in_the_database(self):
        user = make_user("senior", age=22)
        ticket = create_ticket(user, TicketType.STUDENT_STATUS)
        message = post_message(ticket, user, "my secret note")

        self.assertEqual(TicketMessage.objects.get(pk=message.pk).body, "my secret note")
        with connection.cursor() as cursor:
            cursor.execute("SELECT body FROM tickets_ticketmessage WHERE id = %s", [message.pk])
            raw = cursor.fetchone()[0]
        self.assertNotIn("secret", raw)

    def test_attachment_is_encrypted_on_disk_and_stripped_to_an_image(self):
        user = make_user("senior", age=22)
        ticket = create_ticket(user, TicketType.STUDENT_STATUS)
        message = post_message(ticket, user, image=png_upload())

        attachment = TicketAttachment.objects.get(message=message)
        self.assertEqual(attachment.content_type, "image/png")
        with attachment.file.open("rb") as stored:
            raw = stored.read()
        self.assertFalse(raw.startswith(b"\x89PNG"))
        self.assertTrue(decrypt_bytes(raw).startswith(b"\x89PNG"))

    def test_non_image_upload_is_rejected(self):
        user = make_user("senior", age=22)
        ticket = create_ticket(user, TicketType.STUDENT_STATUS)
        fake = SimpleUploadedFile("id.png", b"not really an image", content_type="image/png")
        with self.assertRaises(TicketError):
            post_message(ticket, user, image=fake)
        self.assertFalse(TicketAttachment.objects.exists())


class TicketViewTests(PrivateMediaTestCase):
    def setUp(self):
        self.user = make_user("senior", age=22)
        self.other = make_user("other", age=25)
        self.staff = make_user("gm", age=40, is_staff=True)
        self.ticket = create_ticket(self.user, TicketType.STUDENT_STATUS)

    def test_create_student_status_view_opens_ticket_and_sends_emails(self):
        user = make_user("fresh", age=30)
        self.client.force_login(user)
        response = self.client.post(reverse("tickets:create_student_status"))

        ticket = Ticket.objects.get(requester=user)
        self.assertRedirects(response, reverse("tickets:detail", args=[ticket.pk]))
        recipients = sorted(address for sent in mail.outbox for address in sent.to)
        self.assertEqual(recipients, sorted([user.email, self.staff.email]))

    def test_junior_gets_error_instead_of_ticket(self):
        junior = make_user("junior", age=15)
        self.client.force_login(junior)
        self.client.post(reverse("tickets:create_student_status"))
        self.assertFalse(Ticket.objects.filter(requester=junior).exists())

    def test_ticket_is_only_visible_to_requester_and_staff(self):
        url = reverse("tickets:detail", args=[self.ticket.pk])
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_thread_poll_returns_204_until_something_new_arrives(self):
        url = reverse("tickets:thread", args=[self.ticket.pk])
        self.client.force_login(self.user)
        latest = self.ticket.messages.order_by("-id").first().pk
        self.assertEqual(self.client.get(url, {"after": latest}).status_code, 204)

        post_message(self.ticket, self.staff, "Hello there")
        response = self.client.get(url, {"after": latest})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Hello there")
        self.assertEqual(response["X-Last-Message-Id"], str(self.ticket.messages.order_by("-id").first().pk))

    def test_thread_poll_is_access_controlled(self):
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse("tickets:thread", args=[self.ticket.pk])).status_code, 403)

    def test_attachment_download_is_access_controlled_and_decrypted(self):
        message = post_message(self.ticket, self.user, image=png_upload())
        url = reverse("tickets:attachment", args=[message.attachments.get().pk])

        self.client.force_login(self.other)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.user)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertTrue(response.content.startswith(b"\x89PNG"))

    def test_only_staff_can_see_queue_or_resolve(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("tickets:queue")).status_code, 403)
        resolve_url = reverse("tickets:resolve", args=[self.ticket.pk])
        self.assertEqual(self.client.post(resolve_url, {"decision": "deny"}).status_code, 403)

        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse("tickets:queue")).status_code, 200)

    def test_staff_approval_requires_an_expiry_and_applies_it(self):
        self.client.force_login(self.staff)
        resolve_url = reverse("tickets:resolve", args=[self.ticket.pk])

        self.client.post(resolve_url, {"decision": "approve"})
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, TicketStatus.OPEN)

        expires = date.today() + timedelta(days=100)
        self.client.post(resolve_url, {"decision": "approve", "expires": expires.isoformat()})
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, TicketStatus.CLOSED)
        self.assertEqual(self.ticket.outcome, TicketOutcome.APPROVED)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_student)

    def test_message_emails_go_to_the_other_side_without_the_body(self):
        self.client.force_login(self.staff)
        self.client.post(
            reverse("tickets:post_message", args=[self.ticket.pk]), {"body": "Please send a clearer photo"}
        )
        self.assertEqual([sent.to for sent in mail.outbox], [[self.user.email]])
        self.assertNotIn("clearer photo", mail.outbox[0].body)

        mail.outbox.clear()
        self.client.force_login(self.user)
        self.client.post(reverse("tickets:post_message", args=[self.ticket.pk]), {"body": "Here you go"})
        self.assertEqual([sent.to for sent in mail.outbox], [[self.staff.email]])

    def test_dashboard_lists_tickets_and_offers_request_button(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("accounts:dashboard"))
        self.assertContains(response, "Student status request pending")

        resolve_ticket(self.ticket, self.staff, approve=False)
        response = self.client.get(reverse("accounts:dashboard"))
        self.assertContains(response, "Request Student Status")
        self.assertEqual(len(response.context["past_tickets"]), 1)


class HouseholdAccessTests(PrivateMediaTestCase):
    def setUp(self):
        self.parent = make_user("parent", age=40)
        self.child = make_user("child", age=15, parent_account=self.parent)
        self.stranger = make_user("stranger", age=40)
        self.staff = make_user("gm", age=40, is_staff=True)
        self.ticket = Ticket.objects.create(requester=self.child, ticket_type=TicketType.STUDENT_STATUS)
        TicketMessage.objects.create(ticket=self.ticket, is_system=True, body="intro")

    def test_parent_can_view_but_unrelated_adults_cannot(self):
        url = reverse("tickets:detail", args=[self.ticket.pk])
        self.client.force_login(self.parent)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["can_resolve"])
        self.client.force_login(self.stranger)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_parent_can_reply_and_it_alerts_staff(self):
        self.client.force_login(self.parent)
        self.client.post(reverse("tickets:post_message", args=[self.ticket.pk]), {"body": "Adding context"})
        self.assertEqual(self.ticket.messages.filter(author=self.parent).count(), 1)
        self.assertEqual([sent.to for sent in mail.outbox], [[self.staff.email]])

    def test_parent_can_open_attachments_but_not_resolve(self):
        message = post_message(self.ticket, self.child, image=png_upload())
        self.client.force_login(self.parent)
        self.assertEqual(
            self.client.get(reverse("tickets:attachment", args=[message.attachments.get().pk])).status_code, 200
        )
        self.assertEqual(
            self.client.post(reverse("tickets:resolve", args=[self.ticket.pk]), {"decision": "deny"}).status_code, 403
        )

    def test_parent_dashboard_lists_childs_tickets(self):
        self.client.force_login(self.parent)
        response = self.client.get(reverse("accounts:dashboard"))
        self.assertEqual(response.context["household_tickets"], [self.ticket])
        self.assertEqual(response.context["open_ticket_total"], 1)

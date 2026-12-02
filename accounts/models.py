from datetime import date

from django.conf import settings
from django.contrib import admin
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

# Youngest age that may create an account on their own. Anyone younger is added
# by a parent or guardian from the Household section of their dashboard.
MINOR_SELF_SIGNUP_AGE = 13

# Children added without an email still need a unique one at the model level; see
# accounts.utils.dependent_placeholder_email.
DEPENDENT_EMAIL_DOMAIN = "dependent.invalid"


# Create your models here.
class CustomUser(AbstractUser):
    email = models.EmailField(unique=True)
    date_of_birth = models.DateField()

    is_student = models.BooleanField(default=False)
    student_status_expires = models.DateField(null=True, blank=True)

    is_veteran = models.BooleanField(
        default=False, help_text="Designates whether this player attended LARP events prior to the new site."
    )

    @property
    def has_valid_student_discount(self):
        """
        Dynamically checks if the user is a student. If their expiration
        date has passed, it automatically updates the database to reset their status.
        """
        if not self.is_student:
            return False

        if self.student_status_expires:
            # Check if today's date has passed the expiration date
            if timezone.now().date() > self.student_status_expires:
                # The status has expired! Turn off the flags and save to the database
                self.is_student = False
                self.student_status_expires = None
                self.save(update_fields=["is_student", "student_status_expires"])
                return False

        # If they are a student and either have no expiration date or haven't reached it yet
        return True

    @property
    def can_manage_dependents(self):
        """Only unlinked adults (18+) may add dependents or request a guardian link."""
        return self.parent_account_id is None and self.age is not None and self.age >= 18

    @property
    def is_senior(self):
        """Old enough (18+) for Senior events and the things only adults can request, such as student status."""
        return self.age is not None and self.age >= 18

    @property
    def needs_guardian_link(self):
        """A self-registered minor with no confirmed guardian. Nothing is blocked on this
        directly (minors can never sign their own waiver, which is the real gate); it only
        drives the guidance telling them to get linked. Always False for children a parent
        added, since they have parent_account set at creation."""
        return self.age is not None and self.age < 18 and self.parent_account_id is None

    @property
    def has_real_email(self):
        """False for children added without an email, who carry a placeholder address."""
        return bool(self.email) and not self.email.endswith(f"@{DEPENDENT_EMAIL_DOMAIN}")

    # A registered parent account that can manage, register, and purchase event tickets for child accounts.
    parent_account = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="child_accounts",
        help_text=(
            "Links this profile to a primary adult guardian account. "
            "Enables unified family checkouts and minor event registration management."
        ),
    )

    # Set when an adult has requested to become this user's guardian, pending their approval.
    pending_guardian = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pending_dependents",
        help_text="An adult account has requested to link as this user's guardian; awaiting approval.",
    )

    REQUIRED_FIELDS = ["email", "date_of_birth"]

    # Users age as of a given date, calculated when called.
    def age_on(self, on_date: date) -> int | None:
        if not self.date_of_birth:
            return None

        dob = self.date_of_birth
        years = on_date.year - dob.year

        # Subtract 1 if birthday hasn't happened yet this year
        if (on_date.month, on_date.day) < (dob.month, dob.day):
            years -= 1

        return years

    @property
    @admin.display(description="Age", ordering="date_of_birth")
    def age(self):
        return self.age_on(timezone.localdate())

    def has_signed_active_waiver(self):
        waiver = Waiver.objects.filter(is_active=True).first()
        if not waiver:  # No Active Waiver Found
            return True
        return WaiverSignature.objects.filter(user=self, waiver=waiver).exists()

    def __str__(self):
        return f"{self.get_full_name() or self.username}"

    def clean(self):
        """
        Validates model integrity constraints before database serialization.
        """
        super().clean()

        if self.parent_account:
            # 1. Prevent a user from assigning themselves as their own parent
            if self.parent_account_id == self.id:
                raise ValidationError({"parent_account": "An account cannot be assigned as its own parent profile."})

            # 2. Enforce that the target parent account must be an adult (18+) as of today
            today = timezone.localdate()
            parent_age = self.parent_account.age_on(today)

            if parent_age < 18:
                raise ValidationError(
                    {
                        "parent_account": (
                            f"The selected parent account belongs to a minor ({parent_age} years old).\n"
                            f"Parent accounts must be an adult (18+)."
                        )
                    }
                )

    def save(self, *args, **kwargs):
        """
        Overrides the save method to force clean validation check before writing to the DB.
        """
        self.full_clean()  # Forces the clean() rules above to execute on .save() calls
        super().save(*args, **kwargs)

    class Meta:
        ordering = ["last_name", "first_name", "username"]

    # Later on will have stuff for characters here, will probably create a whole seperate app for them down the
    # line because it will get complicated. A foreign key relation.


class Waiver(models.Model):
    title = models.CharField(max_length=50)
    effective_date = models.DateField(auto_now_add=True)
    content = models.TextField()
    is_active = models.BooleanField(default=True, help_text="Only one waiver should be active at a time.")

    class Meta:
        ordering = ["-effective_date"]

    def save(self, *args, **kwargs):
        # If this waiver is being set to active, deactivate all other waivers.
        if self.is_active:
            Waiver.objects.exclude(pk=self.pk).update(is_active=False)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.title} {self.effective_date.year}"


class WaiverSignature(models.Model):
    # This now points directly to your CustomUser
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="waiver_signatures")
    waiver = models.ForeignKey(Waiver, on_delete=models.CASCADE, related_name="signatures")
    signed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        # Prevents a user from signing the same version of a waiver twice
        unique_together = ("user", "waiver")

    def __str__(self):
        return f"{self.user.username} {self.waiver.title} Signature"

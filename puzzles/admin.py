from django import forms
from django.contrib import admin, messages
from django.urls import reverse
from django.utils.html import format_html
from PIL import Image, UnidentifiedImageError

from surveys.models import Survey

from .models import DEFAULT_QUESTION_TEXT, PuzzleMove, PuzzleParticipant, SlidePuzzle

# Constants used to control the size that we allow the image to be
MIN_IMAGE_SIDE = 400
MAX_IMAGE_BYTES = 10 * 1024 * 1024


class SlidePuzzleForm(forms.ModelForm):
    # Only asked when adding. Not required, so that saving an existing puzzle doesn't expect it.
    question_text = forms.CharField(
        label="Survey question",
        max_length=300,
        required=False,
        initial=DEFAULT_QUESTION_TEXT,
        widget=forms.TextInput(attrs={"size": 60}),
        help_text="Creates a new survey. Answering 1 or more joins the ticket with that many daily moves.",
    )

    class Meta:
        model = SlidePuzzle
        fields = "__all__"
        widgets = {"image": forms.FileInput(attrs={"accept": "image/jpeg,image/png,image/webp"})}

    def clean_image(self):
        upload = self.cleaned_data.get("image")
        if not upload or "image" not in self.changed_data:
            return upload
        if upload.size > MAX_IMAGE_BYTES:
            raise forms.ValidationError("Please keep the image under 10 MB.")
        try:
            image = Image.open(upload)
            width, height = image.size
            image_format = image.format
            image.verify()
        except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError):
            raise forms.ValidationError("That file isn't a valid image.") from None
        if image_format not in ("JPEG", "PNG", "WEBP"):
            raise forms.ValidationError("Please upload a JPEG, PNG, or WebP image.")
        if width != height:
            raise forms.ValidationError(f"The image must be square. This one is {width}x{height}.")
        if width < MIN_IMAGE_SIDE:
            raise forms.ValidationError(f"The image must be at least {MIN_IMAGE_SIDE}x{MIN_IMAGE_SIDE}.")
        upload.seek(0)
        return upload


class PuzzleParticipantInline(admin.TabularInline):
    model = PuzzleParticipant
    extra = 0
    fields = ["user", "daily_moves", "moves_left_today"]
    readonly_fields = ["user", "moves_left_today"]
    can_delete = False
    verbose_name_plural = "Players (add or remove them on the ticket)"

    def has_add_permission(self, request, obj=None):
        return False

    @admin.display(description="Moves left today")
    def moves_left_today(self, obj):
        return obj.moves_left()


class PuzzleMoveInline(admin.TabularInline):
    model = PuzzleMove
    extra = 0
    fields = ["created_at", "user", "kind", "position_label"]
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(SlidePuzzle)
class SlidePuzzleAdmin(admin.ModelAdmin):
    form = SlidePuzzleForm
    list_display = ["ticket", "solved_at", "created_at"]
    actions = ["scramble_again"]

    def get_fields(self, request, obj=None):
        source = "survey_link" if obj else "question_text"
        return ["ticket", source, "image", "set_aside_piece", "scramble_slides", "scramble_turned_pieces"]

    def get_readonly_fields(self, request, obj=None):
        # The board was built around these, so changing them means starting a new puzzle.
        return ["ticket", "set_aside_piece", "survey_link"] if obj else []

    def get_inlines(self, request, obj):
        return [PuzzleParticipantInline, PuzzleMoveInline] if obj else []

    @staticmethod
    def _survey_for(puzzle):
        # The oldest survey with this question is the one made alongside the puzzle.
        return Survey.objects.filter(survey_questions__question_id=puzzle.moves_question_id).order_by("pk").first()

    @staticmethod
    def _link_to(survey):
        return format_html('<a href="{}">{}</a>', reverse("admin:surveys_survey_change", args=[survey.pk]), survey)

    @admin.display(description="Survey")
    def survey_link(self, obj):
        survey = self._survey_for(obj)
        return self._link_to(survey) if survey else "No survey asks this puzzle's question."

    def save_model(self, request, obj, form, change):
        if not change:
            obj.question_text = form.cleaned_data["question_text"]
        super().save_model(request, obj, form, change)
        if not change:
            self.message_user(
                request,
                format_html(
                    "Next, assign {} to your players. Anyone who answers 1 or more joins the ticket.",
                    self._link_to(self._survey_for(obj)),
                ),
                level=messages.WARNING,
            )

    @admin.action(description="Scramble again (resets the board; the move history is kept)")
    def scramble_again(self, request, queryset):
        for puzzle in queryset:
            puzzle.scramble()
            puzzle.save(update_fields=["board", "solved_at", "version"])
        self.message_user(request, f"Scrambled {len(queryset)} puzzle(s).", level=messages.SUCCESS)

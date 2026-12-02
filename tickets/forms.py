from django import forms

INPUT_CLASSES = (
    "w-full rounded-xl border border-slate-300 bg-white px-4 py-3 text-sm text-slate-900 "
    "focus:border-navy-500 focus:outline-none focus:ring-1 focus:ring-navy-500"
)


class TicketMessageForm(forms.Form):
    body = forms.CharField(
        required=False,
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 3, "class": INPUT_CLASSES, "placeholder": "Write a message..."}),
    )
    image = forms.ImageField(
        required=False,
        widget=forms.ClearableFileInput(attrs={"accept": "image/jpeg,image/png,image/webp", "class": "sr-only"}),
    )


class TicketResolveForm(forms.Form):
    DECISIONS = [("approve", "Approve"), ("deny", "Deny")]

    decision = forms.ChoiceField(choices=DECISIONS)
    note = forms.CharField(
        required=False,
        max_length=1000,
        label="Note to the player (optional)",
        widget=forms.Textarea(attrs={"rows": 2, "class": INPUT_CLASSES}),
    )
    expires = forms.DateField(
        required=False,
        label="Student status expires on",
        widget=forms.DateInput(attrs={"type": "date", "class": INPUT_CLASSES}),
    )

    def __init__(self, *args, needs_expiry=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.needs_expiry = needs_expiry

    def clean(self):
        cleaned = super().clean()
        if self.needs_expiry and cleaned.get("decision") == "approve" and not cleaned.get("expires"):
            self.add_error("expires", "Choose when this approval expires.")
        return cleaned

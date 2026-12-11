import re

from django import forms
from django.contrib.auth import get_user_model
from django.utils import timezone

from .copy import for_language
from .models import EventKind, ServiceJob
from .permissions import DISPATCHER, ROLE_GROUPS, TECHNICIAN
from .workflow import DURATIONS


class IntakeForm(forms.ModelForm):
    class Meta:
        model = ServiceJob
        fields = [
            "title",
            "title_tr",
            "appliance",
            "priority",
            "customer",
            "district",
            "contact",
            "address",
            "description",
            "description_tr",
        ]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 4}),
            "description_tr": forms.Textarea(attrs={"rows": 3}),
            "contact": forms.TextInput(attrs={"autocomplete": "off"}),
        }

    def __init__(self, *args, language=None, **kwargs):
        super().__init__(*args, **kwargs)
        text = for_language(language)
        for name, field in self.fields.items():
            key = {"title": "issue", "title_tr": "issue_tr"}.get(name, name)
            field.label = text[key]
        self.fields["appliance"].choices = [("", "—"), *text["appliances"].items()]
        self.fields["priority"].choices = text["priorities"].items()


class LocalDateTimeField(forms.DateTimeField):
    def to_python(self, value):
        if (
            value
            and isinstance(value, str)
            and not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", value)
        ):
            raise forms.ValidationError(self.error_messages["invalid"], code="invalid")
        return super().to_python(value)


class ScheduleForm(forms.Form):
    technician = forms.ModelChoiceField(queryset=get_user_model().objects.none())
    starts_at = LocalDateTimeField(
        widget=forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"})
    )
    duration = forms.TypedChoiceField(coerce=int, choices=[(n, str(n)) for n in DURATIONS])
    note = forms.CharField(required=False, max_length=600, widget=forms.Textarea(attrs={"rows": 2}))
    revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)

    def __init__(self, *args, language=None, job=None, **kwargs):
        if job is not None:
            initial = {"technician": job.technician_id, "revision": job.revision, "duration": 60}
            if job.starts_at:
                initial["starts_at"] = timezone.localtime(job.starts_at).strftime("%Y-%m-%dT%H:%M")
                initial["duration"] = int((job.ends_at - job.starts_at).total_seconds() / 60)
            kwargs.setdefault("initial", initial)
        super().__init__(*args, **kwargs)
        text = for_language(language)
        for name in ("technician", "starts_at", "duration", "note"):
            self.fields[name].label = text["notes" if name == "note" else name]
        field = self.fields["technician"]
        field.queryset = (
            get_user_model()
            .objects.filter(
                is_active=True,
                groups__name=ROLE_GROUPS[TECHNICIAN],
            )
            .exclude(groups__name=ROLE_GROUPS[DISPATCHER])
            .order_by("first_name", "last_name", "username")
        )
        field.label_from_instance = lambda user: user.get_full_name() or user.get_username()
        self.fields["duration"].choices = [(n, f"{n} {text['minutes']}") for n in DURATIONS]


class MoveForm(forms.Form):
    note = forms.CharField(required=False, max_length=600, widget=forms.Textarea(attrs={"rows": 3}))
    part_name = forms.CharField(max_length=120)
    quantity = forms.IntegerField(min_value=1, max_value=20, initial=1)
    revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)

    def __init__(self, *args, action, language=None, **kwargs):
        super().__init__(*args, **kwargs)
        text = for_language(language)
        self.fields["note"].label = text["notes"]
        self.fields["note"].required = action != EventKind.DIAGNOSE
        if action != EventKind.REQUEST_PARTS:
            del self.fields["part_name"]
            del self.fields["quantity"]
        else:
            self.fields["part_name"].label = text["part_name"]
            self.fields["quantity"].label = text["quantity"]

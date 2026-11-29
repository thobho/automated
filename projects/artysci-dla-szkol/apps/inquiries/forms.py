"""The inquiry form: parses the typed values; the business rules are in `services.rule_errors`."""

from django import forms
from django.utils.translation import gettext_lazy as _

from apps.artists.models import Audience

from . import services
from .models import MAX_CHILDREN, DateKind


class InquiryForm(forms.Form):
    date_kind = forms.ChoiceField(
        label=_("Termin"),
        choices=DateKind.choices,
        initial=DateKind.SPECIFIC,
        widget=forms.RadioSelect,
    )
    date_from = forms.DateField(
        label=_("Data (albo początek przedziału)"),
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    date_to = forms.DateField(
        label=_("Koniec przedziału"),
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    approx_hour = forms.TimeField(
        label=_("Przybliżona godzina (opcjonalnie)"),
        required=False,
        widget=forms.TimeInput(attrs={"type": "time"}),
    )
    place = forms.CharField(label=_("Miejsce"), max_length=300)
    children_count = forms.IntegerField(
        label=_("Liczba dzieci"),
        widget=forms.NumberInput(attrs={"min": 1, "max": MAX_CHILDREN, "inputmode": "numeric"}),
    )
    age_group = forms.ChoiceField(
        label=_("Grupa wiekowa"),
        choices=[("", _("– wybierz –")), *Audience.choices],
        required=False,
    )
    classes = forms.CharField(label=_("Klasy (np. 2a, 2b)"), max_length=200, required=False)
    offer = forms.ChoiceField(label=_("Oferta artysty (opcjonalnie)"), required=False)
    budget_pln = forms.IntegerField(
        label=_("Budżet (zł, opcjonalnie)"),
        required=False,
        min_value=1,
        max_value=10_000_000,
        widget=forms.NumberInput(attrs={"inputmode": "numeric"}),
    )
    notes = forms.CharField(
        label=_("Uwagi o sali i warunkach"),
        max_length=2000,
        required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
    )

    def __init__(self, *args, artist, multiple=False, **kwargs):
        """`artist` is the first (or only) addressee. An offer is one artist's repertoire item, so
        with several addressees (`multiple`) the form has no offer field (D136)."""
        super().__init__(*args, **kwargs)
        self.artist = artist
        self.offers = [] if multiple else services.published_offers(artist)
        if multiple:
            del self.fields["offer"]
        else:
            self.fields["offer"].choices = [("", _("– bez wybranej oferty –"))] + [
                (str(o.pk), o.title) for o in self.offers
            ]
        self.error_messages_polish()
        self.fields["date_from"].widget.attrs["aria-describedby"] = "date-hint"

    def full_clean(self):
        """After validation, point each field with an error at its message for screen readers
        (the template renders it as `<name>-error`)."""
        super().full_clean()
        for name in self.errors:
            if name not in self.fields:
                continue
            attrs = self.fields[name].widget.attrs
            described = [attrs["aria-describedby"]] if "aria-describedby" in attrs else []
            attrs["aria-describedby"] = " ".join([*described, f"{name}-error"])
            attrs["aria-invalid"] = "true"

    def error_messages_polish(self):
        for field in self.fields.values():
            field.error_messages["required"] = _("To pole jest wymagane.")
            field.error_messages["invalid"] = _("Wpisz poprawną wartość.")
        self.fields["date_from"].error_messages["invalid"] = _("Wpisz datę w formacie RRRR-MM-DD.")
        self.fields["date_to"].error_messages["invalid"] = _("Wpisz datę w formacie RRRR-MM-DD.")
        self.fields["approx_hour"].error_messages["invalid"] = _("Wpisz godzinę, np. 10:30.")
        if "offer" in self.fields:
            self.fields["offer"].error_messages["invalid_choice"] = _(
                "Wybierz ofertę z repertuaru tego artysty."
            )
        self.fields["age_group"].error_messages["invalid_choice"] = _("Wybierz grupę z listy.")
        self.fields["date_kind"].error_messages["invalid_choice"] = _("Wybierz rodzaj terminu.")
        self.fields["children_count"].error_messages["invalid"] = _("Podaj liczbę całkowitą.")

    def clean_offer(self):
        value = self.cleaned_data.get("offer")
        return int(value) if value else None

    def clean(self):
        data = super().clean()
        if self.errors:
            # Still check the rules on what parsed, so all the problems show at once.
            data = {**{k: None for k in services.FIELDS}, **data}
        for field, message in services.rule_errors(data, self.artist).items():
            if field not in self.errors:
                self.add_error(field, message)
        return data

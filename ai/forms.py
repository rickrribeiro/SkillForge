from django import forms

from ai.models import AISettings


class AISettingsForm(forms.ModelForm):
    class Meta:
        model = AISettings
        fields = ["model", "simulate_outage"]

    def __init__(self, *args, models=(), **kwargs):
        super().__init__(*args, **kwargs)
        choices = [(m["slug"], m["display_name"]) for m in models]
        if self.instance.model and self.instance.model not in {c[0] for c in choices}:
            choices.insert(0, (self.instance.model, self.instance.model))
        self.fields["model"] = forms.ChoiceField(
            choices=[("", "— select a model —"), *choices], required=False
        )
        self.fields["model"].widget.attrs["class"] = "input"

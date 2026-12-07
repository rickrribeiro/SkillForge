from django import forms

from planning.models import RequiredSkill


class AddRequiredSkillForm(forms.Form):
    name = forms.CharField(max_length=120)
    status = forms.ChoiceField(choices=RequiredSkill.Status.choices, initial=RequiredSkill.Status.GAP)

    def clean_name(self):
        return " ".join(self.cleaned_data["name"].split())


class RequiredStatusForm(forms.ModelForm):
    class Meta:
        model = RequiredSkill
        fields = ["status"]

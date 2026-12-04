from django import forms
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from .models import Motion


class MotionRadioChoiceField(forms.ModelChoiceField):
    widget = forms.RadioSelect

    def label_from_instance(self, obj):
        return obj.text


class TeamMotionVetoForm(forms.Form):
    """A team's preferred motion and motion veto, from its private URL."""

    preferred_motion = MotionRadioChoiceField(queryset=Motion.objects.none(), empty_label=None,
        label=gettext_lazy("Preferred motion (your first choice)"))
    vetoed_motion = MotionRadioChoiceField(queryset=Motion.objects.none(), empty_label=None,
        label=gettext_lazy("Vetoed motion (your last choice)"))

    def __init__(self, motions, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['preferred_motion'].queryset = motions
        self.fields['vetoed_motion'].queryset = motions

    def clean(self):
        cleaned_data = super().clean()
        preferred = cleaned_data.get('preferred_motion')
        vetoed = cleaned_data.get('vetoed_motion')
        if preferred is not None and preferred == vetoed:
            raise forms.ValidationError(_("You can't prefer and veto the same motion."))
        return cleaned_data

from django import forms
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from results.forms import MotionModelChoiceField

from .models import RoundMotion


class TeamMotionRankingForm(forms.Form):

    preferred_motion = MotionModelChoiceField(queryset=RoundMotion.objects.none(),
        label=gettext_lazy("Preferred motion"))
    vetoed_motion = MotionModelChoiceField(queryset=RoundMotion.objects.none(),
        label=gettext_lazy("Vetoed motion"))

    def __init__(self, round_motions, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['preferred_motion'].queryset = round_motions
        self.fields['vetoed_motion'].queryset = round_motions

    def clean(self):
        cleaned_data = super().clean()
        preferred = cleaned_data.get('preferred_motion')
        vetoed = cleaned_data.get('vetoed_motion')
        if preferred is not None and preferred == vetoed:
            raise forms.ValidationError(_("You can't prefer and veto the same motion."))
        return cleaned_data

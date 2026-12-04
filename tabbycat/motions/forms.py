from django import forms
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from .models import Motion


class SingleMotionCheckboxField(forms.ModelMultipleChoiceField):
    widget = forms.CheckboxSelectMultiple(attrs={'class': 'form-control'})

    def clean(self, value):
        motions = super().clean(value)
        if len(motions) != 1:
            raise forms.ValidationError(self.error_messages['required'], code='required')
        return motions[0]


class TeamMotionVetoForm(forms.Form):

    vetoed_motion = SingleMotionCheckboxField(queryset=Motion.objects.none(),
        label=gettext_lazy("Veto"), help_text=gettext_lazy("your last choice"),
        error_messages={'required': gettext_lazy("Tick exactly one motion to veto.")})
    preferred_motion = SingleMotionCheckboxField(queryset=Motion.objects.none(),
        label=gettext_lazy("Prefer"), help_text=gettext_lazy("your first choice"),
        error_messages={'required': gettext_lazy("Tick exactly one motion to prefer.")})

    def __init__(self, motions, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['vetoed_motion'].queryset = motions
        self.fields['preferred_motion'].queryset = motions

    def clean(self):
        cleaned_data = super().clean()
        preferred = cleaned_data.get('preferred_motion')
        vetoed = cleaned_data.get('vetoed_motion')
        if preferred is not None and preferred == vetoed:
            raise forms.ValidationError(_("You can't prefer and veto the same motion."))
        return cleaned_data

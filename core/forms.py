from django import forms
from django.contrib.auth import get_user_model
from django.db import models

from .models import DemoRequest, Org, Tenant

User = get_user_model()


def widget(f, **kw):
    if isinstance(f, models.DateField) and not isinstance(f, models.DateTimeField):
        return f.formfield(widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}), **kw)
    if isinstance(f, models.TimeField):
        return f.formfield(widget=forms.TimeInput(format="%H:%M", attrs={"type": "time"}), **kw)
    if isinstance(f, models.TextField):
        return f.formfield(widget=forms.Textarea(attrs={"rows": 4}), **kw)
    return f.formfield(**kw)


class TenantForm(forms.ModelForm):
    def _get_validation_exclusions(self):
        # org isn't on the form, but unique-per-association rules need it checked.
        return super()._get_validation_exclusions() - {"org"}


def module_form(module, user, creating):
    """Form class whose dropdowns only ever offer rows this person may use."""
    cls = forms.modelform_factory(module.model, form=TenantForm, fields=module.form_fields(user, creating), formfield_callback=widget)
    for name, f in cls.base_fields.items():
        if isinstance(f, forms.ModelChoiceField):
            assert issubclass(f.queryset.model, Tenant)
            f.queryset = f.queryset.filter(org=user.org)
            if name == "unit" and user.role == "resident":
                f.queryset = user.units()
                f.empty_label = None
    if not user.org.sms_enabled:
        cls.base_fields.pop("send_sms", None)
    return cls


class NewOrgForm(forms.ModelForm):
    """Used by the platform owner. Associations can't register themselves."""

    admin_name = forms.CharField(label="First administrator's name", max_length=120)
    admin_email = forms.EmailField(label="First administrator's email", help_text="They get a link to set their password as soon as you save.")

    class Meta:
        model = Org
        fields = ["name", "slug", "admin_name", "admin_email", "status", "trial_ends", "sms_enabled"]


class DemoForm(forms.ModelForm):
    class Meta:
        model = DemoRequest
        fields = ["association", "name", "email", "phone", "units", "preferred_date", "message"]
        formfield_callback = widget


class SettingsForm(forms.ModelForm):
    class Meta:
        model = Org
        fields = ["name", "address", "contact_phone", "payment_instructions", "default_dues", "dues_per_sqm", "due_day", "grace_days",
                  "penalty_rate", "auto_billing", "share_finances"]
        widgets = {"payment_instructions": forms.Textarea(attrs={"rows": 4})}


class LoginForm(forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={"autocomplete": "username", "autofocus": True}))
    password = forms.CharField(strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))


class EmailForm(forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={"autocomplete": "email", "autofocus": True}))


class TeamForm(forms.Form):
    name = forms.CharField(max_length=120)
    email = forms.EmailField()
    role = forms.ChoiceField(choices=User.Role.choices, initial="officer",
                             help_text="Administrators can also change settings and manage this list. Guards only see the gate. Pick Homeowner to end someone's officer or guard role.")


class ImportForm(forms.Form):
    file = forms.FileField(label="CSV file", widget=forms.FileInput(attrs={"accept": ".csv,text/csv"}))

    def clean_file(self):
        f = self.cleaned_data["file"]
        if f.size > 5 * 1024 * 1024:
            raise forms.ValidationError("Files can be up to 5 MB.")
        try:
            return f.read().decode("utf-8-sig")
        except UnicodeDecodeError:
            raise forms.ValidationError("Save the spreadsheet as “CSV UTF-8” and upload it again.")



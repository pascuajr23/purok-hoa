from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.db import models

from .models import DemoRequest, Org, Payment, Tenant, Visit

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
            if name == "resident":
                f.queryset = f.queryset.filter(is_current=True, **({"unit__in": user.units()} if user.role == "resident" else {})).select_related("unit")
                f.label_from_instance = lambda r: f"{r.name}, {r.unit}"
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
        formfield_callback = widget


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


class PayForm(forms.ModelForm):
    """What a cashier or collector fills in. The date is always today."""

    class Meta:
        model = Payment
        fields = ["amount", "method", "reference", "or_number"]

    def clean(self):
        d = super().clean()
        if d.get("method") not in (None, "cash") and not d.get("reference"):
            self.add_error("reference", "Enter the reference number so the treasurer can check it.")
        return d


class VisitForm(forms.ModelForm):
    class Meta:
        model = Visit
        fields = ["outcome", "promised", "notes"]
        formfield_callback = widget


class PlatformOrgForm(forms.ModelForm):
    class Meta:
        model = Org
        fields = ["name", "slug", "status", "trial_ends", "sms_enabled"]
        formfield_callback = widget


class PlatformLoginForm(forms.Form):
    username = forms.CharField(widget=forms.TextInput(attrs={"autocomplete": "username", "autofocus": True}))
    password = forms.CharField(strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))


class LoginForm(forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={"autocomplete": "username", "autofocus": True}))
    password = forms.CharField(strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))


class EmailForm(forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={"autocomplete": "email", "autofocus": True}))


class TeamForm(forms.Form):
    name = forms.CharField(max_length=120)
    email = forms.EmailField(help_text="They sign in with this.")
    role = forms.ChoiceField(choices=[c for c in User.Role.choices if c[0] != "resident"], initial="cashier")
    password = forms.CharField(required=False, strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
                               help_text="Set one now and tell them in person. Leave blank to email them a link instead.")

    def clean_password(self):
        if self.cleaned_data["password"]:
            validate_password(self.cleaned_data["password"])
        return self.cleaned_data["password"]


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



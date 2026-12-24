from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import Group

from .accounts import invite, send_access_link
from .forms import NewOrgForm
from .models import DemoRequest, Org, User

admin.site.unregister(Group)


@admin.register(Org)
class OrgAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "status", "trial_ends", "sms_enabled", "created_at"]
    list_editable = ["status", "trial_ends", "sms_enabled"]
    list_filter = ["status"]
    search_fields = ["name", "slug"]
    prepopulated_fields = {"slug": ["name"]}
    actions = ["resend_links"]

    def get_form(self, request, obj=None, **kwargs):
        if obj is None:
            kwargs |= {"form": NewOrgForm, "fields": NewOrgForm.Meta.fields}
        return super().get_form(request, obj, **kwargs)

    def get_fieldsets(self, request, obj=None):
        return [(None, {"fields": NewOrgForm.Meta.fields})] if obj is None else super().get_fieldsets(request, obj)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if not change:
            email = form.cleaned_data["admin_email"]
            try:
                invite(obj, form.cleaned_data["admin_name"], email, "admin")
                messages.success(request, f"{obj.url} is ready. We emailed {email} a link to set their password.")
            except OSError:
                messages.error(request, f"{obj} was created, but the email to {email} failed. Select it in the list and choose “Email administrators a new sign-in link”.")

    @admin.action(description="Email administrators a new sign-in link")
    def resend_links(self, request, queryset):
        for user in User.objects.filter(org__in=queryset, role="admin", is_active=True).select_related("org"):
            try:
                send_access_link(user, "Here is a new link to your association's portal.")
                messages.success(request, f"Sent a link to {user.email} for {user.org}.")
            except OSError:
                messages.error(request, f"The email to {user.email} couldn't be sent. Check your email settings.")

    def has_delete_permission(self, request, obj=None):
        return False  # suspend instead; deleting would erase an association's books


@admin.register(DemoRequest)
class DemoRequestAdmin(admin.ModelAdmin):
    list_display = ["association", "name", "email", "phone", "units", "preferred_date", "created_at", "done"]
    list_editable = ["done"]
    list_filter = ["done"]
    search_fields = ["association", "name", "email"]


@admin.register(User)
class PlatformUserAdmin(UserAdmin):
    list_display = ["email", "first_name", "org", "role", "is_active", "last_login"]
    list_filter = ["role", "is_active"]
    fieldsets = [*UserAdmin.fieldsets, ("Association", {"fields": ["org", "role"]})]
    readonly_fields = ["org"]

"""The platform owner's own site: associations, demo requests and accounts."""

from datetime import timedelta
from functools import wraps
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.forms import SetPasswordForm
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .accounts import access_link, invite, send_access_link, throttled
from .forms import NewOrgForm, PlatformLoginForm, PlatformOrgForm
from .models import AuditLog, DemoRequest, Org, User, VisitorType
from .pages import act, badge, cell, day, form_json, form_page, moment, page, stale


def owner(view):
    @wraps(view)
    def inner(request, *args, **kwargs):
        if not (request.user.is_authenticated and request.user.is_superuser):
            return redirect(f"/platform/login/?{urlencode({'next': request.get_full_path()})}")
        return view(request, *args, **kwargs)
    return inner


def sign_in(request):
    form = PlatformLoginForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        if throttled("platform", request, 10, d["username"]):
            form.add_error(None, "Too many tries. Wait 15 minutes.")
        elif (user := authenticate(request, **d)) and user.is_superuser:
            login(request, user)
            url = request.POST.get("next", "")
            return redirect(url if url_has_allowed_host_and_scheme(url, {request.get_host()}, request.is_secure()) else "/platform/")
        else:
            form.add_error(None, "That username and password don't match.")
    return page(request, "Login", {"heading": "Platform owner", "text": "Sign in to manage associations.", "form": form_json(form),
                                   "next": request.POST.get("next") or request.GET.get("next", "")}, title="Sign in")


@require_POST
def sign_out(request):
    logout(request)
    return redirect("/platform/login/")


def log(request, org, action):
    """The association sees what the platform owner did to its accounts."""
    if org:
        AuditLog.objects.create(org=org, user=request.user, action=action[:300])


@owner
def orgs(request):
    q = request.GET.get("q", "").strip()
    rows = Org.objects.filter(Q(name__icontains=q) | Q(slug__icontains=q)).annotate(units=Count("unit", distinct=True), people=Count("users", distinct=True)).order_by("name")
    waiting, now = DemoRequest.objects.filter(done=False).count(), timezone.localdate()
    ending = Org.objects.filter(status="trial", trial_ends__range=(now, now + timedelta(days=7))).count()
    notes = [f"{waiting} demo request{'s' if waiting != 1 else ''} waiting for a reply"] if waiting else []
    notes += [f"{ending} free trial{'s' if ending != 1 else ''} ending within 7 days"] if ending else []
    return page(request, "List", {
        "title": "Associations", "path": "/platform/", "q": q, "search": True, "sub": ", ".join(notes),
        "columns": [{"label": x, "num": n} for x, n in (("Association", False), ("Address", False), ("Status", False), ("Trial ends", False), ("Units", True), ("Accounts", True))],
        "rows": [[f"/platform/orgs/{o.pk}/", [o.name, o.host, badge(o.get_status_display(), o.status), day(o.trial_ends) if o.status == "trial" else "", str(o.units), str(o.people)]] for o in rows],
        "actions": [act("Add association", "/platform/orgs/new/", "primary", panel=True)], "empty": "Nothing matches." if q else "Add your first association.",
    }, title="Associations")


@owner
def org_new(request):
    form = NewOrgForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        with transaction.atomic():
            org = form.save()
            VisitorType.seed(org)
        try:
            invite(org, d["admin_name"], d["admin_email"], "admin")
            messages.success(request, f"{org.url} is ready. " + (f"We emailed {d['admin_email']} a link to set their password." if settings.EMAIL_ON else "Email isn't set up, so create a sign-in link below and send it yourself."))
        except OSError:
            messages.error(request, f"{org} was created, but the email to {d['admin_email']} failed. Create a sign-in link below instead.")
        return redirect("platform_org", org.pk)
    return form_page(request, form, "Add association", submit="Create association", back="/platform/")


@owner
def org_detail(request, pk):
    org = get_object_or_404(Org, pk=pk)
    with transaction.atomic():
        if request.method == "POST":
            org = Org.objects.select_for_update(no_key=True).get(pk=pk)
        form = PlatformOrgForm(request.POST or None, instance=org)
        if request.method == "POST" and not stale(request, form) and form.is_valid():
            form.save()
            log(request, org, f"Platform owner changed: {', '.join(form.changed_data)}")
            messages.success(request, "Association saved.")
            return redirect("platform_org", pk)
    if form.errors:
        return form_page(request, form, f"Edit {Org.objects.get(pk=pk)}", submit="Save changes", back=f"/platform/orgs/{pk}/")
    facts = [{"label": "Address", "value": org.host, "href": org.url, "file": True}, {"label": "Status", "value": badge(org.get_status_display(), org.status)},
             {"label": "Trial ends", "value": day(org.trial_ends)}, {"label": "SMS", "value": "On" if org.sms_enabled else "Off"},
             {"label": "Units", "value": str(org.unit_set.count())}, {"label": "Added", "value": day(timezone.localtime(org.created_at))}]
    admins = org.users.filter(role="admin")
    return page(request, "Detail", {
        "title": org.name, "back": ["/platform/", "Associations"], "facts": facts, "actions": [act("Open portal", org.url, download=True)],
        "sections": [{"title": "Administrators", "rows": [{"href": f"/platform/accounts/{u.pk}/", "label": str(u), "note": u.email,
                                                           "badge": badge("Has signed in", "active") if u.last_login else badge("Never signed in", "pending")} for u in admins]}],
        "edit": {"action": f"/platform/orgs/{pk}/", "form": form_json(form), "submit": "Save changes"},
    }, title=org.name)


@owner
def requests(request):
    rows = Paginator(DemoRequest.objects.all(), 50).get_page(request.GET.get("page"))
    return page(request, "List", {
        "title": "Demo requests", "path": "/platform/requests/", "columns": [{"label": x} for x in ("Association", "Name", "Email", "Preferred date", "Received", "Status")],
        "rows": [[f"/platform/requests/{r.pk}/", [r.association, r.name, r.email, day(r.preferred_date), moment(r.created_at), badge("Answered", "done") if r.done else badge("Waiting", "pending")]] for r in rows],
        "page": rows.number, "pages": rows.paginator.num_pages, "actions": [], "empty": "Requests from the main page appear here.",
    }, title="Demo requests")


@owner
def request_detail(request, pk):
    r = get_object_or_404(DemoRequest, pk=pk)
    if request.method == "POST":
        r.done = not r.done
        r.save(update_fields=["done"])
        return redirect("platform_request", pk)
    facts = [{"label": c["label"], "value": c["value"]} for c in (cell(r, n) for n in ("name", "email", "phone", "units", "preferred_date", "message", "created_at")) if c["value"]]
    return page(request, "Detail", {
        "title": r.association, "back": ["/platform/requests/", "Demo requests"], "facts": facts, "sections": [],
        "actions": [act("Write an email", f"mailto:{r.email}", download=True), act("Mark as waiting" if r.done else "Mark as answered", "", "primary", post={})],
    }, title=r.association)


@owner
def accounts(request):
    q = request.GET.get("q", "").strip()
    rows = User.objects.filter(Q(email__icontains=q) | Q(first_name__icontains=q) | Q(username__iexact=q) | Q(org__name__icontains=q)).select_related("org").order_by("org__name", "first_name", "pk")
    rows = Paginator(rows, 50).get_page(request.GET.get("page"))
    return page(request, "List", {
        "title": "Accounts", "path": "/platform/accounts/", "q": q, "search": True, "columns": [{"label": x} for x in ("Name", "Email", "Association", "Role", "Last sign-in", "Access")],
        "rows": [[f"/platform/accounts/{u.pk}/", [str(u), u.email, str(u.org or ""), u.get_role_display() if u.org else "Platform owner", moment(u.last_login),
                                                  badge("Can sign in", "active") if u.is_active else badge("Removed", "gone")]] for u in rows],
        "page": rows.number, "pages": rows.paginator.num_pages, "actions": [], "empty": "Nothing matches.",
    }, title="Accounts")


@owner
def account(request, pk):
    u = get_object_or_404(User.objects.select_related("org"), pk=pk)
    form = SetPasswordForm(u, request.POST if request.POST.get("what") == "password" else None)
    link = ""
    if request.method == "POST":
        what = request.POST.get("what")
        if what == "password" and form.is_valid():
            form.save()
            if u == request.user:
                login(request, u, backend="django.contrib.auth.backends.ModelBackend")  # changing it signs out every session
            log(request, u.org, f"Platform owner set a new password for {u}")
            messages.success(request, f"New password set for {u}.")
            return redirect("platform_account", pk)
        if what == "active" and u != request.user:
            u.is_active = not u.is_active
            u.save(update_fields=["is_active"])
            log(request, u.org, f"Platform owner {'restored' if u.is_active else 'removed'} access for {u}")
            return redirect("platform_account", pk)
        if what == "link" and u.org and u.is_active:
            link = access_link(u)
            log(request, u.org, f"Platform owner created a sign-in link for {u}")
        if what == "email" and u.org and u.is_active:
            try:
                send_access_link(u, "Here is a new link to your association's portal.")
                messages.success(request, f"Sent a link to {u.email}.")
            except OSError:
                messages.error(request, f"The email to {u.email} couldn't be sent. Check your email settings.")
            return redirect("platform_account", pk)
    actions = []
    if u.org and u.is_active:
        actions.append(act("Create sign-in link", "", post={"what": "link"}))
        if settings.EMAIL_ON:
            actions.append(act("Email a sign-in link", "", post={"what": "email"}))
    if u != request.user:
        actions.append(act("Remove access" if u.is_active else "Restore access", "", "danger" if u.is_active else "quiet", post={"what": "active"},
                           confirm=f"{u} won't be able to sign in. Continue?" if u.is_active else None))
    facts = [{"label": a, "value": b} for a, b in (("Email", u.email), ("Association", str(u.org or "")), ("Role", u.get_role_display() if u.org else "Platform owner"),
                                                   ("Last sign-in", moment(u.last_login) or "Never"), ("Access", badge("Can sign in", "active") if u.is_active else badge("Removed", "gone"))) if b]
    return page(request, "Detail", {
        "title": str(u), "back": ["/platform/accounts/", "Accounts"], "facts": facts, "actions": actions, "sections": [], "secret": link,
        "edit": {"action": f"/platform/accounts/{pk}/", "form": form_json(form), "submit": "Set password", "label": "Set password", "extra": {"what": "password"}, "open": bool(form.errors)},
    }, title=str(u))

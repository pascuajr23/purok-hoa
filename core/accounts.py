"""Sign-in and access links."""

import logging
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, get_user_model, login
from django.contrib.auth.tokens import default_token_generator
from django.contrib.auth.views import PasswordResetConfirmView
from django.core.mail import send_mail
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import url_has_allowed_host_and_scheme, urlsafe_base64_encode

from .forms import DemoForm, EmailForm, LoginForm
from .models import JobStatus, Org, Throttle
from .pages import form_json, message_page, page

User = get_user_model()
log = logging.getLogger(__name__)


def throttled(name, request, limit, who=""):
    """Counts attempts per IP (and per account) for 15 minutes. Caddy appends the real address last."""
    ip = request.META.get("HTTP_X_FORWARDED_FOR", request.META["REMOTE_ADDR"]).split(",")[-1].strip()
    key = f"{name}:{ip}:{User.normalize_username(who)}".replace(" ", "")[:240]
    now = timezone.now()
    with transaction.atomic():
        row, created = Throttle.objects.select_for_update().get_or_create(key=key, defaults={"count": 1, "reset_at": now + timedelta(seconds=900)})
        if not created:
            if row.reset_at <= now:
                row.count, row.reset_at = 1, now + timedelta(seconds=900)
            else:
                row.count += 1
            row.save(update_fields=["count", "reset_at"])
        return row.count > limit


def access_link(user):
    """A one-time link to set a password and sign in. Whoever has it can use it, so show it only to people who may."""
    path = reverse("set_password", urlconf="config.urls_tenant",
                   kwargs={"uidb64": urlsafe_base64_encode(force_bytes(user.pk)), "token": default_token_generator.make_token(user)})
    return f"{user.org.url}{path}"


def send_access_link(user, intro):
    """Emails the link. Opening it also proves the address is theirs."""
    send_mail(f"Set your password for {user.org}".replace("\n", " ").replace("\r", " "),
              f"Hi {user},\n\n{intro}\n\nSet your password here. The link works for 3 days:\n{access_link(user)}\n\nAfter that, sign in any time at {user.org.url}\n",
              None, [user.email])


def invite(org, name, email, role, password=""):
    """Returns the member account for this email, creating it if needed. Emails a link unless a password was given."""
    user = User.objects.filter(username=User.username_for(org, email)).first()
    if user:
        return user, False
    user = User(org=org, email=email, first_name=name[:150], role=role)
    user.set_password(password or None)
    user.save()
    if not password and settings.EMAIL_ON:
        send_access_link(user, f"You now have an account on the {org} portal.")
    return user, True


# --- main site ---

def landing(request):
    return page(request, "Landing", {"trial": settings.TRIAL_DAYS}, entry="site")


def book_demo(request):
    form = DemoForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if throttled("demo", request, 5):
            form.add_error(None, "Too many requests from this connection. Try again in 15 minutes.")
        else:
            d = form.save()
            try:
                send_mail("New demo request", f"{d.association}\n{d.name}, {d.email} {d.phone}\nUnits: {d.units or 'not given'}\n"
                          f"Preferred date: {d.preferred_date or 'any'}\n\n{d.message}\n\nSee all requests at /platform/ under Demo requests.",
                          None, [settings.CONTACT_EMAIL])
            except OSError:
                log.exception("Demo request %s is saved, but the email about it failed", d.pk)
            return redirect("demo_done")
    return page(request, "Plain", {"heading": "Book a demo", "text": "Tell us about your association and we'll write back to set a time.", "form": form_json(form), "submit": "Book a demo"}, title="Book a demo", entry="site")


def demo_done(request):
    return message_page(request, "We got your request", "We'll email you to confirm a time for your demo.", link=["/", "Back to the main page"])


def find_org(request):
    error = ""
    if request.method == "POST":
        slug = request.POST.get("slug", "").strip().lower().split(".")[0]
        org = Org.objects.filter(slug=slug).first()
        if org:
            return redirect(f"{org.url}/login/")
        error = "No association uses that address. Check the spelling, or ask your HOA office."
    return page(request, "Find", {"error": error}, title="Find your association", entry="site")


def tls_check(request):
    """Caddy asks this before getting a certificate, so strangers can't make us request random ones."""
    host = request.GET.get("domain", "").lower()
    ok = host in (settings.ROOT_DOMAIN, f"www.{settings.ROOT_DOMAIN}") or (
        host.endswith(f".{settings.ROOT_DOMAIN}") and Org.objects.filter(slug=host.removesuffix(f".{settings.ROOT_DOMAIN}")).exists())
    return HttpResponse(status=200 if ok else 404)


def health(request):
    """For a monitor. Answers 503 and names the job that stopped. The worker runs every minute and billing every hour."""
    now = timezone.now()
    limits = (("worker", timedelta(minutes=10)), ("billing", timedelta(hours=3)), ("messages", timedelta(minutes=30)))
    seen = dict(JobStatus.objects.filter(name__in=[name for name, _ in limits]).values_list("name", "at"))
    stopped = [name for name, limit in limits if name not in seen or now - seen[name] > limit]
    return HttpResponse(f"Not working: {', '.join(stopped)}" if stopped else "OK", status=503 if stopped else 200, content_type="text/plain")


# --- association site ---

def login_view(request):
    form = LoginForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        username = User.username_for(request.org, form.cleaned_data["email"])
        if throttled("login", request, 10, username):
            form.add_error(None, "Too many tries. Wait 15 minutes or reset your password.")
        elif user := authenticate(request, username=username, password=form.cleaned_data["password"]):
            login(request, user)
            next_url = request.POST.get("next", "")
            safe = url_has_allowed_host_and_scheme(next_url, {request.get_host()}, request.is_secure())
            return redirect(next_url if safe else "/")
        else:
            form.add_error(None, "That email and password don't match. Try again or reset your password.")
    return page(request, "Login", {"heading": "Sign in", "text": "For homeowners, officers, cashiers and guards.", "form": form_json(form), "forgot": True,
                                   "next": request.POST.get("next") or request.GET.get("next", "")}, title="Sign in")


def forgot(request):
    form = EmailForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        username = User.username_for(request.org, form.cleaned_data["email"])
        if not settings.EMAIL_ON:
            form.add_error(None, "This site can't send email yet. Ask your HOA office to help you sign in.")
        # Neighbours often share one connection, so the tight limit is per account.
        elif throttled("forgot", request, 5, username) or throttled("forgot", request, 50):
            form.add_error(None, "Too many tries. Wait 15 minutes, then try again.")
        else:
            user = User.objects.filter(username=username, is_active=True).first()
            try:
                if user:
                    send_access_link(user, "Someone asked to reset your password. If it wasn't you, ignore this email.")
                messages.success(request, "If that email has an account, a link is on its way.")
                return redirect("login")
            except OSError:
                log.exception("Password email failed")
                form.add_error(None, "The email couldn't be sent. Try again later.")
    return page(request, "Plain", {"heading": "Reset your password", "text": "We'll email you a link to set a new one.", "form": form_json(form), "submit": "Send link"}, title="Reset password")


class SetPassword(PasswordResetConfirmView):
    success_url = "/"
    post_reset_login = True

    def get_user(self, uidb64):
        user = super().get_user(uidb64)
        if user and user.org_id != self.request.org.pk:
            raise Http404
        return user if user and user.is_active else None

    def render_to_response(self, context, **kwargs):
        if not context["validlink"]:
            return page(self.request, "Message", {"heading": "This link has expired", "text": "Links work once, for 3 days.", "link": ["/forgot/", "Get a new link"]}, title="Link expired")
        return page(self.request, "Plain", {"heading": "Set your password", "text": "You'll be signed in right after.", "form": form_json(context["form"]),
                                            "submit": "Save password and sign in"}, title="Set password")

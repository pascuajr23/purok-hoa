"""Sign-in and access links."""

import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, get_user_model, login
from django.contrib.auth.tokens import default_token_generator
from django.contrib.auth.views import PasswordResetConfirmView
from django.core.cache import cache
from django.core.mail import send_mail
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import url_has_allowed_host_and_scheme, urlsafe_base64_encode

from .forms import DemoForm, EmailForm, LoginForm
from .models import Org

User = get_user_model()
log = logging.getLogger(__name__)


def throttled(name, request, limit, who=""):
    """Counts attempts per IP (and per account) for 15 minutes. Caddy appends the real address last."""
    ip = request.META.get("HTTP_X_FORWARDED_FOR", request.META["REMOTE_ADDR"]).split(",")[-1].strip()
    key = f"throttle:{name}:{ip}:{User.normalize_username(who)}".replace(" ", "")[:240]
    count = cache.get(key, 0) + 1
    cache.set(key, count, 900)
    return count > limit


def send_access_link(user, intro):
    """Emails a one-time link to set a password. It also proves the address is theirs."""
    path = reverse("set_password", urlconf="config.urls_tenant",
                   kwargs={"uidb64": urlsafe_base64_encode(force_bytes(user.pk)), "token": default_token_generator.make_token(user)})
    send_mail(f"Set your password for {user.org}".replace("\n", " ").replace("\r", " "),
              f"Hi {user},\n\n{intro}\n\nSet your password here. The link works for 3 days:\n{user.org.url}{path}\n\nAfter that, sign in any time at {user.org.url}\n",
              None, [user.email])


def invite(org, name, email, role):
    """Returns the member account for this email, creating and emailing it if needed."""
    user = User.objects.filter(username=User.username_for(org, email)).first()
    if user:
        return user, False
    user = User(org=org, email=email, first_name=name[:150], role=role)
    user.set_unusable_password()
    user.save()
    send_access_link(user, f"You now have an account on the {org} portal.")
    return user, True


# --- main site ---

def landing(request):
    return render(request, "root/landing.html")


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
    return render(request, "root/demo.html", {"form": form})


def demo_done(request):
    return render(request, "root/demo_done.html")


def find_org(request):
    error = ""
    if request.method == "POST":
        slug = request.POST.get("slug", "").strip().lower().split(".")[0]
        org = Org.objects.filter(slug=slug).first()
        if org:
            return redirect(f"{org.url}/login/")
        error = "No association uses that address. Check the spelling, or ask your HOA office."
    return render(request, "root/find.html", {"error": error})


def tls_check(request):
    """Caddy asks this before getting a certificate, so strangers can't make us request random ones."""
    host = request.GET.get("domain", "").lower()
    ok = host in (settings.ROOT_DOMAIN, f"www.{settings.ROOT_DOMAIN}") or (
        host.endswith(f".{settings.ROOT_DOMAIN}") and Org.objects.filter(slug=host.removesuffix(f".{settings.ROOT_DOMAIN}")).exists())
    return HttpResponse(status=200 if ok else 404)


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
    return render(request, "app/login.html", {"form": form, "next": request.POST.get("next") or request.GET.get("next", "")})


def forgot(request):
    form = EmailForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = User.objects.filter(username=User.username_for(request.org, form.cleaned_data["email"]), is_active=True).first()
        if user and not throttled("forgot", request, 5):
            send_access_link(user, "Someone asked to reset your password. If it wasn't you, ignore this email.")
        messages.success(request, "If that email has an account, a link is on its way.")
        return redirect("login")
    return render(request, "app/forgot.html", {"form": form})


class SetPassword(PasswordResetConfirmView):
    template_name = "app/set_password.html"
    success_url = "/"
    post_reset_login = True

    def get_user(self, uidb64):
        user = super().get_user(uidb64)
        if user and user.org_id != self.request.org.pk:
            raise Http404
        return user if user and user.is_active else None

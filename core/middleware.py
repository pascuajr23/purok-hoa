from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.shortcuts import render

from .models import Org


class TenantMiddleware:
    """Turns the subdomain into request.org and picks the matching URLs."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        host = request.get_host().split(":")[0].lower()
        request.org = None
        if host in (settings.ROOT_DOMAIN, f"www.{settings.ROOT_DOMAIN}", settings.INTERNAL_HOST):
            return self.get_response(request)
        request.org = Org.objects.filter(slug=host.removesuffix(f".{settings.ROOT_DOMAIN}")).first()
        if not request.org:
            return render(request, "root/no_org.html", {"host": host}, status=404)
        if not request.org.is_open:
            return render(request, "root/paused.html", status=403)
        request.urlconf = "config.urls_tenant"
        # A session from one association must never count as signed in on another.
        if request.user.is_authenticated and request.user.org_id != request.org.pk:
            request.user = AnonymousUser()
        return self.get_response(request)


def site_context(request):
    ctx = {
        "SITE_NAME": settings.SITE_NAME,
        "ROOT_DOMAIN": settings.ROOT_DOMAIN,
        "ROOT_URL": f"{settings.SITE_SCHEME}://{settings.ROOT_DOMAIN}{settings.SITE_PORT}",
        "CONTACT_EMAIL": settings.CONTACT_EMAIL,
        "TRIAL_DAYS": settings.TRIAL_DAYS,
        "org": getattr(request, "org", None),
    }
    user = getattr(request, "user", None)
    if ctx["org"] and user and user.is_authenticated:
        from .modules import nav

        ctx["nav"] = nav(user)
        ctx["unread"] = user.notifications.filter(read_at=None).count()
    return ctx

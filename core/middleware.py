from django.conf import settings
from django.contrib.auth.models import AnonymousUser

from .models import Org
from .pages import message_page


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
            return message_page(request, "No association here yet", f"There is no portal at {host}. Check the spelling, or ask your HOA office for the right address.", status=404,
                                link=[f"{settings.SITE_SCHEME}://{settings.ROOT_DOMAIN}{settings.SITE_PORT}/find/", "Find your association"])
        if not request.org.is_open:
            return message_page(request, "This portal is paused", "The association's subscription needs renewing. All records are safe. Officers can write to "
                                f"{settings.CONTACT_EMAIL} to turn it back on.", status=403)
        request.urlconf = "config.urls_tenant"
        # A session from one association must never count as signed in on another.
        if request.user.is_authenticated and request.user.org_id != request.org.pk:
            request.user = AnonymousUser()
        return self.get_response(request)

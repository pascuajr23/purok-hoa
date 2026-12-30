import logging
import time
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

from core.billing import apply_penalties, generate_dues
from core.models import Notification, Org, Throttle, User
from core.notify import deliver, working

log = logging.getLogger(__name__)


def bill_all():
    failed = False
    for org in Org.objects.filter(auto_billing=True):
        if org.is_open:
            try:
                generate_dues(org, timezone.localdate())
                apply_penalties(org)
            except Exception:  # one association's bad data must not stop the others
                log.exception("Billing failed for %s", org.slug)
                failed = True
    if not failed:
        working("billing")


def warn_trials():
    """Tells administrators once, a week ahead, because the whole portal closes when a trial ends."""
    now = timezone.localdate()
    for org in Org.objects.filter(status="trial", trial_ends__range=(now, now + timedelta(days=7))):
        title = f"Your free trial ends on {org.trial_ends:%B %-d, %Y}"
        for u in User.objects.filter(org=org, role="admin", is_active=True).exclude(notifications__title=title):
            Notification.objects.create(
                org=org, user=u, title=title, email=u.email, email_state="queued" if settings.EMAIL_ON else "",
                body=f"After that day nobody can open the portal, including the guard at the gate. Your records stay safe. To keep it on, write to {settings.CONTACT_EMAIL}.")


class Command(BaseCommand):
    help = "Sends queued email and SMS every minute, and runs automatic billing every hour."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, once, **kw):
        tick = 0
        while True:
            close_old_connections()
            try:
                if tick % 60 == 0:
                    Throttle.objects.filter(reset_at__lte=timezone.now()).delete()
                    warn_trials()
                    bill_all()  # safe to repeat: a month can only be billed once
                deliver()
                working("worker")
            except Exception:
                log.exception("Worker pass failed")
            if once:
                return
            tick += 1
            time.sleep(60)

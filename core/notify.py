import json
import logging
from datetime import timedelta
from urllib.parse import urlencode
from urllib.request import urlopen

from django.conf import settings
from django.core.mail import send_mail
from django.db.models import F, Q, Window
from django.db.models.functions import RowNumber
from django.utils import timezone

from .models import AuditLog, JobStatus, Notification

RETRY_MINUTES = [5, 30, 120, 480, 1440]  # then give up, after about a day and a half
log_ = logging.getLogger(__name__)


def notify(org, residents, title, body="", path="/", sms=False):
    """Queue one message per person for in-app, email and (if the association has it) SMS."""
    seen, rows = set(), []
    for r in residents.filter(is_current=True).select_related("user"):
        email = r.email.lower() or (r.user.email if r.user else "")
        key = email or r.phone or r.user_id
        if not key or key in seen:
            continue
        seen.add(key)
        rows.append(Notification(
            org=org, user=r.user, title=title[:200], body=body, path=path, email=email, phone=r.phone,
            email_state="queued" if email and settings.EMAIL_ON else "", sms_state="queued" if sms and org.sms_enabled and r.phone else "",
        ))
    Notification.objects.bulk_create(rows)


def audit(request, action):
    AuditLog.objects.create(org=request.org, user=request.user, action=action[:300])


def send_sms(phone, text):
    data = urlencode({"apikey": settings.SEMAPHORE_API_KEY, "number": phone, "message": text}).encode()
    with urlopen("https://api.semaphore.co/api/v4/messages", data, timeout=15) as res:
        reply = json.load(res)
    # Semaphore answers 200 with an error object when it refuses a message.
    if not (isinstance(reply, list) and reply and "message_id" in reply[0]):
        raise RuntimeError("SMS gateway refused the message")


def working(name):
    """Notes that a background job is doing fine. accounts.health reports it when these stop."""
    JobStatus.objects.update_or_create(name=name, defaults={"at": timezone.now()})


def deliver():
    """Send queued email and SMS. shortcut: one worker only, add row locking before running two."""
    waiting = Notification.objects.filter(Q(email_state="queued") | Q(sms_state="queued"), retry_at__lte=timezone.now()).select_related("org")
    # Associations take turns, so one that writes to a thousand people doesn't hold up the rest.
    succeeded = 0
    for n in waiting.annotate(turn=Window(RowNumber(), partition_by="org", order_by=F("id").asc())).order_by("turn", "id")[:200]:
        n.attempts += 1
        failed = "failed" if n.attempts > len(RETRY_MINUTES) else "queued"
        if failed == "queued":
            n.retry_at = timezone.now() + timedelta(minutes=RETRY_MINUTES[n.attempts - 1])
        if n.email_state == "queued":
            try:
                send_mail(f"{n.org}: {n.title}".replace("\n", " "), f"{n.title}\n\n{n.body}\n\n{n.org.url}{n.path}", None, [n.email])
                n.email_state = "sent"
                succeeded += 1
            except Exception:
                log_.exception("Email for notification %s failed", n.pk)
                n.email_state = failed
        if n.sms_state == "queued":
            try:
                send_sms(n.phone, f"{n.org}: {n.title}. {n.body}"[:320])
                n.sms_state = "sent"
                succeeded += 1
            except Exception:
                log_.exception("SMS for notification %s failed", n.pk)
                n.sms_state = failed
        n.save(update_fields=["attempts", "retry_at", "email_state", "sms_state"])
        working("worker")  # a long mailing isn't a stopped worker
    retrying = Notification.objects.filter(Q(email_state="queued") | Q(sms_state="queued"), attempts__gt=0)[:2].count()
    if succeeded > 0 or retrying < 2:
        working("messages")

import datetime
from decimal import Decimal

from django import template
from django.db import models
from django.utils import timezone

register = template.Library()

GOOD = {"verified", "approved", "resolved", "inside", "done", "refunded", "active"}
BAD = {"rejected", "declined", "forfeited", "cancelled", "failed"}
WAIT = {"pending", "open", "notice", "second", "inspection", "expected", "todo", "working", "ongoing"}


@register.filter
def peso(v):
    v = v or Decimal(0)
    return f"−₱{-v:,.2f}" if v < 0 else f"₱{v:,.2f}"


@register.filter
def tone(status):
    return "good" if status in GOOD else "bad" if status in BAD else "wait" if status in WAIT else ""


@register.filter
def cell(obj, name):
    """{label, value, kind, raw} for showing any field in a table, detail page or export."""
    if name == "__str__":
        return {"value": str(obj), "kind": "", "label": ""}
    f, v = obj._meta.get_field(name), getattr(obj, name)
    kind = ""
    if isinstance(f, models.FileField):
        kind, value = "file", v.name if v else ""
    elif f.choices:
        kind, value = "status" if name == "status" else "", getattr(obj, f"get_{name}_display")()
    elif isinstance(f, models.BooleanField):
        value = "Yes" if v else "No"
    elif isinstance(v, datetime.datetime):
        value = timezone.localtime(v).strftime("%b %-d, %Y, %-I:%M %p")
    elif isinstance(v, datetime.date):
        value = v.strftime("%b %-d, %Y")
    elif isinstance(v, datetime.time):
        value = v.strftime("%-I:%M %p")
    elif isinstance(f, models.DecimalField) and name != "lot_area":
        kind, value = "money", peso(v) if v is not None else ""
    else:
        value = v if v is not None else ""
    return {"label": f.verbose_name, "value": value, "kind": kind, "raw": v}

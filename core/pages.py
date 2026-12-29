"""Pages are drawn by React (frontend/). A view returns page(request, "Component", props).

A normal visit gets a small HTML shell with the props inside it, so nothing else has to load before the page can draw.
Later clicks send the X-Purok header and get only the props, as JSON. Permissions, URLs and redirects stay in Django.
"""

import datetime
import hashlib
import json
import re
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.db import models, transaction
from django.http import HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import render
from django.utils import timezone
from django.utils.cache import patch_vary_headers
from django.utils.html import escape

GOOD = {"verified", "approved", "resolved", "inside", "done", "refunded", "active"}
BAD = {"rejected", "declined", "forfeited", "cancelled", "failed", "suspended", "gone", "refused"}
WAIT = {"pending", "open", "notice", "second", "inspection", "expected", "todo", "working", "ongoing", "repair", "trial", "promised"}
DIST = Path(__file__).parent / "static/dist"


def peso(v):
    v = v or Decimal(0)
    return f"−₱{-v:,.2f}" if v < 0 else f"₱{v:,.2f}"


def tone(status):
    return "good" if status in GOOD else "bad" if status in BAD else "wait" if status in WAIT else ""


def day(d):
    return f"{d:%b %-d, %Y}" if d else ""


def moment(t):
    return f"{timezone.localtime(t):%b %-d, %-I:%M %p}" if t else ""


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
        value = day(v)
    elif isinstance(v, datetime.time):
        value = v.strftime("%-I:%M %p")
    elif isinstance(f, models.DecimalField) and name not in ("lot_area", "penalty_rate"):
        kind, value = "money", peso(v) if v is not None else ""
    else:
        value = str(v) if v is not None else ""
    return {"label": f.verbose_name, "value": value, "kind": kind, "raw": v}


def badge(text, status):
    return [text, tone(status)]


def table_cell(obj, name):
    c = cell(obj, name)
    return badge(c["value"], c["raw"]) if c["kind"] == "status" else c["value"]


def act(label, href, kind="quiet", **kw):
    """A button. post={...} sends a form, confirm="..." asks first, panel=True opens beside the page, download=True leaves React."""
    return {"label": label, "href": href, "kind": kind, **kw}


def form_json(form):
    """Everything React needs to draw a Django form, including what the person typed and what was wrong with it."""
    out = []
    for bf in form:
        w, value = bf.field.widget, bf.value()
        kind = "textarea" if isinstance(w, forms.Textarea) else "select" if isinstance(w, forms.Select) else "checkbox" if isinstance(w, forms.CheckboxInput) \
            else "file" if isinstance(w, forms.FileInput) else w.input_type
        if isinstance(value, datetime.datetime):
            value = timezone.localtime(value).isoformat()
        elif isinstance(value, datetime.date):
            value = value.isoformat()
        elif isinstance(value, datetime.time):
            value = value.strftime("%H:%M")
        elif kind == "file":
            value = bool(bf.initial)
        elif kind != "checkbox":
            value = "" if value is None or kind == "password" else str(getattr(value, "pk", value))
        item = {"name": bf.html_name, "label": bf.label, "type": kind, "required": bf.field.required, "help": str(bf.help_text or ""),
                "value": value, "errors": list(bf.errors)}
        item |= {k: str(w.attrs[k]) for k in ("min", "max", "step", "maxlength", "autocomplete", "accept") if k in w.attrs}
        if kind == "select":
            item["choices"] = [[str(v), str(label)] for v, label in bf.field.choices]
        out.append(item)
    saved = getattr(getattr(form, "instance", None), "pk", None)
    return {"fields": out, "errors": list(form.non_field_errors()), **({"version": version(form)} if saved else {})}


def fingerprint(value):
    return hashlib.sha256(repr(value).encode()).hexdigest()[:16]


def version(form):
    """Fingerprint of the saved values behind an edit form. Django reads `initial` before applying what was typed."""
    return fingerprint([(n, str(form.initial.get(n))) for n in form.fields])


def stale(request, form):
    """True, with an error on the form, if someone else saved this record after the person opened it. Call before is_valid()."""
    sent = request.POST.get("version")
    if not sent or sent == version(form) or not form.changed_data:
        return False
    now = "; ".join(f"{form[n].label}: {cell(form.instance, n)['value'] or 'blank'}" for n in form.changed_data)
    form.full_clean()
    form.add_error(None, f"Someone else changed this while you had it open. Saved now: {now}. Save again to replace that with yours, or reload the page to keep it.")
    return True


def once(request, save, done=""):
    """Runs save() and returns its result (a URL). A form sent twice, as weak signal makes people do, is saved once."""
    key = request.headers.get("X-Once", "")
    key = f"once:{request.user.pk}:{key}" if re.fullmatch(r"[\w-]{8,64}", key) else ""
    sent = [request.get_full_path(), sorted((k, v) for k, v in request.POST.lists() if k != "csrfmiddlewaretoken"), sorted((k, f.name, f.size) for k, f in request.FILES.items())]
    digest = hashlib.sha256(repr(sent).encode()).hexdigest()
    with transaction.atomic():
        # The cache lives in the database, so this row is undone too if saving fails.
        if key and not cache.add(key, [digest, "/"], 86400):
            before, url = cache.get(key) or [digest, "/"]
            if before != digest:
                # The first reply got lost and the form was changed. Saving both could take a payment twice.
                messages.error(request, "Your earlier entry was already saved, so this changed one was not. Check the earlier entry, then enter this one again if it's still needed.")
                return url
        else:
            url = save()
            if key:
                cache.set(key, [digest, url], 86400)
    if done:
        messages.success(request, done)
    return url


@lru_cache(maxsize=None if not settings.DEBUG else 0)
def assets(entry):
    """Script, stylesheets and early-loaded files for a Vite entry. Empty if the front end hasn't been built, as in tests."""
    try:
        manifest = json.loads((DIST / "manifest.json").read_text())
    except FileNotFoundError:
        return {}
    todo, seen, css, js = [entry], set(), [], []
    while todo:
        key = todo.pop(0)
        if key in seen:
            continue
        seen.add(key)
        item = manifest[key]
        css += item.get("css", [])
        todo += item.get("imports", [])
        if key != entry:
            js.append(item["file"])
    fonts = [v["file"] for v in manifest.values() if v["file"].endswith(".woff2")]
    return {"js": manifest[entry]["file"], "preload": js, "css": css, "fonts": fonts}


@lru_cache(maxsize=None if not settings.DEBUG else 0)
def landing_html():
    try:
        return (DIST / "landing.html").read_text()
    except FileNotFoundError:
        return ""


def shell(request):
    from .modules import nav

    user, org = request.user, getattr(request, "org", None)
    out = {"site": settings.SITE_NAME, "root": settings.ROOT_DOMAIN, "rootUrl": f"{settings.SITE_SCHEME}://{settings.ROOT_DOMAIN}{settings.SITE_PORT}",
           "contact": settings.CONTACT_EMAIL, "csrf": get_token(request), "org": org.name if org else None, "user": None}
    if org and user.is_authenticated:
        out |= {"user": str(user), "nav": nav(user), "unread": user.notifications.filter(read_at=None).count()}
    elif not org and request.path.startswith("/platform/") and user.is_authenticated and user.is_superuser:
        out |= {"user": str(user), "org": f"{settings.SITE_NAME} platform", "logout": "/platform/logout/",
                "nav": [("Platform", [("/platform/", "Associations"), ("/platform/requests/", "Demo requests"), ("/platform/accounts/", "Accounts")])]}
    return out


def is_prefetch(request):
    return "X-Prefetch" in request.headers


def page(request, component, props=None, *, title="", status=200, entry="app"):
    data = {"component": component, "title": title, "props": props or {}, "url": request.get_full_path(), "shell": shell(request),
            "flash": [] if is_prefetch(request) else [[m.tags, str(m)] for m in messages.get_messages(request)]}
    if "X-Purok" in request.headers:
        res = JsonResponse(data, status=status)
    else:
        html = ""
        if component == "Landing":
            html = landing_html()
            for token, value in (("%SITE%", settings.SITE_NAME), ("%ROOT%", settings.ROOT_DOMAIN), ("%CONTACT%", settings.CONTACT_EMAIL), ("%TRIAL%", settings.TRIAL_DAYS)):
                html = html.replace(token, escape(value))
        res = render(request, "shell.html", {"page": data, "assets": assets(f"src/{entry}.jsx"), "html": html, "SITE_NAME": settings.SITE_NAME}, status=status)
    patch_vary_headers(res, ["X-Purok"])
    res["Cache-Control"] = "no-store"
    return res


def form_page(request, form, title, *, submit, note="", back="", status=200, **kw):
    """A page that is just a form. It posts to its own address unless `action` says otherwise."""
    return page(request, "Form", {"title": title, "form": form_json(form), "submit": submit, "note": note, "back": back, **kw}, title=title, status=status)


def message_page(request, heading, text, *, status=200, link=None):
    """A short standalone page, outside the menu."""
    return page(request, "Message", {"heading": heading, "text": text, "link": link}, title=heading, status=status, entry="site")


def not_found(request, exception=None):
    if "X-Purok" in request.headers:
        return JsonResponse({"error": "This page doesn't exist, or your account can't open it."}, status=404)
    return HttpResponse("<h1>Page not found</h1><p>It doesn't exist, or your account can't open it.</p><p><a href='/'>Go to the first page</a></p>", status=404)



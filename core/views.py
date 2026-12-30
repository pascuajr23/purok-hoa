import csv
import io
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps
from pathlib import Path

import segno
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import Count, ProtectedError, Q, Sum
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import billing
from .accounts import invite, send_access_link
from .forms import ImportForm, SettingsForm, TeamForm, module_form
from .models import (Amenity, Announcement, Bond, Booking, Charge, Complaint, Event, Expense, GatePass, Incident, Notification, Org, Payment, Poll,
                     Resident, Unit, User, Vehicle, Vote)
from .modules import ABILITIES, LEVELS, MODULES, ROLE_ACCESS, access, allowed, sees_money, tell_staff
from .notify import audit, notify
from .pages import act, badge, cell, day, fingerprint, form_json, form_page, is_prefetch, moment, once, page, peso, stale, table_cell


def member(*abilities):
    """Signed in, and allowed to do at least one of these. No abilities means anyone in the association."""
    def wrap(view):
        @wraps(view)
        @login_required
        def inner(request, *args, **kwargs):
            if abilities and not allowed(request.user, *abilities):
                raise Http404
            if request.user.role == "resident" and not request.user.units().exists():
                return page(request, "Empty", {"title": "No active home", "text": "Your account isn't linked to a current unit. If you still live here, ask your HOA office to update your record."},
                            title="No active home", status=403)
            return view(request, *args, **kwargs)
        return inner
    return wrap


def admin_only(view):
    @member()
    @wraps(view)
    def inner(request, *args, **kwargs):
        if request.user.role != "admin":
            raise Http404
        return view(request, *args, **kwargs)
    return inner


def csv_response(name, header, rows):
    res = HttpResponse("\ufeff", content_type="text/csv; charset=utf-8")
    res["Content-Disposition"] = f'attachment; filename="{name}.csv"'
    out = csv.writer(res)
    out.writerow(header)
    for row in rows:
        # A leading =, +, - or @ would run as a formula when opened in Excel.
        out.writerow([f"'{v}" if isinstance(v, str) and v[:1] in "=+-@\t\r" and v else v for v in row])
    return res


# --- records ---

def load(request, key, need="read"):
    mod = MODULES.get(key)
    if not mod or not mod.can(request.user, need):
        raise Http404
    return mod, mod.rows(request.user)


@member()
def record_list(request, key):
    mod, rows = load(request, key)
    q, status = request.GET.get("q", "").strip(), request.GET.get("status", "")
    if q and mod.search:
        match = Q()
        for f in mod.search:
            match |= Q(**{f"{f}__icontains": q})
        rows = rows.filter(match)
    statuses = next((f.choices for f in mod.model._meta.fields if f.name == "status"), None)
    if status and statuses:
        rows = rows.filter(status=status)
    if request.GET.get("export"):
        fields = [f for f in mod.model._meta.fields if f.name not in ("org", "created_by", "user", "period", "code", "remittance", "source", "fee_by")
                  and not (key == "units" and f.name == "notes" and not mod.can(request.user, "manage"))]
        return csv_response(key, [f.verbose_name for f in fields], ([str(cell(o, f.name)["value"] or "") for f in fields] for o in rows))
    user, creates = request.user, mod.can(request.user, "create")
    cols = []
    for c in mod.columns:
        f = None if c == "__str__" else mod.model._meta.get_field(c)
        cols.append({"label": f.verbose_name if f else mod.singular, "num": bool(f) and f.get_internal_type() == "DecimalField"})
    paged = Paginator(rows, 50).get_page(request.GET.get("page"))
    actions = []
    if user.role != "resident" and paged.paginator.count:
        actions.append(act("Download CSV", "?export=1", download=True, query=True))
    if key == "charges" and allowed(user, "billing"):
        if missed := billing.missed_months(user.org):
            names = ", ".join(f"{m:%B %Y}" for m in missed)
            actions.append(act("Bill missed months", "/billing/run/", post={"what": "missed"}, confirm=f"No dues were billed for {names}. Bill them now? They'll be due today or later, so nobody is overdue at once."))
        actions += [act("Add penalties", "/billing/run/", post={"what": "penalties"}, confirm="Add this month's penalties to every unit with overdue dues?"),
                    act("Bill this month's dues", "/billing/run/", post={"what": "dues"}, confirm="Bill this month's dues to every unit that doesn't have them yet?")]
    if creates:
        actions.append(act("Send a payment" if key == "payments" and user.role == "resident" else f"Add {mod.singular}", f"/m/{key}/new/", "primary", panel=True))
    return page(request, "List", {
        "title": mod.title, "path": f"/m/{key}/", "columns": cols, "rows": [[f"/m/{key}/{o.pk}/", [table_cell(o, c) for c in mod.columns]] for o in paged],
        "q": q, "search": bool(mod.search), "status": status, "statuses": statuses, "page": paged.number, "pages": paged.paginator.num_pages, "count": paged.paginator.count,
        "actions": actions, "empty": "Nothing matches. Try a different search or filter." if q or status else mod.empty if creates else "Nothing here yet.",
    }, title=mod.title)


@member()
def record_detail(request, key, pk):
    mod, rows = load(request, key)
    obj = get_object_or_404(rows, pk=pk)
    user, names = request.user, list(mod.fields)
    manages, path = mod.can(user, "manage"), f"/m/{key}/{pk}/"
    if hasattr(obj, "status") and "status" not in names:
        names.append("status")
    if key == "units" and not manages:
        names.remove("notes")
    facts = []
    for n in names:
        c = cell(obj, n)
        if c["value"] == "" or n == "options":
            continue
        href = f"{path}file/{n}/" if c["kind"] == "file" else f"/m/units/{obj.unit_id}/" if n == "unit" and MODULES["units"].can(user, "read") \
            else f"/m/residents/{obj.resident_id}/" if n == "resident" and MODULES["residents"].can(user, "read") else None
        facts.append({"label": c["label"], "value": badge(c["value"], c["raw"]) if c["kind"] == "status" else c["value"], "href": href, "file": c["kind"] == "file"})
    if key == "passes":
        facts += [{"label": label, "value": v} for label, v in (("Arrived", moment(obj.time_in)), ("Left", moment(obj.time_out)), ("Entry fee paid", peso(obj.fee) if obj.fee else "")) if v]
    if user.role != "resident" and obj.created_by:
        facts.append({"label": "Added by", "value": f"{obj.created_by}, {day(timezone.localtime(obj.created_at))}"})

    actions, sections, props = [], [], {}
    if key == "units":
        if sees_money(user):
            facts.insert(0, {"label": "Balance", "value": peso(billing.balances(user.org, [obj.pk])[obj.pk]), "strong": True})
            actions.append(act("Statement of account", f"/statement/{pk}/", panel=True))
        if allowed(user, "collect", "route"):
            actions.append(act("Accept payment", f"/collect/{pk}/", panel=True))
        for k in ("residents", "vehicles", "violations", "bonds"):
            m = MODULES[k]
            if m.can(user, "read"):
                sections.append({"title": m.title, "rows": [linked(k, r) for r in m.rows(user).filter(unit=obj)[:20]],
                                 "add": act(f"Add {m.singular}", f"/m/{k}/new/?unit={pk}", panel=True) if m.can(user, "create") else None})
    elif key == "residents":
        if manages and obj.is_current and obj.kind != "household":
            actions.append(act("Send new sign-in link" if obj.user else "Invite to portal", f"/residents/{pk}/invite/", post={}))
        m = MODULES["vehicles"]
        if m.can(user, "read"):
            sections.append({"title": "Vehicles they use", "rows": [linked("vehicles", v) for v in m.rows(user).filter(resident=obj)],
                             "add": act("Add vehicle", f"/m/vehicles/new/?unit={obj.unit_id}&resident={pk}", panel=True) if m.can(user, "create") else None})
    elif key == "passes":
        if obj.status != "cancelled":
            props["qr"] = {"svg": segno.make(f"{user.org.url}/gate/{obj.code}/", error="m").svg_inline(scale=6, border=0, dark="#10261e", omitsize=True), "code": obj.code}
        if allowed(user, "gate"):
            actions.append(act("Open at the gate", f"/gate/{obj.code}/", panel=True))
    elif key == "amenities":
        if MODULES["bookings"].can(user, "create"):
            actions.append(act("Book this", f"/m/bookings/new/?amenity={pk}", "primary", panel=True))
        booked = Booking.objects.filter(amenity=obj, date__gte=timezone.localdate(), status__in=["pending", "approved"]).order_by("date", "start")[:30]
        sections.append({"title": "Already booked", "rows": [{"label": f"{b.date:%a, %b %-d}, {b.start:%-I:%M %p} to {b.end:%-I:%M %p}"} for b in booked], "empty": "Every date is free."})
    elif key == "polls":
        props["poll"] = poll_context(obj, user)
    elif key == "payments" and obj.source:
        actions.append(act("Receipt", f"/receipt/{pk}/", panel=True))
    if key in ("bookings", "passes") and obj.status in ("pending", "approved", "expected") and (manages or obj.created_by_id == user.pk):
        actions.append(act(f"Cancel {mod.singular}", f"{path}cancel/", post={}, confirm=f"Cancel this {mod.singular}?"))
    if manages and mod.can_delete:
        actions.append(act("Delete", f"{path}delete/", "danger", post={}, confirm=f"Delete this {mod.singular}? This can't be undone."))
    if manages and mod.form_fields(user, False):
        # Sent along so that editing starts at once, without another trip to the server.
        props["edit"] = {"action": f"{path}edit/", "form": form_json(module_form(mod, user, False)(instance=obj)), "submit": "Save changes"}
    return page(request, "Detail", {"title": str(obj), "back": [f"/m/{key}/", mod.title], "facts": facts, "actions": actions, "sections": sections, **props}, title=str(obj))


def linked(key, r):
    """One related record, with the detail that tells it apart from its neighbours."""
    note = {"residents": lambda: r.get_kind_display() if r.is_current else "Moved out", "vehicles": lambda: r.make + (f", {r.resident}" if r.resident else ""),
            "violations": lambda: day(r.date), "bonds": lambda: peso(r.amount)}[key]()
    return {"href": f"/m/{key}/{r.pk}/", "label": str(r), "note": note, "badge": badge(r.get_status_display(), r.status) if hasattr(r, "status") else None}


@member()
def record_form(request, key, pk=None):
    user = request.user
    mod, rows = load(request, key, "manage" if pk else "create")
    if pk and not mod.form_fields(user, False):
        raise Http404
    initial = {} if pk else {**(mod.initial if mod.can(user, "manage") else {}), **{k: v for k, v in request.GET.items() if k in ("unit", "amenity", "resident")}}
    Form = module_form(mod, user, not pk)
    with transaction.atomic():
        if pk and request.method == "POST":
            rows = rows.select_for_update(of=("self",), no_key=True)  # so stale() compares with what is really saved
        obj = get_object_or_404(rows, pk=pk) if pk else mod.model(org=user.org, created_by=user)
        before = getattr(obj, "status", None)
        if key == "bookings" and request.method == "POST":
            # Hold the amenity while checking for clashes, so two people can't book the same slot.
            list(Amenity.objects.select_for_update().filter(org=user.org).values_list("pk"))
        form = Form(request.POST or None, request.FILES or None, instance=obj, initial=initial)
        if request.method == "POST" and not stale(request, form) and form.is_valid():
            if key == "residents" and obj.user and obj.email.lower() != obj.user.email:
                obj.user = None  # a new address is a new person until they accept their own invitation

            def save():
                saved = form.save()
                audit(request, f"{'Updated' if pk else 'Added'} {mod.singular} “{saved}”" + (f" ({', '.join(form.changed_data)})" if pk else ""))
                if not pk and mod.after_create:
                    mod.after_create(saved, request)
                if not pk:
                    tell_staff(key, saved)
                if pk and before != getattr(saved, "status", None) and hasattr(saved, "unit"):
                    status_changed(mod, saved)
                return f"/m/{key}/{saved.pk}/"

            done = f"{mod.singular.capitalize()} saved."
            if not pk:
                return redirect(once(request, save, done))
            url = save()
            messages.success(request, done)
            return redirect(url)
    note = ""
    paying = key == "payments" and user.role == "resident"
    if paying:
        note = f"{user.org.payment_instructions or 'Ask your HOA office where to send payments.'}\n\nThen fill this in so the treasurer can match it. This form doesn't move any money."
    title = f"Edit {obj}" if pk else "Send a payment" if paying else f"Add {mod.singular}"
    return form_page(request, form, title, submit="Save changes" if pk else "Send for checking" if paying else f"Save {mod.singular}", note=note,
                     back=f"/m/{key}/{pk}/" if pk else f"/m/{key}/")


def status_changed(mod, obj):
    people = Resident.objects.filter(user=obj.created_by) if mod.scope == "creator" and obj.created_by_id else obj.unit.residents.exclude(kind="household")
    if mod.scope == "creator":
        people = people.filter(user__isnull=False)
    if mod.resident:
        notify(obj.org, people, f"{obj}: {obj.get_status_display().lower()}", getattr(obj, "response", ""), f"/m/{mod.key}/{obj.pk}/")


@member()
@require_POST
def record_delete(request, key, pk):
    mod, rows = load(request, key, "manage")
    obj = get_object_or_404(rows, pk=pk)
    if not mod.can_delete:
        raise Http404
    label = str(obj)
    try:
        obj.delete()
    except ProtectedError:
        messages.error(request, f"“{label}” has records attached, so it can't be deleted.")
        return redirect("detail", key, pk)
    audit(request, f"Deleted {mod.singular} “{label}”")
    messages.success(request, f"{mod.singular.capitalize()} deleted.")
    return redirect("list", key)


@member()
@require_POST
def record_cancel(request, key, pk):
    if key not in ("bookings", "passes"):
        raise Http404
    mod, rows = load(request, key, "create")
    rows = rows if mod.can(request.user, "manage") else rows.filter(created_by=request.user)
    done = rows.filter(pk=pk, status__in=["pending", "approved", "expected"]).update(status="cancelled")
    if done:
        audit(request, f"Cancelled {mod.singular} #{pk}")
        messages.success(request, f"{mod.singular.capitalize()} cancelled.")
    return redirect("detail", key, pk)


@member()
def file_view(request, key, pk, name):
    mod, rows = load(request, key)
    obj = get_object_or_404(rows, pk=pk)
    f = getattr(obj, name, None) if name in mod.fields else None
    if not f or not hasattr(f, "storage"):
        raise Http404
    return FileResponse(f.open("rb"), as_attachment=True, filename=f"{key}-{pk}-{name}{Path(f.name).suffix}")


# --- home pages ---

@member()
def index(request):
    user = request.user
    if user.role == "resident":
        return home(request)
    if user.manages:
        return dashboard(request)
    # Everyone else starts at their job.
    for ability, url in (("gate", "/gate/"), ("collect", "/collect/"), ("route", "/route/"), ("cash", "/cash/"), ("reports", "/reports/")):
        if allowed(user, ability):
            return redirect(url)
    first = next((k for k, m in MODULES.items() if m.can(user, "read")), None)
    if first:
        return redirect("list", first)
    return page(request, "Empty", {"title": "Nothing to show yet", "text": "Ask your administrator to turn on what you need."}, title="Home")


def dashboard(request):
    org, user, now = request.org, request.user, timezone.localdate()
    props = {"actions": [], "money": None}
    if MODULES["announcements"].can(user, "create"):
        props["actions"].append(act("Post announcement", "/m/announcements/new/", panel=True))
    if allowed(user, "collect"):
        props["actions"].append(act("Accept payment", "/collect/", "primary"))
    if allowed(user, "reports"):
        months = billing.monthly(org, now.year)[: now.month][-6:][::-1]
        owed = sum((b for b in billing.balances(org).values() if b > 0), Decimal(0))
        props["money"] = {
            "month": f"{months[0]['month']:%B}", "collected": peso(months[0]["collected"]), "billed": peso(months[0]["billed"]), "owed": peso(owed),
            "months": [{"name": f"{r['month']:%B}", "billed": peso(r["billed"]), "collected": peso(r["collected"]),
                        "rate": min(100, round(r["collected"] / r["billed"] * 100)) if r["billed"] else None} for r in months],
        }
    waiting = [(MODULES[k].model.objects.filter(org=org, status=status).count(), text, f"/m/{k}/?status={status}") for k, status, text in (
        ("payments", "pending", "Payments to check"), ("complaints", "open", "Open complaints"), ("vehicles", "pending", "Vehicles to approve"),
        ("bookings", "pending", "Bookings to approve"), ("incidents", "open", "Open incidents"), ("bonds", "inspection", "Construction projects to inspect"),
    ) if MODULES[k].can(user, "read")]
    if allowed(user, "billing") and MODULES["charges"].can(user, "read"):
        waiting.append((len(billing.missed_months(org)), "Past months with no dues billed", "/m/charges/"))
    if allowed(user, "cash"):
        waiting.append((len(billing.cash_on_hand(org)), "Staff holding cash to turn over", "/cash/"))
    if allowed(user, "activity"):
        waiting.append((Notification.objects.filter(Q(email_state="failed") | Q(sms_state="failed"), org=org).count(), "Messages that failed to send", "/activity/"))
    units = Unit.objects.filter(org=org).count()
    setup = [
        (units > 0, "Add your units and homeowners", "/import/"),
        (org.default_dues > 0 or org.dues_per_sqm > 0, "Set your monthly dues", "/settings/"),
        (bool(org.payment_instructions), "Tell homeowners how to pay", "/settings/"),
        (User.objects.filter(org=org, role="resident").exists(), "Invite homeowners to the portal", "/m/residents/"),
    ]
    leases = []
    if MODULES["residents"].can(user, "read"):
        leases = Resident.objects.filter(org=org, is_current=True, contract_end__range=(now, now + timedelta(days=45))).select_related("unit").order_by("contract_end")[:6]
    return page(request, "Dashboard", {
        **props, "units": units, "waiting": [w for w in waiting if w[0]], "setup": setup if user.role == "admin" and not all(x[0] for x in setup) else None,
        "events": [{"href": f"/m/events/{e.pk}/", "label": e.title, "note": day(e.date)} for e in Event.objects.filter(org=org, date__gte=now).order_by("date")[:4]] if MODULES["events"].can(user, "read") else [],
        "leases": [{"href": f"/m/residents/{r.pk}/", "label": f"{r}, {r.unit}", "note": day(r.contract_end)} for r in leases],
    }, title="Dashboard")


@member()
def home(request):
    units, now = list(request.user.units()), timezone.localdate()
    totals = billing.balances(request.org, units)
    return page(request, "Home", {
        "name": request.user.first_name or str(request.user),
        "units": [{"id": u.pk, "name": str(u), "balance": peso(totals[u.pk]), "state": (totals[u.pk] > 0) - (totals[u.pk] < 0)} for u in units],
        "resident": request.user.role == "resident",
        "news": [{"href": f"/m/announcements/{a.pk}/", "label": a.title, "text": a.body[:200]} for a in Announcement.objects.filter(org=request.org)[:4]],
        "events": [{"href": f"/m/events/{e.pk}/", "label": e.title, "note": day(e.date)} for e in Event.objects.filter(org=request.org, date__gte=now).order_by("date")[:4]],
        "passes": [{"href": f"/m/passes/{p.pk}/", "label": p.visitor, "note": day(p.date)}
                   for p in GatePass.objects.filter(created_by=request.user, date__gte=now, status="expected")[:4]],
        "polls": [{"href": f"/m/polls/{p.pk}/", "label": p.question, "note": f"Until {day(p.closes)}"} for p in Poll.objects.filter(org=request.org, closes__gte=now)[:3]],
        "pending": [f"Your payment of {peso(p.amount)} for {p.unit} is being checked." for p in Payment.objects.filter(unit__in=units, status="pending").select_related("unit")],
    }, title="Home")


@member()
def links(request):
    """Every unit with its people and vehicles, joined up."""
    user = request.user
    mods = [MODULES[k] for k in ("units", "residents", "vehicles")]
    if not all(m.can(user, "read") for m in mods):
        raise Http404
    units = {u.pk: {"id": u.pk, "name": str(u), "block": u.block, "street": u.street, "status": badge(u.get_status_display(), ""), "people": [], "cars": []} for u in mods[0].rows(user)}
    if sees_money(user):
        for uid, owed in billing.balances(user.org).items():
            if owed > 0:
                units[uid]["owes"] = peso(owed)
    for r in mods[1].rows(user).filter(is_current=True):
        units[r.unit_id]["people"].append({"id": r.pk, "name": r.name, "kind": r.kind, "role": r.relationship or r.get_kind_display()})
    for v in mods[2].rows(user).exclude(status="rejected"):
        units[v.unit_id]["cars"].append({"id": v.pk, "plate": v.plate, "make": v.make, "kind": v.kind, "who": v.resident_id, "waiting": v.status == "pending"})
    return page(request, "Links", {"units": list(units.values()), "canAdd": {k: MODULES[k].can(user, "create") for k in ("units", "residents", "vehicles")}}, title="Linked records")


# --- money ---

@member()
def statement(request, pk):
    if request.user.role == "resident":
        units = request.user.units()
    elif sees_money(request.user):
        units = Unit.objects.filter(org=request.org)
    else:
        units = request.user.units()  # a guard who also lives here sees only their own home
    unit = get_object_or_404(units, pk=pk)
    rows, total = billing.statement(unit)
    owner = unit.residents.filter(kind="owner", is_current=True).first()
    user, actions = request.user, [act("Print or save as PDF", "", print=True)]
    if allowed(user, "collect", "route"):
        actions.append(act("Accept payment", f"/collect/{pk}/", "primary", panel=True))
    elif MODULES["payments"].can(user, "create"):
        actions.append(act("Send a payment" if user.role == "resident" else "Record payment", f"/m/payments/new/?unit={pk}", "primary", panel=True))
    return page(request, "Statement", {
        "title": "Statement of account", "sub": ", ".join(str(x) for x in (unit, unit.street, owner) if x) + f". As of {day(timezone.localdate())}.",
        "org": [request.org.name, request.org.address, request.org.contact_phone], "actions": actions,
        "rows": [[day(r["date"]), r["text"], peso(r["charge"]) if r["charge"] is not None else "", peso(r["paid"]) if r["paid"] is not None else "", peso(r["balance"])] for r in rows],
        "total": peso(total), "advance": total < 0, "howToPay": request.org.payment_instructions,
    }, title=f"Statement, {unit}")


@member("billing")
@require_POST
def run_billing(request):
    if request.POST.get("what") == "penalties":
        n = billing.apply_penalties(request.org)
        text = f"{n} penalties added." if n else "No new penalties to add."
    elif request.POST.get("what") == "missed":
        months = billing.missed_months(request.org)
        n = sum(billing.generate_dues(request.org, m, missed=True) for m in months)
        text = f"{n} charges added for {', '.join(f'{m:%B %Y}' for m in months)}." if n else "No missed months to bill."
    else:
        n = billing.generate_dues(request.org, timezone.localdate())
        text = f"{n} units billed for this month." if n else "Nothing to bill. Every unit already has this month's dues, or no dues are set."
    audit(request, f"Ran billing: {text}")
    messages.success(request, text)
    return redirect("list", "charges") if MODULES["charges"].can(request.user, "read") else redirect("index")


@member("reports")
def delinquencies(request):
    rows = billing.aging(request.org)
    keys = ["current", "d30", "d60", "d90", "over"]
    if request.GET.get("export"):
        return csv_response("overdue-accounts", ["Unit", "Owner", "Mobile", "Not yet due", "1-30 days", "31-60 days", "61-90 days", "Over 90 days", "Overdue"],
                            [[str(r["unit"]), str(r["contact"] or ""), r["contact"].phone if r["contact"] else "", *[r[k] for k in keys], r["overdue"]] for r in rows])
    if request.method == "POST":
        with transaction.atomic():
            Org.objects.select_for_update(no_key=True).get(pk=request.org.pk)  # two officers may press this at once
            sent = set(Notification.objects.filter(org=request.org, title__startswith="Reminder: ", created_at__date=timezone.localdate()).values_list("path", flat=True))
            rows = [r for r in rows if f"/statement/{r['unit'].pk}/" not in sent]
            for r in rows:
                notify(request.org, r["unit"].residents.exclude(kind="household"), f"Reminder: ₱{r['overdue']:,.2f} is overdue",
                       f"This is for {r['unit']}. Open your statement to see the details and send a payment.", f"/statement/{r['unit'].pk}/", sms=True)
            if rows:
                audit(request, f"Sent payment reminders to {len(rows)} units")
        messages.success(request, f"Reminders queued for {len(rows)} units." if rows else "Everyone overdue was already reminded today.")
        return redirect("delinquencies")
    shown = ["d30", "d60", "d90", "over", "overdue"]
    return page(request, "Table", {
        "title": "Overdue accounts", "sub": "Payments always cover the oldest charge first.",
        "actions": [act("Download CSV", "?export=1", download=True), act("Send reminders", "", "primary", post={}, confirm=f"Send a reminder to every overdue unit ({len(rows)})?")] if rows else [],
        "columns": [{"label": x} for x in ("Unit", "Owner")] + [{"label": x, "num": True} for x in ("1 to 30 days", "31 to 60", "61 to 90", "Over 90", "Overdue")],
        "rows": [[f"/statement/{r['unit'].pk}/", [str(r["unit"]), str(r["contact"] or ""), *[peso(r[k]) for k in shown]]] for r in rows],
        "foot": ["Total", "", *[peso(sum((r[k] for r in rows), Decimal(0))) for k in shown]] if rows else None, "empty": "No overdue accounts.",
    }, title="Overdue accounts")


@member()
def reports(request):
    if not allowed(request.user, "reports") and not (request.user.role == "resident" and request.org.share_finances):
        raise Http404
    now = timezone.localdate().year
    year = int(request.GET["year"]) if request.GET.get("year", "").isdigit() and 2000 <= int(request.GET["year"]) <= now else now
    months = billing.monthly(request.org, year)
    labels = dict(Expense.Category.choices)
    cats = [(labels[c], t) for c, t in Expense.objects.filter(org=request.org, date__year=year).order_by().values_list("category").annotate(t=Sum("amount")).order_by("-t")]
    keys = ("billed", "collected", "fees", "spent", "net")
    totals = {k: sum((m[k] for m in months), Decimal(0)) for k in keys}
    head = ["Month", "Billed", "Dues collected", "Entry fees", "Expenses", "Net"]
    if request.GET.get("export"):
        return csv_response(f"financial-report-{year}", head, [[f"{m['month']:%B %Y}", *[m[k] for k in keys]] for m in months] + [["Total", *totals.values()]])
    years = [act(str(y), f"?year={y}") for y in (year - 1, year + 1) if y <= now]
    return page(request, "Table", {
        "title": f"Financial report, {year}", "org": [request.org.name],
        "actions": [*years, act("Download CSV", f"?year={year}&export=1", download=True), act("Print or save as PDF", "", "primary", print=True)],
        "columns": [{"label": h, "num": i > 0} for i, h in enumerate(head)], "rows": [[None, [f"{m['month']:%B}", *[peso(m[k]) for k in keys]]] for m in months],
        "foot": ["Total", *[peso(totals[k]) for k in keys]],
        "extra": {"title": "Where the money went", "rows": [[c, peso(t)] for c, t in cats], "empty": "No expenses recorded this year."},
    }, title=f"Financial report {year}")


# --- polls ---

def poll_context(poll, user):
    mine = user.units().filter(residents__user=user, residents__kind="owner", residents__is_current=True)
    voted = set(poll.votes.filter(unit__in=mine).values_list("unit", flat=True))
    to_vote = [u for u in mine if u.pk not in voted] if poll.is_open else []
    counts = dict(poll.votes.order_by().values_list("choice").annotate(Count("id")))
    total = sum(counts.values())
    show = MODULES["polls"].can(user, "manage") or not poll.is_open or bool(voted)
    return {"href": f"/polls/{poll.pk}/vote/", "open": poll.is_open, "choices": poll.choices, "units": [[u.pk, str(u)] for u in to_vote], "total": total,
            "results": [(c, counts.get(c, 0), round(counts.get(c, 0) / total * 100) if total else 0) for c in poll.choices] if show else None}


@member()
@require_POST
def vote(request, pk):
    poll = get_object_or_404(Poll, org=request.org, pk=pk)
    votable = {str(pk) for pk, _ in poll_context(poll, request.user)["units"]}
    unit = Unit.objects.get(pk=request.POST["unit"]) if request.POST.get("unit") in votable else None
    choice = request.POST.get("choice")
    if not unit or choice not in poll.choices:
        messages.error(request, "Pick one of the choices to vote.")
    else:
        try:
            with transaction.atomic():
                Vote.objects.create(org=request.org, poll=poll, unit=unit, choice=choice, created_by=request.user)
            messages.success(request, f"Vote recorded for {unit}.")
        except IntegrityError:
            messages.error(request, f"{unit} has already voted.")
    return redirect("detail", "polls", pk)


# --- messages, people, setup ---

@member()
def inbox(request):
    items = list(request.user.notifications.all()[:100])
    if not is_prefetch(request):
        request.user.notifications.filter(read_at=None).update(read_at=timezone.now())
    return page(request, "Inbox", {"items": [{"href": n.path, "label": n.title, "text": n.body[:300], "note": f"{timezone.localtime(n.created_at):%b %-d}", "new": not n.read_at} for n in items]},
                title="Messages")


NO_EMAIL = f"This site can't send email yet, so nothing was sent. Ask {settings.CONTACT_EMAIL} for a sign-in link to give them."


@member()
@require_POST
def invite_resident(request, pk):
    load(request, "residents", "manage")
    r = get_object_or_404(Resident, org=request.org, pk=pk, is_current=True)
    if r.kind == "household":
        messages.error(request, "Portal accounts are for owners and tenants.")
    elif r.user and not settings.EMAIL_ON:
        messages.error(request, NO_EMAIL)
    elif r.user:
        try:
            send_access_link(r.user, "Here is a new link to your homeowner portal.")
            messages.success(request, f"Sent a new link to {r.user.email}.")
        except OSError:
            messages.error(request, "The email couldn't be sent. Try again later.")
    elif not r.email:
        messages.error(request, "Add an email address for this person first.")
    else:
        try:
            with transaction.atomic():
                r.user, created = invite(request.org, r.name, r.email, "resident")
                r.save(update_fields=["user"])
                audit(request, f"Invited {r.name} to the portal")
            if created and not settings.EMAIL_ON:
                messages.error(request, f"Account created for {r.email}. {NO_EMAIL}")
            else:
                messages.success(request, f"Invitation sent to {r.email}." if created else f"Linked to the existing account for {r.email}.")
        except OSError:
            messages.error(request, "The invitation email couldn't be sent. Try again later.")
    return redirect("detail", "residents", pk)


def team_rows(org):
    return User.objects.filter(org=org).exclude(role="resident").order_by("first_name")


@admin_only
def team(request):
    return page(request, "Table", {
        "title": "Staff & permissions", "sub": "Officers, cashiers, collectors and guards. Open a person to change what they can do.",
        "actions": [act("Add staff", "/team/new/", "primary", panel=True)], "columns": [{"label": x} for x in ("Name", "Email", "Role", "Access")],
        "rows": [[f"/team/{p.pk}/", [str(p), p.email, p.get_role_display() + (", customized" if p.role not in ("admin",) and p.access else ""),
                                     "You" if p == request.user else badge("Can sign in", "active") if p.is_active else badge("Removed", "gone")]] for p in team_rows(request.org)],
    }, title="Staff & permissions")


@admin_only
def team_new(request):
    form = TeamForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        existing = User.objects.filter(username=User.username_for(request.org, d["email"])).first()
        if existing and existing.role != "resident":
            form.add_error("email", f"{existing} is already on the staff list. Open their name to change their role.")
        elif not existing and not d["password"] and not settings.EMAIL_ON:
            form.add_error("password", "This site can't send email yet. Set a password and tell them in person.")
        else:
            try:
                with transaction.atomic():
                    if existing:  # a homeowner joining the staff keeps their own password
                        user, sent = existing, False
                        user.role, user.access = d["role"], {}
                        user.save(update_fields=["role", "access"])
                    else:
                        user, sent = invite(request.org, d["name"], d["email"], d["role"], d["password"])
                    audit(request, f"Gave {user} the {d['role']} role")
                messages.success(request, f"{user} already had a homeowner account, so they sign in with the same password." if existing
                                 else f"{user} can sign in now." if d["password"] else f"Invitation sent to {user.email}.")
                return redirect("team_member", user.pk)
            except OSError:
                form.add_error(None, "The invitation email couldn't be sent. Set a password for them instead.")
    return form_page(request, form, "Add staff", submit="Add to staff", back="/team/")


@admin_only
@transaction.atomic
def team_member(request, pk):
    rows = team_rows(request.org)
    who = get_object_or_404(rows.select_for_update(no_key=True) if request.method == "POST" else rows, pk=pk)
    version = fingerprint([who.role, sorted(who.access.items())])
    if request.method == "POST":
        if who == request.user:
            raise Http404  # so there is always at least one administrator
        what = request.POST.get("what")
        if what == "active":
            who.is_active = not who.is_active
            who.save(update_fields=["is_active"])
            audit(request, f"{'Restored' if who.is_active else 'Removed'} access for {who}")
            messages.success(request, f"{who} {'can sign in again' if who.is_active else 'can no longer sign in'}.")
        elif what == "password" and who.role != "admin":
            try:
                validate_password(request.POST.get("password", ""), who)
                who.set_password(request.POST["password"])
                who.save(update_fields=["password"])
                audit(request, f"Set a new password for {who}")
                messages.success(request, f"New password set for {who}. Tell them in person.")
            except ValidationError as e:
                messages.error(request, " ".join(e.messages))
        elif what == "access" and request.POST.get("version", version) != version:
            messages.error(request, f"Someone else changed what {who} can do while you had this open. This is what's saved now. Make your change again if it's still needed.")
        elif what == "access" and request.POST.get("role") in ROLE_ACCESS:
            who.role, base = request.POST["role"], ROLE_ACCESS[request.POST["role"]]
            chosen = {}
            if who.role not in ("admin", "resident"):
                for k in MODULES:
                    v = request.POST.get(f"access-{k}")
                    if v in ("none", *LEVELS) and v != base.get(k, "none"):
                        chosen[k] = v
                for k in ABILITIES:
                    if (v := request.POST.get(f"access-{k}") == "on") != base.get(k, False):
                        chosen[k] = v
            who.access = chosen
            who.save(update_fields=["role", "access"])
            audit(request, f"Changed what {who} can do: {who.get_role_display()}" + (f", with {', '.join(sorted(chosen))} changed" if chosen else ""))
            messages.success(request, "Permissions saved." if who.role != "resident" else f"{who} is no longer on the staff.")
            if who.role == "resident":
                return redirect("team")
        return redirect("team_member", pk)
    return page(request, "Member", {
        "title": str(who), "email": who.email, "role": who.role, "you": who == request.user, "active": who.is_active, "access": access(who), "version": version,
        "roles": [[v, label] for v, label in User.Role.choices], "defaults": ROLE_ACCESS,
        "modules": [[k, m.title, m.group] for k, m in MODULES.items()], "abilities": [[k, label, text] for k, (label, text) in ABILITIES.items()],
    }, title=str(who))


@admin_only
def org_settings(request):
    with transaction.atomic():
        rows = Org.objects.select_for_update(no_key=True) if request.method == "POST" else Org.objects
        form = SettingsForm(request.POST or None, instance=rows.get(pk=request.org.pk))
        if request.method == "POST" and not stale(request, form) and form.is_valid():
            form.save()
            audit(request, f"Changed association settings ({', '.join(form.changed_data)})")
            messages.success(request, "Settings saved.")
            return redirect("settings")
    return form_page(request, form, "Association settings", submit="Save settings", sub=f"Your address is {request.org.host}")


@member("activity")
def activity(request):
    failed = Notification.objects.filter(Q(email_state="failed") | Q(sms_state="failed"), org=request.org)[:50]
    paged = Paginator(request.org.auditlog_set.select_related("user"), 100).get_page(request.GET.get("page"))
    return page(request, "Activity", {
        "failed": [f"{n.title} to {n.email or n.phone}" for n in failed], "rows": [[a.action, str(a.user or "Removed account"), moment(a.at)] for a in paged],
        "page": paged.number, "pages": paged.paginator.num_pages,
    }, title="Activity log")


IMPORT_COLUMNS = ["block", "lot", "street", "lot_area", "monthly_dues", "owner_name", "email", "phone", "opening_balance"]


def import_rows(org, user, text):
    """Adds units with their owners and opening balances. Returns (added, errors); saves nothing if any row is wrong."""
    reader = csv.DictReader(io.StringIO(text))
    reader.fieldnames = [(h or "").strip().lower().replace(" ", "_") for h in reader.fieldnames or []]
    if not {"block", "lot"} <= set(reader.fieldnames):
        return 0, ["The first row must have column names, including block and lot. Start from the template."]
    errors, seen = [], set(Unit.objects.filter(org=org).values_list("block", "lot"))
    added = 0
    with transaction.atomic():
        for line, raw in enumerate(reader, 2):
            row = {k: (v or "").strip() for k, v in raw.items() if k in IMPORT_COLUMNS and not isinstance(v, list)}
            if not any(row.values()):
                continue
            try:
                nums = {}
                for k in ("lot_area", "monthly_dues", "opening_balance"):
                    v = row.get(k, "").replace(",", "").replace("₱", "")
                    try:
                        nums[k] = Decimal(v) if v else None
                    except InvalidOperation:
                        raise ValidationError(f"{k} “{v}” is not a number")
                    if nums[k] is not None and not (nums[k].is_finite() and nums[k] >= 0):
                        raise ValidationError(f"{k} must be zero or more")
                key = (row["block"], row["lot"])
                if key in seen:
                    raise ValidationError(f"Blk {key[0]} Lot {key[1]} is already on the list")
                unit = Unit(org=org, created_by=user, block=key[0], lot=key[1], street=row.get("street", ""), lot_area=nums["lot_area"], monthly_dues=nums["monthly_dues"])
                unit.full_clean()
                unit.save()
                seen.add(key)
                if row.get("owner_name"):
                    if row.get("email"):
                        validate_email(row["email"])
                    owner = Resident(org=org, created_by=user, unit=unit, name=row["owner_name"], email=row.get("email", ""), phone=row.get("phone", ""))
                    owner.full_clean()
                    owner.save()
                if nums["opening_balance"]:
                    charge = Charge(org=org, created_by=user, unit=unit, kind="opening", description="Balance from previous records", amount=nums["opening_balance"])
                    charge.full_clean()
                    charge.save()
                added += 1
            except ValidationError as e:
                errors.append(f"Row {line}: {'; '.join(e.messages)}")
        if errors:
            transaction.set_rollback(True)
    return (0 if errors else added), errors


@member("import")
def import_units(request):
    if request.GET.get("template"):
        return csv_response("units-template", IMPORT_COLUMNS, [["1", "1", "Sampaguita St.", "120", "", "Juan Dela Cruz", "juan@example.com", "09171234567", "1500.00"]])
    form, errors = ImportForm(request.POST or None, request.FILES or None), []
    if request.method == "POST" and form.is_valid():
        added, errors = import_rows(request.org, request.user, form.cleaned_data["file"])
        if not errors:
            audit(request, f"Imported {added} units")
            messages.success(request, f"{added} units added.")
            return redirect("list", "units") if MODULES["units"].can(request.user, "read") else redirect("index")
    return form_page(request, form, "Import units and homeowners", submit="Import units", sub="Bring your current list over from Excel in one go.",
                     note=f"Columns: {', '.join(IMPORT_COLUMNS)}. Only block and lot are required. Leave monthly_dues blank to use the association's rate. Importing doesn't email anyone.",
                     actions=[act("Download template", "?template=1", download=True)],
                     problems={"title": "Nothing was imported. Fix these rows and upload again:", "rows": errors[:20], "more": max(0, len(errors) - 20)} if errors else None)

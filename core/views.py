import csv
import io

from decimal import Decimal, InvalidOperation
from functools import wraps
from pathlib import Path

import segno
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import Count, ProtectedError, Q, Sum
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_POST

from . import billing
from .accounts import invite, send_access_link
from .forms import ImportForm, SettingsForm, TeamForm, module_form
from .models import (Amenity, Announcement, Bond, Booking, Charge, Complaint, Expense, GatePass, Notification, Payment, Poll,
                     Resident, Unit, User, Vehicle, Vote)
from .modules import MODULES
from .notify import audit, notify
from .templatetags.hoa import cell


def role(*roles):
    """Signed in, with one of these roles. No roles means anyone in the association."""
    def wrap(view):
        @wraps(view)
        @login_required
        def inner(request, *args, **kwargs):
            if roles and request.user.role not in roles:
                raise Http404
            if request.user.role == "resident" and not request.user.units().exists():
                return render(request, "app/no_home.html", status=403)
            return view(request, *args, **kwargs)
        return inner
    return wrap


OFFICERS = ("admin", "officer")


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


@role()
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
        fields = [f for f in mod.model._meta.fields if f.name not in ("org", "created_by", "user", "period", "code")]
        return csv_response(key, [f.verbose_name for f in fields], ([str(cell(o, f.name)["value"] or "") for f in fields] for o in rows))
    labels = [mod.singular.capitalize() if c == "__str__" else mod.model._meta.get_field(c).verbose_name for c in mod.columns]
    return render(request, "app/list.html", {
        "mod": mod, "labels": labels, "page": Paginator(rows, 50).get_page(request.GET.get("page")), "q": q, "status": status,
        "statuses": statuses, "can_create": mod.can(request.user, "create"),
    })


@role()
def record_detail(request, key, pk):
    mod, rows = load(request, key)
    obj = get_object_or_404(rows, pk=pk)
    user, names = request.user, list(mod.fields)
    if hasattr(obj, "status") and "status" not in names:
        names.append("status")
    if not user.manages:
        names = [n for n in names if not (key == "units" and n == "notes")]
    ctx = {"mod": mod, "obj": obj, "names": names, "can_manage": mod.can(user, "manage"),
           "can_edit": mod.can(user, "manage") and mod.form_fields(user, False),
           "can_cancel": key in ("bookings", "passes") and obj.status in ("pending", "approved", "expected") and (user.manages or obj.created_by_id == user.pk)}
    if key == "units":
        ctx["balance"] = billing.balances(user.org, [obj.pk])[obj.pk]
        ctx["related"] = [(MODULES[k], MODULES[k].rows(user).filter(unit=obj)[:10]) for k in ("residents", "vehicles", "violations", "bonds")]
    elif key == "passes":
        ctx["qr"] = mark_safe(segno.make(f"{user.org.url}/gate/{obj.code}/", error="m").svg_inline(scale=6, border=0, dark="#10261e", omitsize=True))
    elif key == "amenities":
        ctx["booked"] = Booking.objects.filter(amenity=obj, date__gte=timezone.localdate(), status__in=["pending", "approved"]).order_by("date", "start")[:30]
    elif key == "polls":
        ctx |= poll_context(obj, user)
    return render(request, "app/detail.html", ctx)


@role()
def record_form(request, key, pk=None):
    user = request.user
    mod, rows = load(request, key, "manage" if pk else "create")
    obj = get_object_or_404(rows, pk=pk) if pk else mod.model(org=user.org, created_by=user)
    if pk and not mod.form_fields(user, False):
        raise Http404
    before = getattr(obj, "status", None)
    initial = {} if pk else {**(mod.initial if user.manages else {}), **{k: v for k, v in request.GET.items() if k in ("unit", "amenity")}}
    Form = module_form(mod, user, not pk)
    with transaction.atomic():
        if key == "bookings" and request.method == "POST":
            # Hold the amenity while checking for clashes, so two people can't book the same slot.
            list(Amenity.objects.select_for_update().filter(org=user.org).values_list("pk"))
        form = Form(request.POST or None, request.FILES or None, instance=obj, initial=initial)
        if request.method == "POST" and form.is_valid():
            if key == "residents" and obj.user and obj.email.lower() != obj.user.email:
                obj.user = None  # a new address is a new person until they accept their own invitation
            obj = form.save()
            audit(request, f"{'Updated' if pk else 'Added'} {mod.singular} “{obj}”" + (f" ({', '.join(form.changed_data)})" if pk else ""))
            if not pk and mod.after_create:
                mod.after_create(obj, request)
            if pk and before != getattr(obj, "status", None) and hasattr(obj, "unit"):
                status_changed(mod, obj)
            messages.success(request, f"{mod.singular.capitalize()} saved.")
            return redirect("detail", key, obj.pk)
    return render(request, "app/form.html", {"mod": mod, "obj": obj if pk else None, "form": form})


def status_changed(mod, obj):
    people = Resident.objects.filter(user=obj.created_by) if mod.scope == "creator" and obj.created_by_id else obj.unit.residents.exclude(kind="household")
    if mod.scope == "creator":
        people = people.filter(user__isnull=False)
    if mod.resident:
        notify(obj.org, people, f"{obj}: {obj.get_status_display().lower()}", getattr(obj, "response", ""), f"/m/{mod.key}/{obj.pk}/")


@role(*OFFICERS)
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


@role()
@require_POST
def record_cancel(request, key, pk):
    if key not in ("bookings", "passes"):
        raise Http404
    mod, rows = load(request, key, "create")
    rows = rows if request.user.manages else rows.filter(created_by=request.user)
    done = rows.filter(pk=pk, status__in=["pending", "approved", "expected"]).update(status="cancelled")
    if done:
        audit(request, f"Cancelled {mod.singular} #{pk}")
        messages.success(request, f"{mod.singular.capitalize()} cancelled.")
    return redirect("detail", key, pk)


@role()
def file_view(request, key, pk, name):
    mod, rows = load(request, key)
    obj = get_object_or_404(rows, pk=pk)
    f = getattr(obj, name, None) if name in mod.fields else None
    if not f or not hasattr(f, "storage"):
        raise Http404
    return FileResponse(f.open("rb"), as_attachment=True, filename=f"{key}-{pk}-{name}{Path(f.name).suffix}")


# --- home pages ---

@role()
def index(request):
    return {"resident": home, "guard": gate}.get(request.user.role, dashboard)(request)


@role(*OFFICERS)
def dashboard(request):
    org, now = request.org, timezone.localdate()
    months = billing.monthly(org, now.year)[: now.month][-6:][::-1]
    for r in months:
        r["rate"] = min(100, round(r["collected"] / r["billed"] * 100)) if r["billed"] else None
    owed = sum((b for b in billing.balances(org).values() if b > 0), Decimal(0))
    waiting = [
        (Payment.objects.filter(org=org, status="pending").count(), "Payments to check", "/m/payments/?status=pending"),
        (Complaint.objects.filter(org=org, status="open").count(), "Open complaints", "/m/complaints/?status=open"),
        (Vehicle.objects.filter(org=org, status="pending").count(), "Vehicles to approve", "/m/vehicles/?status=pending"),
        (Booking.objects.filter(org=org, status="pending").count(), "Bookings to approve", "/m/bookings/?status=pending"),
        (Bond.objects.filter(org=org, status="inspection").count(), "Construction projects to inspect", "/m/bonds/?status=inspection"),
        (Notification.objects.filter(Q(email_state="failed") | Q(sms_state="failed"), org=org).count(), "Messages that failed to send", "/activity/"),
    ]
    units = Unit.objects.filter(org=org).count()
    setup = [
        (units > 0, "Add your units and homeowners", "/import/"),
        (org.default_dues > 0 or org.dues_per_sqm > 0, "Set your monthly dues", "/settings/"),
        (bool(org.payment_instructions), "Tell homeowners how to pay", "/settings/"),
        (User.objects.filter(org=org, role="resident").exists(), "Invite homeowners to the portal", "/m/residents/"),
    ]
    return render(request, "app/dashboard.html", {
        "months": months, "this": months[0], "owed": owed, "units": units, "waiting": [w for w in waiting if w[0]],
        "setup": setup if not all(s[0] for s in setup) else None,
    })


@role()
def home(request):
    units = list(request.user.units())
    totals = billing.balances(request.org, units)
    for u in units:
        u.balance = totals[u.pk]
    return render(request, "app/home.html", {
        "units": units, "news": Announcement.objects.filter(org=request.org)[:4],
        "passes": GatePass.objects.filter(created_by=request.user, date__gte=timezone.localdate(), status="expected")[:4],
        "polls": Poll.objects.filter(org=request.org, closes__gte=timezone.localdate())[:3],
        "pending": Payment.objects.filter(unit__in=units, status="pending"),
    })


# --- money ---

@role("admin", "officer", "resident")
def statement(request, pk):
    units = Unit.objects.filter(org=request.org) if request.user.manages else request.user.units()
    unit = get_object_or_404(units, pk=pk)
    rows, total = billing.statement(unit)
    return render(request, "app/statement.html", {"unit": unit, "rows": rows, "total": total, "today": timezone.localdate(),
                                                  "owner": unit.residents.filter(kind="owner", is_current=True).first()})


@role(*OFFICERS)
@require_POST
def run_billing(request):
    if request.POST.get("what") == "penalties":
        n = billing.apply_penalties(request.org)
        text = f"{n} penalties added." if n else "No new penalties to add."
    else:
        n = billing.generate_dues(request.org, timezone.localdate())
        text = f"{n} units billed for this month." if n else "Nothing to bill. Every unit already has this month's dues, or no dues are set."
    audit(request, f"Ran billing: {text}")
    messages.success(request, text)
    return redirect("list", "charges")


@role(*OFFICERS)
def delinquencies(request):
    rows = billing.aging(request.org)
    keys = ["current", "d30", "d60", "d90", "over"]
    if request.GET.get("export"):
        return csv_response("overdue-accounts", ["Unit", "Owner", "Mobile", "Not yet due", "1-30 days", "31-60 days", "61-90 days", "Over 90 days", "Overdue"],
                            [[str(r["unit"]), str(r["contact"] or ""), r["contact"].phone if r["contact"] else "", *[r[k] for k in keys], r["overdue"]] for r in rows])
    if request.method == "POST":
        for r in rows:
            notify(request.org, r["unit"].residents.exclude(kind="household"), f"Reminder: ₱{r['overdue']:,.2f} is overdue",
                   f"This is for {r['unit']}. Open your statement to see the details and send a payment.", f"/statement/{r['unit'].pk}/", sms=True)
        audit(request, f"Sent payment reminders to {len(rows)} units")
        messages.success(request, f"Reminders queued for {len(rows)} units.")
        return redirect("delinquencies")
    return render(request, "app/delinquencies.html", {"rows": rows, "totals": {k: sum((r[k] for r in rows), Decimal(0)) for k in [*keys, "overdue"]}})


@role("admin", "officer", "resident")
def reports(request):
    if not request.user.manages and not request.org.share_finances:
        raise Http404
    now = timezone.localdate().year
    year = int(request.GET["year"]) if request.GET.get("year", "").isdigit() and 2000 <= int(request.GET["year"]) <= now else now
    months = billing.monthly(request.org, year)
    labels = dict(Expense.Category.choices)
    cats = [(labels[c], t) for c, t in Expense.objects.filter(org=request.org, date__year=year).order_by().values_list("category").annotate(t=Sum("amount")).order_by("-t")]
    totals = {k: sum((m[k] for m in months), Decimal(0)) for k in ("billed", "collected", "spent", "net")}
    if request.GET.get("export"):
        return csv_response(f"financial-report-{year}", ["Month", "Billed", "Collected", "Expenses", "Net"],
                            [[f"{m['month']:%B %Y}", m["billed"], m["collected"], m["spent"], m["net"]] for m in months] + [["Total", *totals.values()]])
    return render(request, "app/reports.html", {"months": months, "totals": totals, "cats": cats, "year": year, "prev": year - 1, "next": year + 1 if year < now else None})


# --- gate ---

@role("admin", "officer", "guard")
def gate(request):
    q, today = request.GET.get("q", "").strip(), timezone.localdate()
    ctx = {"q": q, "passes": GatePass.objects.filter(Q(date=today) | Q(status="inside"), org=request.org).exclude(status="cancelled").select_related("unit")}
    if q:
        plate = q.upper().replace(" ", "").replace("-", "")
        ctx["passes"] = GatePass.objects.filter(Q(code=q.upper()) | Q(visitor__icontains=q) | Q(plate__icontains=q), org=request.org, date=today).select_related("unit")
        ctx["vehicles"] = Vehicle.objects.filter(org=request.org, status="approved", plate__icontains=plate).select_related("unit") if plate else []
    return render(request, "app/gate.html", ctx)


@role("admin", "officer", "guard")
def gate_pass(request, code):
    p = get_object_or_404(GatePass.objects.select_related("unit"), org=request.org, code=code.upper())
    today = timezone.localdate()
    if request.method == "POST":
        # Conditional updates, so a double tap or two guards can't log the same entry twice.
        rows = GatePass.objects.filter(pk=p.pk)
        if request.POST.get("move") == "in":
            ok = rows.filter(status="expected", date=today).update(status="inside", time_in=timezone.now())
        else:
            ok = rows.filter(status="inside").update(status="left", time_out=timezone.now())
        if ok:
            verb = "arrived" if request.POST.get("move") == "in" else "left"
            audit(request, f"{p.visitor} {verb}, visiting {p.unit}")
            if verb == "arrived" and p.created_by_id:
                notify(p.org, Resident.objects.filter(user=p.created_by), f"{p.visitor} has arrived", "Checked in at the gate.", f"/m/passes/{p.pk}/")
            messages.success(request, f"{p.visitor} {verb}.")
        else:
            messages.error(request, "This pass was already used or isn't for today.")
        return redirect("gate_pass", p.code)
    problem = "This pass was cancelled." if p.status == "cancelled" else f"This pass is for {p.date:%B %-d, %Y}, not today." if p.status == "expected" and p.date != today else ""
    return render(request, "app/gate_pass.html", {"p": p, "problem": problem})


# --- polls ---

def poll_context(poll, user):
    mine = user.units().filter(residents__user=user, residents__kind="owner", residents__is_current=True)
    voted = set(poll.votes.filter(unit__in=mine).values_list("unit", flat=True))
    to_vote = [u for u in mine if u.pk not in voted] if poll.is_open else []
    counts = dict(poll.votes.order_by().values_list("choice").annotate(Count("id")))
    total = sum(counts.values())
    show = user.manages or not poll.is_open or bool(voted)
    return {"to_vote": to_vote, "voted": voted, "total": total,
            "results": [(c, counts.get(c, 0), round(counts.get(c, 0) / total * 100) if total else 0) for c in poll.choices] if show else None}


@role()
@require_POST
def vote(request, pk):
    poll = get_object_or_404(Poll, org=request.org, pk=pk)
    units = {str(u.pk): u for u in poll_context(poll, request.user)["to_vote"]}
    unit, choice = units.get(request.POST.get("unit")), request.POST.get("choice")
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

@role()
def inbox(request):
    items = list(request.user.notifications.all()[:100])
    request.user.notifications.filter(read_at=None).update(read_at=timezone.now())
    return render(request, "app/inbox.html", {"items": items})


@role(*OFFICERS)
@require_POST
def invite_resident(request, pk):
    r = get_object_or_404(Resident, org=request.org, pk=pk, is_current=True)
    if r.kind == "household":
        messages.error(request, "Portal accounts are for owners and tenants.")
    elif r.user:
        send_access_link(r.user, "Here is a new link to your homeowner portal.")
        messages.success(request, f"Sent a new link to {r.user.email}.")
    elif not r.email:
        messages.error(request, "Add an email address for this person first.")
    else:
        try:
            with transaction.atomic():
                r.user, created = invite(request.org, r.name, r.email, "resident")
                r.save(update_fields=["user"])
                audit(request, f"Invited {r.name} to the portal")
            messages.success(request, f"Invitation sent to {r.email}." if created else f"Linked to the existing account for {r.email}.")
        except OSError:
            messages.error(request, "The invitation email couldn't be sent. Try again later.")
    return redirect("detail", "residents", pk)


@role("admin")
def team(request):
    people = User.objects.filter(org=request.org).exclude(role="resident").order_by("first_name")
    form = TeamForm(request.POST if request.POST.get("add") else None)
    if request.method == "POST" and not request.POST.get("add"):
        member = get_object_or_404(people.exclude(pk=request.user.pk), pk=request.POST.get("member") or 0)
        member.is_active = not member.is_active
        member.save(update_fields=["is_active"])
        audit(request, f"{'Restored' if member.is_active else 'Removed'} access for {member}")
        messages.success(request, f"{member} {'can sign in again' if member.is_active else 'can no longer sign in'}.")
        return redirect("team")
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        if d["role"] == "resident" and not User.objects.filter(username=User.username_for(request.org, d["email"])).exists():
            form.add_error("role", "Invite new homeowners from Homeowners & tenants, so they're linked to a unit.")
            return render(request, "app/team.html", {"people": people, "form": form})
        try:
            with transaction.atomic():
                user, created = invite(request.org, d["name"], d["email"], d["role"])
                if not created and user != request.user:
                    user.role = d["role"]
                    user.save(update_fields=["role"])
                audit(request, f"Gave {user} the {d['role']} role")
            messages.success(request, f"Invitation sent to {user.email}." if created else f"{user} already had an account. Role updated.")
            return redirect("team")
        except OSError:
            form.add_error(None, "The invitation email couldn't be sent. Try again later.")
    return render(request, "app/team.html", {"people": people, "form": form})


@role("admin")
def org_settings(request):
    form = SettingsForm(request.POST or None, instance=request.org)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit(request, f"Changed association settings ({', '.join(form.changed_data)})")
        messages.success(request, "Settings saved.")
        return redirect("settings")
    return render(request, "app/settings.html", {"form": form})


@role(*OFFICERS)
def activity(request):
    failed = Notification.objects.filter(Q(email_state="failed") | Q(sms_state="failed"), org=request.org)[:50]
    return render(request, "app/activity.html", {"page": Paginator(request.org.auditlog_set.select_related("user"), 100).get_page(request.GET.get("page")), "failed": failed})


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


@role(*OFFICERS)
def import_units(request):
    if request.GET.get("template"):
        return csv_response("units-template", IMPORT_COLUMNS, [["1", "1", "Sampaguita St.", "120", "", "Juan Dela Cruz", "juan@example.com", "09171234567", "1500.00"]])
    form, errors = ImportForm(request.POST or None, request.FILES or None), []
    if request.method == "POST" and form.is_valid():
        added, errors = import_rows(request.org, request.user, form.cleaned_data["file"])
        if not errors:
            audit(request, f"Imported {added} units")
            messages.success(request, f"{added} units added.")
            return redirect("list", "units")
    return render(request, "app/import.html", {"form": form, "errors": errors, "columns": IMPORT_COLUMNS})

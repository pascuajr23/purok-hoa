"""Work screens for people who take money or watch the gate."""

from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.db.models import Max, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone

from . import billing
from .forms import PayForm, VisitForm, module_form
from .models import GatePass, Payment, Remittance, Resident, Unit, User, Vehicle, Visit, VisitorType
from .modules import MODULES, allowed
from .notify import audit, notify
from .pages import badge, day, form_json, moment, once, page, peso
from .views import member


def on_hand(user):
    return peso(billing.cash_on_hand(user.org)[user.pk][0])


def payer(unit):
    """Who normally pays: the tenant if there is one, or else the owner."""
    return unit.residents.filter(is_current=True).exclude(kind="household").order_by("-kind").first()


# --- taking payments ---

@member("collect")
def collect(request):
    q, org = request.GET.get("q", "").strip(), request.org
    found = []
    if q:
        match = Q()
        for word in q.lower().replace("blk", " ").replace("lot", " ").replace("block", " ").split():
            match &= Q(block__iexact=word) | Q(lot__iexact=word) | Q(street__icontains=word) | Q(residents__name__icontains=word, residents__is_current=True)
        units = list(Unit.objects.filter(match, org=org).distinct().prefetch_related("residents")[:25]) if match else []
        owed = billing.balances(org, units)
        found = [{"href": f"/collect/{u.pk}/", "label": str(u), "note": ", ".join(r.name for r in u.residents.all() if r.is_current and r.kind != "household") or u.street,
                  "amount": peso(owed[u.pk]), "owes": owed[u.pk] > 0} for u in units]
    today = Payment.objects.filter(org=org, created_by=request.user, date=timezone.localdate()).exclude(source="").select_related("unit")
    cash = sum((p.amount for p in today if p.method == "cash" and p.status == "verified"), Decimal(0))
    return page(request, "Collect", {
        "q": q, "found": found, "total": peso(cash), "count": len(today), "onHand": on_hand(request.user),
        "today": [[f"/receipt/{p.pk}/", [str(p.unit), p.get_method_display(), badge(p.get_status_display(), p.status), peso(p.amount)]] for p in today],
    }, title="Accept payments")


@member("route")
def route(request):
    """Houses with a balance, street by street, in the order someone would walk them."""
    org, today = request.org, timezone.localdate()
    owed = {uid: amount for uid, amount in billing.balances(org).items() if amount > 0}
    visits = {v.unit_id: v for v in Visit.objects.filter(pk__in=Visit.objects.filter(org=org, unit__in=owed).order_by().values("unit").annotate(last=Max("pk")).values("last"))}

    def number(text):
        digits = "".join(c for c in text if c.isdigit())
        return (int(digits) if digits else 0, text)

    stops = []
    for u in sorted(Unit.objects.filter(pk__in=owed).prefetch_related("residents"), key=lambda u: (u.street, number(u.block), number(u.lot))):
        v = visits.get(u.pk)
        who = next((r for r in sorted(u.residents.all(), key=lambda r: r.kind, reverse=True) if r.is_current and r.kind != "household"), None)
        stops.append({"href": f"/collect/{u.pk}/?route=1", "label": str(u), "street": u.street or "No street set", "note": str(who or ""), "amount": peso(owed[u.pk]),
                      "visit": badge(f"Promised {day(v.promised)}" if v.outcome == "promised" else v.get_outcome_display(), v.outcome) + [moment(v.created_at)] if v else None,
                      "today": bool(v) and timezone.localtime(v.created_at).date() == today})
    return page(request, "Route", {"stops": stops, "total": peso(sum(owed.values(), Decimal(0))), "onHand": on_hand(request.user)}, title="Collection route")


@member("collect", "route")
def collect_unit(request, pk):
    unit, user = get_object_or_404(Unit, org=request.org, pk=pk), request.user
    # Someone allowed to do both says which by where they came from.
    field = not allowed(user, "collect") or (allowed(user, "route") and "route" in request.GET)
    balance = billing.balances(user.org, [pk])[pk]
    what = request.POST.get("what")
    pay = PayForm(request.POST if what == "pay" else None, instance=Payment(org=user.org, unit=unit, created_by=user, source="field" if field else "office"),
                  initial={"amount": balance if balance > 0 else "", "method": "cash"})
    visit = VisitForm(request.POST if what == "visit" else None, instance=Visit(org=user.org, unit=unit, created_by=user))
    if what == "pay" and pay.is_valid():
        def save():
            p = pay.save(commit=False)
            # Cash in hand is certain. Anything sent by phone waits for the treasurer to find it in the account.
            p.status = "verified" if p.method == "cash" else "pending"
            p.save()
            audit(request, f"Accepted {peso(p.amount)} ({p.get_method_display()}) from {unit}, {p.get_source_display().lower()}")
            notify(user.org, unit.residents.exclude(kind="household"), f"Payment received: {peso(p.amount)}",
                   f"{p.get_method_display()}, received by {user}. If you didn't make this payment, tell the HOA office.", f"/receipt/{p.pk}/")
            return f"/receipt/{p.pk}/"

        return redirect(once(request, save))
    if what == "visit" and field and visit.is_valid():
        def save_visit():
            v = visit.save()
            audit(request, f"Visited {unit}: {v.get_outcome_display().lower()}")
            return request.get_full_path()

        url = once(request, save_visit)
        messages.success(request, f"Visit to {unit} saved.")
        return redirect(url)
    who = payer(unit)
    return page(request, "Pay", {
        "title": str(unit), "sub": ", ".join(x for x in (str(who or ""), unit.street) if x), "phone": who.phone if who else "", "balance": peso(balance), "owes": balance > 0,
        "items": [[c.description, day(c.due_date), peso(left)] for c, left in billing.unpaid(user.org, [pk]).get(pk, [])],
        "pay": form_json(pay), "visit": form_json(visit) if field else None, "statement": f"/statement/{pk}/",
        "visits": [[v.get_outcome_display() + (f", {day(v.promised)}" if v.promised else ""), v.notes, f"{moment(v.created_at)}, {v.created_by or 'removed account'}"]
                   for v in unit.visits.select_related("created_by")[:5]] if field else [],
    }, title=f"Payment, {unit}")


@member()
def receipt(request, pk):
    user = request.user
    p = get_object_or_404(Payment.objects.exclude(source="").select_related("unit", "created_by"), org=request.org, pk=pk)
    if not (MODULES["payments"].can(user, "read") and user.role != "resident" or p.created_by_id == user.pk or user.units().filter(pk=p.unit_id).exists()):
        raise Http404
    return page(request, "Receipt", {
        "org": [request.org.name, request.org.address, request.org.contact_phone], "number": f"{p.pk:06}", "amount": peso(p.amount), "status": badge(p.get_status_display(), p.status),
        "facts": [[a, b] for a, b in (("Date", moment(p.created_at)), ("Unit", str(p.unit)), ("Received from", str(payer(p.unit) or "")), ("Paid through", p.get_method_display()),
                                      ("Reference", p.reference), ("Official receipt no.", p.or_number), ("Received by", str(p.created_by or "")), 
                                      ("Balance now", peso(billing.balances(user.org, [p.unit_id])[p.unit_id]))) if b],
        "note": "This acknowledges your payment. It is not a BIR official receipt." if p.status != "pending" else "The treasurer still has to confirm this payment. Your balance changes after that.",
    }, title=f"Receipt {p.pk:06}")


@member("cash")
def cash(request):
    org, user = request.org, request.user
    if request.method == "POST":
        who = get_object_or_404(User, org=org, pk=request.POST.get("member") or 0)
        if who == user and user.role != "admin":
            messages.error(request, "Someone else has to receive the cash you collected.")
            return redirect("cash")
        try:
            expected = Decimal(request.POST.get("amount", ""))
        except InvalidOperation:
            expected = None
        done = billing.receive_cash(org, who, user, expected)
        if done:
            audit(request, f"Received {peso(done.amount)} in cash from {who}")
            messages.success(request, f"{peso(done.amount)} received from {who}.")
        else:
            messages.error(request, f"The amount {who} holds has changed. Count again using the new total.")
        return redirect("cash")
    held = {uid: v for uid, v in billing.cash_on_hand(org).items() if v[0]}
    people = {u.pk: u for u in User.objects.filter(pk__in=held)}
    return page(request, "Cash", {
        "held": [{"id": uid, "name": str(people[uid]), "role": people[uid].get_role_display(), "amount": peso(total), "raw": str(total), "items": n,
                  "own": people[uid] == user and user.role != "admin"} for uid, (total, n) in held.items()],
        "past": [[None, [moment(r.created_at), str(r.member or "Removed account"), str(r.created_by or "Removed account"), str(r.items), peso(r.amount)]]
                 for r in Remittance.objects.filter(org=org).select_related("member", "created_by")[:50]],
    }, title="Cash turnover")


# --- gate ---

def entry_fee(kind, request):
    return kind.fee if kind and "waive" not in request.POST else Decimal(0)


@member("gate")
def gate(request):
    org, user, today = request.org, request.user, timezone.localdate()
    q, form = request.GET.get("q", "").strip(), None
    Form = module_form(MODULES["passes"], user, True)
    if request.method == "POST":
        # A walk-in is a pass made and used at the same moment.
        form = Form({**request.POST.dict(), "date": today}, instance=GatePass(org=org, created_by=user))
        if form.is_valid():
            def save():
                p = form.save(commit=False)
                p.status, p.time_in, p.fee = "inside", timezone.now(), entry_fee(p.type, request)
                p.fee_by = user if p.fee else None
                p.save()
                audit(request, f"{p.visitor} arrived, visiting {p.unit}" + (f", paid {peso(p.fee)}" if p.fee else ", entry fee waived" if p.type and p.type.fee else ""))
                notify(org, p.unit.residents.exclude(kind="household"), f"{p.visitor} has arrived", f"{p.type.name if p.type else 'Visitor'}, logged at the gate for {p.unit}.", "/")
                return "/gate/"

            url = once(request, save)
            messages.success(request, f"{form.instance.visitor} logged in.")
            return redirect(url)
    base = GatePass.objects.filter(org=org).select_related("unit", "type")
    passes = base.filter(Q(date=today) | Q(status="inside")).exclude(status="cancelled")
    vehicles = []
    if q:
        plate = q.upper().replace(" ", "").replace("-", "")
        passes = base.filter(Q(code=q.upper()) | Q(visitor__icontains=q) | Q(plate__icontains=q)).filter(Q(date=today) | Q(status="inside"))
        vehicles = Vehicle.objects.filter(org=org, status="approved", plate__icontains=plate).select_related("unit", "resident")[:10] if plate else []
    order = {"inside": 0, "expected": 1}
    return page(request, "Gate", {
        "q": q, "form": form_json(form or Form(initial={"type": VisitorType.objects.filter(org=org).values_list("pk", flat=True).first()})),
        "types": [[t.pk, t.name, str(t.fee), peso(t.fee)] for t in VisitorType.objects.filter(org=org)], "onHand": on_hand(user),
        "passes": [{"code": p.code, "visitor": p.visitor, "unit": str(p.unit), "type": p.type.name if p.type else "", "plate": p.plate, "status": badge(p.get_status_display(), p.status),
                    "inside": p.status == "inside", "time": moment(p.time_out or p.time_in), "fee": peso(p.fee) if p.fee else ""} for p in sorted(passes, key=lambda p: order.get(p.status, 2))],
        "vehicles": [{"label": v.plate, "note": " ".join(x for x in (v.color, v.make) if x), "unit": f"{v.unit}" + (f", {v.resident}" if v.resident else "") + (f", sticker {v.sticker}" if v.sticker else "")} for v in vehicles],
    }, title="Gate")


@member("gate")
def gate_pass(request, code):
    p = get_object_or_404(GatePass.objects.select_related("unit", "type"), org=request.org, code=code.upper())
    today = timezone.localdate()
    if request.method == "POST":
        # Conditional updates, so a double tap or two guards can't log the same entry twice.
        rows, arriving = GatePass.objects.filter(pk=p.pk), request.POST.get("move") == "in"
        if arriving:
            fee = entry_fee(p.type, request)
            ok = rows.filter(status="expected", date=today).update(status="inside", time_in=timezone.now(), fee=fee, fee_by=request.user if fee else None)
        else:
            ok = rows.filter(status="inside").update(status="left", time_out=timezone.now())
        if ok:
            verb = "arrived" if arriving else "left"
            audit(request, f"{p.visitor} {verb}, visiting {p.unit}" + (f", paid {peso(fee)}" if arriving and fee else ", entry fee waived" if arriving and p.type and p.type.fee else ""))
            if arriving and p.created_by_id:
                notify(p.org, Resident.objects.filter(user=p.created_by), f"{p.visitor} has arrived", "Checked in at the gate.", f"/m/passes/{p.pk}/")
            messages.success(request, f"{p.visitor} {verb}.")
        else:
            messages.error(request, "This pass was already used or isn't for today.")
        return redirect("gate") if request.POST.get("back") else redirect("gate_pass", p.code)
    problem = "This pass was cancelled." if p.status == "cancelled" else f"This pass is for {day(p.date)}, not today." if p.status == "expected" and p.date != today else ""
    return page(request, "GatePass", {
        "title": p.visitor, "status": badge(p.get_status_display(), p.status), "problem": problem, "move": "" if problem else {"expected": "in", "inside": "out"}.get(p.status, ""),
        "fee": peso(p.type.fee) if p.type and p.type.fee else "",
        "facts": [{"label": a, "value": b} for a, b in (("Visiting", ", ".join(x for x in (str(p.unit), p.unit.street) if x)), ("Type", p.type.name if p.type else ""), ("Date", day(p.date)), ("Purpose", p.purpose),
                                                       ("Plate", p.plate), ("Arrived", moment(p.time_in)), ("Left", moment(p.time_out)), ("Entry fee paid", peso(p.fee) if p.fee else "")) if b],
    }, title=p.visitor)



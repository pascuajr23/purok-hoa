from collections import defaultdict
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Count, Sum
from django.utils import timezone

from .models import Charge, Expense, GatePass, Org, Payment, Remittance, Unit
from .notify import notify

ZERO = Decimal("0")
CENT = Decimal("0.01")


def balances(org, units=None):
    """{unit_id: amount owed}. Only verified payments count."""
    charges, paid = Charge.objects.filter(org=org), Payment.objects.filter(org=org, status="verified")
    if units is not None:
        charges, paid = charges.filter(unit__in=units), paid.filter(unit__in=units)
    out = defaultdict(lambda: ZERO)
    for uid, total in charges.order_by().values_list("unit").annotate(Sum("amount")):
        out[uid] += total
    for uid, total in paid.order_by().values_list("unit").annotate(Sum("amount")):
        out[uid] -= total
    return out


def allocate(charges, paid):
    """Apply payments and negative adjustments to the oldest charges first. Returns [(charge, unpaid)]."""
    credit = paid - sum((c.amount for c in charges if c.amount < 0), ZERO)
    out = []
    for c in sorted((c for c in charges if c.amount > 0), key=lambda c: (c.due_date, c.pk)):
        used = min(credit, c.amount)
        credit -= used
        out.append((c, c.amount - used))
    return out


def unpaid(org, units=None):
    """{unit_id: [(charge, unpaid amount)]} for units that owe something."""
    owing = [uid for uid, bal in balances(org, units).items() if bal > 0]
    charges = defaultdict(list)
    for c in Charge.objects.filter(org=org, unit__in=owing):
        charges[c.unit_id].append(c)
    paid = dict(Payment.objects.filter(org=org, unit__in=owing, status="verified").order_by().values_list("unit").annotate(Sum("amount")))
    return {uid: [(c, left) for c, left in allocate(charges[uid], paid.get(uid, ZERO)) if left > 0] for uid in owing}


def aging(org):
    """Overdue units, split by how late each unpaid charge is. Largest first."""
    now, open_items = timezone.localdate(), unpaid(org)
    rows = []
    for unit in Unit.objects.filter(pk__in=open_items).prefetch_related("residents"):
        row = {"unit": unit, "current": ZERO, "d30": ZERO, "d60": ZERO, "d90": ZERO, "over": ZERO}
        for c, left in open_items[unit.pk]:
            days = (now - c.due_date).days
            key = "current" if days <= 0 else "d30" if days <= 30 else "d60" if days <= 60 else "d90" if days <= 90 else "over"
            row[key] += left
        row["overdue"] = row["d30"] + row["d60"] + row["d90"] + row["over"]
        row["contact"] = next((r for r in unit.residents.all() if r.is_current and r.kind == "owner"), None)
        if row["overdue"] > 0:
            rows.append(row)
    return sorted(rows, key=lambda r: -r["overdue"])


def dues_for(org, unit):
    if unit.monthly_dues is not None:
        amount = unit.monthly_dues
    elif org.dues_per_sqm and unit.lot_area:
        amount = org.dues_per_sqm * unit.lot_area
    else:
        amount = org.default_dues
    return amount.quantize(CENT, ROUND_HALF_UP)


def _add_charges(org, charges):
    Charge.objects.bulk_create(charges)
    totals = balances(org, [c.unit_id for c in charges])
    for c in charges:
        notify(org, c.unit.residents.exclude(kind="household"), f"{c.description}: ₱{c.amount:,.2f}",
               f"Due {c.due_date:%B %-d, %Y}. Your total balance is ₱{totals[c.unit_id]:,.2f}.", f"/statement/{c.unit_id}/")
    return len(charges)


def _start_run(org):
    """One billing run at a time. Locks the units, not the association, so payments and gate entries can still be saved."""
    list(Unit.objects.select_for_update(no_key=True).filter(org=org).values_list("pk"))
    return Org.objects.get(pk=org.pk)


def missed_months(org):
    """Months in the past year with no dues at all, after the first month billed. A paused portal leaves these."""
    billed = set(Charge.objects.filter(org=org, kind="dues").dates("date", "month"))
    out, month = [], timezone.localdate()
    for _ in range(12):
        month = (month.replace(day=1) - timedelta(days=1)).replace(day=1)
        if billed and month > min(billed) and month not in billed:
            out.append(month)
    return out[::-1]


@transaction.atomic
def generate_dues(org, day, missed=False):
    """Bills the month `day` falls in. Billing late never makes dues overdue on arrival. `missed` bills a past month, today."""
    org = _start_run(org)
    period = day.replace(day=1)
    units = Unit.objects.filter(org=org)
    if missed:
        day = timezone.localdate()
        units = units.filter(created_at__date__lt=(period + timedelta(days=32)).replace(day=1))
    billed = Charge.objects.filter(org=org, kind="dues", period=period).values("unit")
    new = [
        Charge(org=org, unit=u, kind="dues", period=period, amount=dues_for(org, u), date=period,
               due_date=max(period.replace(day=org.due_day), day), description=f"Monthly dues, {period:%B %Y}")
        for u in units.exclude(pk__in=billed) if dues_for(org, u) > 0
    ]
    return _add_charges(org, new)


@transaction.atomic
def apply_penalties(org, now=None):
    """One penalty per unit per month, on dues still unpaid after that month's due date plus grace."""
    org = _start_run(org)
    now, count = now or timezone.localdate(), 0
    if not org.penalty_rate:
        return 0
    this_month = now.replace(day=1)
    # Last month too, because a late due day plus grace can spill into the next month.
    for period in ((this_month - timedelta(days=1)).replace(day=1), this_month):
        due = period.replace(day=org.due_day)
        if now <= due + timedelta(days=org.grace_days):
            continue
        done = set(Charge.objects.filter(org=org, kind="penalty", period=period).values_list("unit", flat=True))
        # Paid on time but not checked yet: wait. If it's rejected, a later run adds the penalty.
        done |= set(Payment.objects.filter(org=org, status="pending", date__lte=due + timedelta(days=org.grace_days)).values_list("unit", flat=True))
        bases = {
            uid: sum((left for c, left in items if c.kind == "dues" and c.due_date <= due), ZERO)
            for uid, items in unpaid(org).items() if uid not in done
        }
        new = []
        for unit in Unit.objects.filter(pk__in=[uid for uid, base in bases.items() if base > 0]):
            amount = (bases[unit.pk] * org.penalty_rate / 100).quantize(CENT, ROUND_HALF_UP)
            if amount > 0:
                new.append(Charge(org=org, unit=unit, kind="penalty", period=period, amount=amount, date=now, due_date=now,
                                  description=f"Late payment penalty, {period:%B %Y}"))
        count += _add_charges(org, new)
    return count


def statement(unit):
    """Charges and verified payments in date order with a running balance."""
    rows = [(c.date, 0, c.description, c.amount, None) for c in unit.charges.all()]
    rows += [(p.date, 1, f"Payment, {p.get_method_display()} {p.reference}".strip(), None, p.amount) for p in unit.payments.filter(status="verified")]
    total, out = ZERO, []
    for day, _, text, charge, paid in sorted(rows, key=lambda r: r[:2]):
        total += (charge or ZERO) - (paid or ZERO)
        out.append({"date": day, "text": text, "charge": charge, "paid": paid, "balance": total})
    return out, total


def monthly(org, year):
    """Income and spending per month. Entry fees are money too, but they never settle anyone's dues."""
    def by_month(qs, amount="amount"):
        return {r["date__month"]: r["t"] for r in qs.filter(org=org, date__year=year).order_by().values("date__month").annotate(t=Sum(amount))}

    billed, got, spent = by_month(Charge.objects), by_month(Payment.objects.filter(status="verified")), by_month(Expense.objects)
    fees = by_month(GatePass.objects.filter(fee__gt=0), "fee")
    return [
        {"month": date(year, m, 1), "billed": billed.get(m, ZERO), "collected": got.get(m, ZERO), "fees": fees.get(m, ZERO),
         "spent": spent.get(m, ZERO), "net": got.get(m, ZERO) + fees.get(m, ZERO) - spent.get(m, ZERO)}
        for m in range(1, 13)
    ]


def cash_items(org):
    """Cash taken by staff and not yet handed over: (payments, entry fees)."""
    return (Payment.objects.filter(org=org, status="verified", method="cash", remittance=None, created_by__isnull=False).exclude(source=""),
            GatePass.objects.filter(org=org, fee__gt=0, remittance=None, fee_by__isnull=False))


def cash_on_hand(org):
    """{user_id: (amount, number of items)}"""
    out = defaultdict(lambda: (ZERO, 0))
    payments, passes = cash_items(org)
    for rows, who, amount in ((payments, "created_by", "amount"), (passes, "fee_by", "fee")):
        for uid, total, n in rows.order_by().values_list(who).annotate(Sum(amount), Count("id")):
            out[uid] = (out[uid][0] + total, out[uid][1] + n)
    return out


@transaction.atomic
def receive_cash(org, member, receiver, expected):
    """Marks everything `member` holds as handed over. Returns None if the amount changed since it was counted."""
    payments, passes = cash_items(org)
    payments = list(payments.filter(created_by=member).select_for_update())
    passes = list(passes.filter(fee_by=member).select_for_update())
    total = sum((p.amount for p in payments), ZERO) + sum((p.fee for p in passes), ZERO)
    if not total or total != expected:
        return None
    done = Remittance.objects.create(org=org, created_by=receiver, member=member, amount=total, items=len(payments) + len(passes))
    Payment.objects.filter(pk__in=[p.pk for p in payments]).update(remittance=done)
    GatePass.objects.filter(pk__in=[p.pk for p in passes]).update(remittance=done)
    return done

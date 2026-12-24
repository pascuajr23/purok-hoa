"""Every record type, who may do what with it, and which rows they see. Views stay generic."""

from dataclasses import dataclass, field

from django.db.models import Q

from . import models as m
from .notify import notify

LEVELS = ["read", "create", "manage"]


@dataclass
class Module:
    model: type
    title: str
    singular: str
    group: str
    empty: str
    columns: list
    fields: list
    search: list = field(default_factory=list)
    edit_fields: list | None = None  # officers, after creation; defaults to `fields`
    resident_fields: list | None = None
    resident: str | None = None
    guard: str | None = None
    scope: str = "org"  # what homeowners see: "org", their "unit", or only what they created ("creator")
    resident_filter: Q = field(default_factory=Q)
    guard_filter: Q = field(default_factory=Q)
    initial: dict = field(default_factory=dict)  # officer form defaults
    can_delete: bool = True
    after_create: object = None

    def level(self, user):
        return "manage" if user.manages else getattr(self, user.role, None)

    def can(self, user, need):
        level = self.level(user)
        return bool(level) and LEVELS.index(level) >= LEVELS.index(need)

    def rows(self, user):
        qs = self.model.objects.filter(org_id=user.org_id)
        if any(f.name == "unit" for f in self.model._meta.fields):
            qs = qs.select_related("unit")
        if user.role == "guard":
            return qs.filter(self.guard_filter)
        if user.manages:
            return qs
        qs = qs.filter(self.resident_filter)
        if self.scope == "unit":
            return qs.filter(unit__in=user.units())
        return qs.filter(created_by=user) if self.scope == "creator" else qs

    def form_fields(self, user, creating):
        if not user.manages and self.resident_fields is not None and user.role == "resident":
            return self.resident_fields
        return self.fields if creating or self.edit_fields is None else self.edit_fields


def everyone(org):
    return m.Resident.objects.filter(org=org)


def announce(a, request):
    notify(a.org, everyone(a.org), a.title, a.body, f"/m/announcements/{a.pk}/", sms=a.send_sms)


def announce_poll(p, request):
    notify(p.org, everyone(p.org).filter(kind="owner"), f"Vote now: {p.question}", f"Voting closes on {p.closes:%B %-d, %Y}.", f"/m/polls/{p.pk}/")


def record_violation(v, request):
    if v.fine > 0:
        m.Charge.objects.create(org=v.org, unit=v.unit, created_by=request.user, kind="fine", amount=v.fine, date=v.date, due_date=v.date, description=f"Fine: {v.rule}"[:160])
    fine = f" A fine of ₱{v.fine:,.2f} was added to your account." if v.fine > 0 else ""
    notify(v.org, v.unit.residents.exclude(kind="household"), f"Violation notice: {v.rule}", v.details + fine, f"/m/violations/{v.pk}/")


MODULES = {
    "units": Module(m.Unit, "Units", "unit", "Records", "Add your first unit, or import your whole list from a spreadsheet.",
        ["__str__", "street", "kind", "status", "lot_area"], ["block", "lot", "street", "kind", "status", "lot_area", "monthly_dues", "notes"], ["block", "lot", "street"]),
    "residents": Module(m.Resident, "Homeowners & tenants", "person", "Records", "Add owners, tenants and household members to their units.",
        ["name", "unit", "kind", "phone", "email", "is_current"],
        ["unit", "name", "kind", "relationship", "email", "phone", "moved_in", "contract_start", "contract_end", "contract", "is_current", "moved_out"],
        ["name", "email", "phone", "unit__block", "unit__lot"]),
    "vehicles": Module(m.Vehicle, "Vehicles", "vehicle", "Records", "Registered cars and motorcycles appear here.",
        ["plate", "unit", "kind", "make", "sticker", "status"], ["unit", "plate", "kind", "make", "color", "registration", "sticker", "status"],
        ["plate", "make", "sticker", "unit__block", "unit__lot"], resident_fields=["unit", "plate", "kind", "make", "color", "registration"],
        resident="create", guard="read", scope="unit", guard_filter=Q(status="approved"), initial={"status": "approved"}),
    "payments": Module(m.Payment, "Payments", "payment", "Money", "Payments you record or homeowners send appear here.",
        ["date", "unit", "amount", "method", "reference", "status"], ["unit", "amount", "date", "method", "reference", "or_number", "proof", "status", "notes"],
        ["reference", "or_number", "unit__block", "unit__lot"], edit_fields=["status", "or_number", "notes"],
        resident_fields=["unit", "amount", "date", "method", "reference", "proof"], resident="create", scope="unit", initial={"status": "verified"}, can_delete=False),
    "charges": Module(m.Charge, "Charges", "charge", "Money", "Bill this month's dues to create the first charges.",
        ["date", "unit", "kind", "description", "due_date", "amount"], ["unit", "kind", "description", "amount", "date", "due_date"],
        ["description", "unit__block", "unit__lot"], edit_fields=[], can_delete=False),
    "expenses": Module(m.Expense, "Expenses", "expense", "Money", "Record what the association spends to complete your reports.",
        ["date", "category", "payee", "description", "amount"], ["date", "category", "payee", "description", "amount", "reference", "receipt"], ["payee", "description", "reference"]),
    "announcements": Module(m.Announcement, "Announcements", "announcement", "Community", "No announcements yet.",
        ["title", "pinned", "created_at"], ["title", "body", "pinned", "send_sms"], ["title", "body"], edit_fields=["title", "body", "pinned"], resident="read", after_create=announce),
    "complaints": Module(m.Complaint, "Complaints & requests", "complaint", "Community", "No complaints filed.",
        ["subject", "unit", "category", "created_at", "status"], ["unit", "subject", "category", "details", "attachment", "status", "response"],
        ["subject", "details", "unit__block", "unit__lot"], edit_fields=["category", "status", "response"],
        resident_fields=["unit", "subject", "category", "details", "attachment"], resident="create", scope="creator"),
    "amenities": Module(m.Amenity, "Amenities", "amenity", "Community", "Add the clubhouse, court or pool so homeowners can book them.",
        ["name", "opens", "closes", "fee"], ["name", "description", "rules", "fee", "opens", "closes"], ["name"], resident="read"),
    "bookings": Module(m.Booking, "Bookings", "booking", "Community", "No bookings yet.",
        ["amenity", "date", "start", "end", "unit", "status"], ["amenity", "unit", "date", "start", "end", "purpose", "status"],
        ["amenity__name", "purpose", "unit__block", "unit__lot"], resident_fields=["amenity", "unit", "date", "start", "end", "purpose"],
        resident="create", scope="creator", initial={"status": "approved"}),
    "polls": Module(m.Poll, "Votes & polls", "poll", "Community", "Ask homeowners to decide something. Each unit gets one vote.",
        ["question", "closes"], ["question", "details", "options", "closes"], ["question"], edit_fields=["details", "closes"], resident="read", after_create=announce_poll),
    "passes": Module(m.GatePass, "Gate passes", "gate pass", "Security", "Create a pass before your visitor arrives.",
        ["visitor", "unit", "date", "purpose", "status"], ["unit", "visitor", "purpose", "plate", "date"], ["visitor", "plate", "code", "unit__block", "unit__lot"],
        resident="create", guard="create", scope="creator"),
    "violations": Module(m.Violation, "Violations", "violation", "Security", "No violations recorded.",
        ["date", "unit", "rule", "fine", "status"], ["unit", "date", "rule", "details", "photo", "fine", "status", "resolution"], ["rule", "unit__block", "unit__lot"],
        edit_fields=["details", "status", "resolution"], resident="read", scope="unit", can_delete=False, after_create=record_violation),
    "bonds": Module(m.Bond, "Construction bonds", "construction bond", "Property", "No construction bonds posted.",
        ["project", "unit", "contractor", "amount", "target_end", "status"], ["unit", "project", "contractor", "amount", "date_posted", "target_end", "permit", "status", "notes"],
        ["project", "contractor", "unit__block", "unit__lot"], resident="read", scope="unit"),
    "maintenance": Module(m.WorkOrder, "Maintenance", "job", "Property", "Track repairs to streetlights, roads and common areas.",
        ["title", "location", "assigned_to", "due", "cost", "status"], ["title", "location", "details", "assigned_to", "due", "cost", "photo", "status"], ["title", "location", "assigned_to"]),
    "documents": Module(m.Document, "Minutes & documents", "document", "Governance", "Keep minutes, resolutions and by-laws here.",
        ["title", "kind", "date", "public"], ["title", "kind", "date", "summary", "file", "public"], ["title", "summary"], resident="read", resident_filter=Q(public=True)),
    "board": Module(m.BoardMember, "Board directory", "board member", "Governance", "List your officers so homeowners know who to contact.",
        ["name", "position", "phone", "email"], ["name", "position", "phone", "email", "term_start", "term_end"], ["name", "position"], resident="read"),
}
for _key, _mod in MODULES.items():
    _mod.key = _key


def nav(user):
    """[(group, [(url, label)])] for the sidebar."""
    items = {}
    if user.manages:
        items["Overview"] = [("/", "Dashboard")]
        if user.units().exists():
            items["Overview"].append(("/home/", "My home"))
    elif user.role == "guard":
        items["Overview"] = [("/", "Gate")]
    else:
        items["Overview"] = [("/", "Home")]
    for key, mod in MODULES.items():
        if mod.can(user, "read"):
            items.setdefault(mod.group, []).append((f"/m/{key}/", mod.title))
    if user.manages:
        items["Money"] += [("/delinquencies/", "Overdue accounts"), ("/reports/", "Reports")]
        items["Security"].insert(0, ("/gate/", "Gate log"))
        items["Settings"] = [("/import/", "Import"), ("/activity/", "Activity log")]
        if user.role == "admin":
            items["Settings"] += [("/team/", "Officers & guards"), ("/settings/", "Association settings")]
    elif user.role == "resident" and user.org.share_finances:
        items["Governance"].append(("/reports/", "Financial report"))
    return list(items.items())

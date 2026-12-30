"""Every record type, who may do what with it, and which rows they see. Views stay generic."""

from dataclasses import dataclass, field

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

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
    scope: str = "org"  # what homeowners see: "org", their "unit", or only what they created ("creator")
    resident_filter: Q = field(default_factory=Q)
    guard_filter: Q = field(default_factory=Q)
    initial: dict = field(default_factory=dict)  # form defaults for people who manage the list
    can_delete: bool = True
    after_create: object = None

    def level(self, user):
        if user.role == "resident":
            return self.resident
        level = access(user).get(self.key)
        return level if level in LEVELS else None

    def can(self, user, need):
        level = self.level(user)
        return bool(level) and LEVELS.index(level) >= LEVELS.index(need)

    def rows(self, user):
        qs = self.model.objects.filter(org_id=user.org_id)
        if any(f.name == "unit" for f in self.model._meta.fields):
            qs = qs.select_related("unit")
        if user.role == "guard":
            return qs.filter(self.guard_filter)
        if user.role != "resident":
            return qs
        qs = qs.filter(self.resident_filter)
        if self.scope == "unit":
            return qs.filter(unit__in=user.units())
        return qs.filter(created_by=user) if self.scope == "creator" else qs

    def form_fields(self, user, creating):
        # People who can only add don't decide statuses, so their entries wait for someone who manages the list.
        if not self.can(user, "manage") and self.resident_fields is not None:
            return self.resident_fields
        return self.fields if creating or self.edit_fields is None else self.edit_fields


def everyone(org):
    return m.Resident.objects.filter(org=org)


def announce(a, request):
    notify(a.org, everyone(a.org), a.title, a.body, f"/m/announcements/{a.pk}/", sms=a.send_sms)


def announce_poll(p, request):
    notify(p.org, everyone(p.org).filter(kind="owner"), f"Vote now: {p.question}", f"Voting closes on {p.closes:%B %-d, %Y}.", f"/m/polls/{p.pk}/")


def announce_event(e, request):
    when = f"{e.date:%B %-d, %Y}" + (f" at {e.start:%-I:%M %p}" if e.start else "")
    notify(e.org, everyone(e.org), f"{e.title}, {when}", f"{e.place}\n{e.details}".strip(), f"/m/events/{e.pk}/")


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
        ["plate", "unit", "resident", "make", "sticker", "status"], ["unit", "resident", "plate", "kind", "make", "color", "registration", "sticker", "status"],
        ["plate", "make", "sticker", "unit__block", "unit__lot"], resident_fields=["unit", "resident", "plate", "kind", "make", "color", "registration"],
        resident="create", scope="unit", guard_filter=Q(status="approved"), initial={"status": "approved"}),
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
    "events": Module(m.Event, "Events", "event", "Community", "Add assemblies, clean-up drives and garbage schedules.",
        ["title", "date", "start", "place"], ["title", "date", "start", "place", "details"], ["title", "place"], resident="read", after_create=announce_event),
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
        ["visitor", "type", "unit", "date", "status"], ["unit", "type", "visitor", "purpose", "plate", "date"], ["visitor", "plate", "code", "unit__block", "unit__lot"],
        resident="create", scope="creator", can_delete=False),  # a deleted pass would take its entry fee with it
    "visitor-types": Module(m.VisitorType, "Visitor types & fees", "visitor type", "Security", "Add types such as guest or delivery rider.", ["name", "fee"], ["name", "fee"]),
    "incidents": Module(m.Incident, "Incident log", "incident", "Security", "Guards and officers record incidents and patrol notes here.",
        ["date", "title", "kind", "location", "status"], ["title", "kind", "date", "time", "location", "people", "details", "photo", "status", "action"],
        ["title", "location", "people", "details"], edit_fields=["kind", "location", "people", "status", "action"],
        resident_fields=["title", "kind", "date", "time", "location", "people", "details", "photo"], can_delete=False),
    "violations": Module(m.Violation, "Violations", "violation", "Security", "No violations recorded.",
        ["date", "unit", "rule", "fine", "status"], ["unit", "date", "rule", "details", "photo", "fine", "status", "resolution"], ["rule", "unit__block", "unit__lot"],
        edit_fields=["details", "status", "resolution"], resident="read", scope="unit", can_delete=False, after_create=record_violation),
    "bonds": Module(m.Bond, "Construction bonds", "construction bond", "Property", "No construction bonds posted.",
        ["project", "unit", "contractor", "amount", "target_end", "status"], ["unit", "project", "contractor", "amount", "date_posted", "target_end", "permit", "status", "notes"],
        ["project", "contractor", "unit__block", "unit__lot"], resident="read", scope="unit"),
    "maintenance": Module(m.WorkOrder, "Maintenance", "job", "Property", "Track repairs to streetlights, roads and common areas.",
        ["title", "location", "assigned_to", "due", "cost", "status"], ["title", "location", "details", "assigned_to", "due", "cost", "photo", "status"], ["title", "location", "assigned_to"]),
    "assets": Module(m.Asset, "Assets & equipment", "asset", "Property", "List what the association owns, from radios to the lawn mower.",
        ["name", "quantity", "location", "keeper", "status"], ["name", "quantity", "location", "keeper", "bought", "cost", "status", "notes"], ["name", "location", "keeper"]),
    "documents": Module(m.Document, "Minutes & documents", "document", "Governance", "Keep minutes, resolutions and by-laws here.",
        ["title", "kind", "date", "public"], ["title", "kind", "date", "summary", "file", "public"], ["title", "summary"], resident="read", resident_filter=Q(public=True)),
    "board": Module(m.BoardMember, "Board directory", "board member", "Governance", "List your officers so homeowners know who to contact.",
        ["name", "position", "phone", "email"], ["name", "position", "phone", "email", "term_start", "term_end"], ["name", "position"], resident="read"),
    "contacts": Module(m.Contact, "Hotlines & services", "contact", "Governance", "Add the barangay, police, hospital and trusted repair people.",
        ["name", "service", "phone"], ["name", "service", "phone", "notes"], ["name", "service"], resident="read"),
}
for _key, _mod in MODULES.items():
    _mod.key = _key

# Things that aren't a list of records. An administrator can switch each one on or off per person.
ABILITIES = {
    "collect": ("Accept payments at the office", "Look up a unit, take a payment and print a receipt."),
    "route": ("Collect house to house", "See which houses have a balance, take payments and log visits."),
    "gate": ("Work the gate", "Log visitors, let them in and out, and collect entry fees."),
    "cash": ("Receive collected cash", "Count and accept cash from cashiers, collectors and guards."),
    "billing": ("Bill dues and penalties", "Create this month's charges for every unit."),
    "reports": ("See finances", "Dashboard totals, overdue accounts and financial reports."),
    "import": ("Import units", "Add many units from a spreadsheet."),
    "activity": ("See the activity log", "Every change and who made it."),
}
EVERYTHING = {**dict.fromkeys(MODULES, "manage"), **dict.fromkeys(ABILITIES, True)}
ROLE_ACCESS = {
    "admin": EVERYTHING,
    "officer": EVERYTHING,
    "cashier": {"collect": True},
    "collector": {"route": True},
    "guard": {"gate": True, "passes": "create", "vehicles": "read", "incidents": "create"},
    "resident": {},
}


def access(user):
    """{module or ability: level or bool} for staff. Administrators can't be limited, homeowners can't be widened."""
    base = ROLE_ACCESS[user.role]
    return base if user.role in ("admin", "resident") else {**base, **user.access}


def allowed(user, *abilities):
    return any(access(user).get(a) is True for a in abilities)


def sees_money(user):
    return allowed(user, "collect", "route", "reports") or MODULES["charges"].can(user, "read")


# The status in which a new record waits for someone on the staff.
WAITING = {"payments": "pending", "complaints": "open", "bookings": "pending", "vehicles": "pending"}


def tell_staff(key, obj):
    """Messages everyone who can deal with a new record. At most one email per person, type and day, so dues week doesn't fill their inbox."""
    if key not in WAITING or obj.status != WAITING[key]:
        return
    mod = MODULES[key]
    title = f"New {mod.singular}: {obj}"[:200]
    # rows() too, because a guard never sees vehicles that are still waiting.
    staff = [u for u in m.User.objects.filter(org=obj.org, is_active=True).exclude(role="resident").exclude(pk=obj.created_by_id)
             if mod.can(u, "manage") and mod.rows(u).filter(pk=obj.pk).exists()]
    emailed = set(m.Notification.objects.filter(user__in=staff, title__startswith=f"New {mod.singular}: ", created_at__date=timezone.localdate())
                  .exclude(email_state="").values_list("user", flat=True))
    body, rows = f"For {obj.unit}. It's waiting for someone to check it.", []
    for u in staff:
        send = settings.EMAIL_ON and u.pk not in emailed
        rows.append(m.Notification(org=obj.org, user=u, title=title, path=f"/m/{key}/{obj.pk}/", email=u.email, email_state="queued" if send else "",
                                   body=body + (f" Any more {mod.title.lower()} today will be under Messages in the portal, not emailed." if send else "")))
    m.Notification.objects.bulk_create(rows)


def nav(user):
    """[(group, [(url, label)])] for the sidebar."""
    if user.role == "resident":
        items = {"Overview": [("/", "Home")]}
    else:
        items = {"Overview": [("/", "Dashboard")] if user.manages else []}
        if all(MODULES[k].can(user, "read") for k in ("units", "residents", "vehicles")):
            items["Overview"].append(("/links/", "Linked records"))
        for ability, url, label in (("collect", "/collect/", "Accept payments"), ("route", "/route/", "Collection route"), ("gate", "/gate/", "Gate")):
            if allowed(user, ability):
                items["Overview"].append((url, label))
        if user.units().exists():
            items["Overview"].append(("/home/", "My home"))
    for key, mod in MODULES.items():
        if mod.can(user, "read"):
            items.setdefault(mod.group, []).append((f"/m/{key}/", mod.title))
    if allowed(user, "cash"):
        items.setdefault("Money", []).append(("/cash/", "Cash turnover"))
    if allowed(user, "reports"):
        items.setdefault("Money", []).extend([("/delinquencies/", "Overdue accounts"), ("/reports/", "Reports")])
    elif user.role == "resident" and user.org.share_finances:
        items["Governance"].append(("/reports/", "Financial report"))
    settings = [(url, label) for ability, url, label in (("import", "/import/", "Import"), ("activity", "/activity/", "Activity log")) if allowed(user, ability)]
    if user.role == "admin":
        settings += [("/team/", "Staff & permissions"), ("/settings/", "Association settings")]
    if settings:
        items["Settings"] = settings
    return [(group, links) for group, links in items.items() if links]

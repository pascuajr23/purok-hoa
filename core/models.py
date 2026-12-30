import re
import secrets
import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator, MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.utils import timezone

RESERVED_SLUGS = {
    "www", "web", "admin", "api", "app", "mail", "smtp", "imap", "ftp", "ns1", "ns2", "static", "media",
    "help", "support", "status", "blog", "billing", "platform", "signup", "login", "autodiscover", "dev", "staging",
}
today = timezone.localdate


def validate_slug(value):
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{1,38}[a-z0-9])", value):
        raise ValidationError("Use 3 to 40 lowercase letters, numbers or hyphens.")
    if value in RESERVED_SLUGS:
        raise ValidationError("That address is reserved. Try another.")


def validate_size(f):
    if f.size > 10 * 1024 * 1024:
        raise ValidationError("Files can be up to 10 MB.")


def upload_path(instance, filename):
    return f"org{instance.org_id}/{uuid.uuid4().hex}{Path(filename).suffix.lower()}"


def upload(label, **kw):
    return models.FileField(
        label, upload_to=upload_path, blank=True, max_length=200,
        validators=[validate_size, FileExtensionValidator(["pdf", "jpg", "jpeg", "png", "webp", "doc", "docx", "xls", "xlsx"])],
        help_text="PDF, image, Word or Excel, up to 10 MB", **kw,
    )


def money(label, positive=True, **kw):
    if positive:
        kw["validators"] = [MinValueValidator(Decimal("0.01"))]
    return models.DecimalField(label, max_digits=12, decimal_places=2, **kw)


def pass_code():
    return "".join(secrets.choice("ABCDEFGHJKMNPQRSTUVWXYZ23456789") for _ in range(8))


def trial_end():
    return today() + timedelta(days=settings.TRIAL_DAYS)


class Org(models.Model):
    class Status(models.TextChoices):
        TRIAL = "trial", "Free trial"
        ACTIVE = "active", "Active"
        SUSPENDED = "suspended", "Suspended"

    name = models.CharField("association name", max_length=120)
    slug = models.CharField("web address", max_length=40, unique=True, validators=[validate_slug])
    status = models.CharField(max_length=10, choices=Status, default=Status.TRIAL)
    trial_ends = models.DateField(default=trial_end)
    sms_enabled = models.BooleanField(default=False, help_text="SMS costs you money per message. Turn on for paying associations.")
    created_at = models.DateTimeField(auto_now_add=True)

    address = models.CharField(max_length=200, blank=True)
    contact_phone = models.CharField(max_length=30, blank=True)
    payment_instructions = models.TextField(blank=True, help_text="Shown to homeowners when they pay, such as your GCash number or bank account.")
    default_dues = models.DecimalField("monthly dues per unit", max_digits=10, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    dues_per_sqm = models.DecimalField("monthly dues per sqm", max_digits=8, decimal_places=2, default=0, validators=[MinValueValidator(0)],
                                       help_text="If set, units with a lot area are billed by area.")
    due_day = models.PositiveSmallIntegerField("due day of the month", default=15, validators=[MinValueValidator(1), MaxValueValidator(28)])
    grace_days = models.PositiveSmallIntegerField("grace period (days)", default=0, validators=[MaxValueValidator(15)])
    penalty_rate = models.DecimalField("monthly penalty (%)", max_digits=5, decimal_places=2, default=0,
                                       validators=[MinValueValidator(0), MaxValueValidator(100)], help_text="Charged on overdue dues only, never on earlier penalties.")
    auto_billing = models.BooleanField("bill automatically", default=False,
                                       help_text="Creates this month's dues on the 1st and adds penalties after the due date. Turning it on bills the current month.")
    share_finances = models.BooleanField("share financial report", default=False, help_text="Lets homeowners see monthly totals. Never shows individual accounts.")

    def __str__(self):
        return self.name

    @property
    def is_open(self):
        return self.status == self.Status.ACTIVE or (self.status == self.Status.TRIAL and self.trial_ends >= today())

    @property
    def host(self):
        return f"{self.slug}.{settings.ROOT_DOMAIN}"

    @property
    def url(self):
        return f"{settings.SITE_SCHEME}://{self.host}{settings.SITE_PORT}"


class User(AbstractUser):
    class Role(models.TextChoices):
        ADMIN = "admin", "Administrator"
        OFFICER = "officer", "Officer"
        CASHIER = "cashier", "Cashier"
        COLLECTOR = "collector", "Collector"
        GUARD = "guard", "Guard"
        RESIDENT = "resident", "Homeowner"

    # Holds "<org id>:<email>", so the same person can belong to two associations.
    username = models.CharField(max_length=300, unique=True)
    org = models.ForeignKey(Org, null=True, blank=True, on_delete=models.CASCADE, related_name="users")
    role = models.CharField(max_length=10, choices=Role, default=Role.RESIDENT)
    # Only what differs from the role's defaults in modules.ROLE_ACCESS.
    access = models.JSONField(default=dict, blank=True)

    @staticmethod
    def username_for(org, email):
        return f"{org.pk}:{email.strip().lower()}"

    def save(self, *args, **kwargs):
        if self.org_id:
            self.email = self.email.strip().lower()
            self.username = self.username_for(self.org, self.email)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.get_full_name() or self.email or self.username

    @property
    def manages(self):
        return self.role in (self.Role.ADMIN, self.Role.OFFICER)

    def units(self):
        return Unit.objects.filter(org_id=self.org_id, residents__user=self, residents__is_current=True).distinct()


class Tenant(models.Model):
    """Every association-owned row. PROTECT everywhere: records are history, not disposable."""

    org = models.ForeignKey(Org, on_delete=models.CASCADE, editable=False)
    created_at = models.DateTimeField("added", auto_now_add=True)
    created_by = models.ForeignKey(User, null=True, editable=False, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        abstract = True
        ordering = ["-id"]


class Unit(Tenant):
    class Kind(models.TextChoices):
        HOUSE = "house", "House and lot"
        LOT = "lot", "Vacant lot"
        CONDO = "condo", "Condo unit"
        SHOP = "shop", "Commercial"

    class Status(models.TextChoices):
        OWNER = "owner", "Owner-occupied"
        RENTED = "rented", "Rented"
        VACANT = "vacant", "Vacant"
        BUILDING = "building", "Under construction"

    block = models.CharField("block or building", max_length=20)
    lot = models.CharField("lot or unit number", max_length=20)
    street = models.CharField(max_length=80, blank=True)
    kind = models.CharField("type", max_length=10, choices=Kind, default=Kind.HOUSE)
    status = models.CharField("occupancy", max_length=10, choices=Status, default=Status.OWNER)
    lot_area = models.DecimalField("lot area (sqm)", max_digits=9, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    monthly_dues = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)],
                                       help_text="Leave blank to use the association's rate.")
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["block", "lot"]
        constraints = [models.UniqueConstraint(fields=["org", "block", "lot"], name="one_unit_per_lot",
                                               violation_error_message="This block and lot is already on the list.")]

    def __str__(self):
        return f"Blk {self.block} Lot {self.lot}"


class UnitRecord(Tenant):
    unit = models.ForeignKey(Unit, on_delete=models.PROTECT, related_name="%(class)ss")

    class Meta(Tenant.Meta):
        abstract = True


class Resident(UnitRecord):
    class Kind(models.TextChoices):
        OWNER = "owner", "Owner"
        TENANT = "tenant", "Tenant"
        HOUSEHOLD = "household", "Household member"

    name = models.CharField(max_length=120)
    kind = models.CharField("type", max_length=10, choices=Kind, default=Kind.OWNER)
    relationship = models.CharField(max_length=60, blank=True, help_text="For household members, such as spouse or child.")
    email = models.EmailField(blank=True)
    phone = models.CharField("mobile number", max_length=30, blank=True)
    moved_in = models.DateField(null=True, blank=True)
    moved_out = models.DateField(null=True, blank=True)
    contract_start = models.DateField(null=True, blank=True)
    contract_end = models.DateField(null=True, blank=True)
    contract = upload("lease or title")
    is_current = models.BooleanField("lives here or owns it now", default=True, help_text="Untick when they move out. This also ends their portal access to the unit.")
    user = models.ForeignKey(User, null=True, blank=True, editable=False, on_delete=models.SET_NULL, related_name="residents")

    class Meta(UnitRecord.Meta):
        ordering = ["unit__block", "unit__lot", "name"]

    def __str__(self):
        return self.name


class Charge(UnitRecord):
    class Kind(models.TextChoices):
        DUES = "dues", "Monthly dues"
        PENALTY = "penalty", "Penalty"
        FINE = "fine", "Violation fine"
        OPENING = "opening", "Opening balance"
        OTHER = "other", "Other charge"
        ADJUSTMENT = "adjustment", "Adjustment"

    kind = models.CharField("type", max_length=10, choices=Kind, default=Kind.OTHER)
    description = models.CharField(max_length=160)
    amount = money("amount", positive=False, help_text="Use a negative adjustment to correct a mistake.")
    date = models.DateField(default=today)
    due_date = models.DateField(default=today)
    period = models.DateField(null=True, blank=True, editable=False)

    class Meta(UnitRecord.Meta):
        ordering = ["-date", "-id"]
        # Billing the same month twice is impossible, whoever triggers it.
        constraints = [models.UniqueConstraint(fields=["unit", "kind", "period"], condition=models.Q(period__isnull=False), name="one_charge_per_period")]

    def __str__(self):
        return self.description

    def clean(self):
        if self.amount is not None and (self.amount == 0 or (self.amount < 0 and self.kind != self.Kind.ADJUSTMENT)):
            raise ValidationError({"amount": "Enter an amount above zero. Only adjustments can be negative."})


class Remittance(Tenant):
    """Cash a cashier, collector or guard handed over. created_by is whoever received it."""

    member = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="remittances")
    amount = money("amount")
    items = models.PositiveIntegerField()


class Payment(UnitRecord):
    class Status(models.TextChoices):
        PENDING = "pending", "For checking"
        VERIFIED = "verified", "Verified"
        REJECTED = "rejected", "Rejected"

    class Method(models.TextChoices):
        CASH = "cash", "Cash"
        GCASH = "gcash", "GCash"
        MAYA = "maya", "Maya"
        BANK = "bank", "Bank transfer"
        CHECK = "check", "Check"

    amount = money("amount")
    date = models.DateField("date paid", default=today)
    method = models.CharField("paid through", max_length=10, choices=Method, default=Method.GCASH)
    reference = models.CharField("reference number", max_length=80, blank=True)
    proof = upload("receipt or screenshot")
    or_number = models.CharField("official receipt no.", max_length=40, blank=True)
    status = models.CharField(max_length=10, choices=Status, default=Status.PENDING)
    notes = models.TextField(blank=True)
    # Set when a cashier or collector took the money, so their cash can be accounted for.
    source = models.CharField(max_length=6, choices=[("office", "At the office"), ("field", "House to house")], blank=True, editable=False)
    remittance = models.ForeignKey(Remittance, null=True, editable=False, on_delete=models.SET_NULL, related_name="payments")
    receipt_no = models.PositiveIntegerField("portal receipt no.", null=True, editable=False)

    class Meta(UnitRecord.Meta):
        ordering = ["-date", "-id"]
        constraints = [models.UniqueConstraint(fields=["org", "receipt_no"], name="one_payment_per_receipt")]

    def save(self, *args, **kwargs):
        with transaction.atomic():
            if self.source and self.receipt_no is None:
                # Each association counts its own receipts. The lock keeps two cashiers from getting the same number.
                Org.objects.select_for_update(no_key=True).get(pk=self.org_id)
                self.receipt_no = (Payment.objects.filter(org_id=self.org_id).aggregate(n=models.Max("receipt_no"))["n"] or 0) + 1
            super().save(*args, **kwargs)

    def __str__(self):
        return f"₱{self.amount:,.2f} from {self.unit}"


class Visit(UnitRecord):
    """A collector's stop at a house that didn't end in a payment."""

    class Outcome(models.TextChoices):
        AWAY = "away", "Nobody home"
        PROMISED = "promised", "Promised to pay"
        REFUSED = "refused", "Won't pay for now"

    outcome = models.CharField("what happened", max_length=10, choices=Outcome, default=Outcome.AWAY)
    promised = models.DateField("promised date", null=True, blank=True)
    notes = models.CharField(max_length=200, blank=True)

    def clean(self):
        if self.outcome == self.Outcome.PROMISED and not self.promised:
            raise ValidationError({"promised": "Enter the date they promised to pay."})


class Expense(Tenant):
    class Category(models.TextChoices):
        SECURITY = "security", "Security"
        UTILITIES = "utilities", "Utilities"
        MAINTENANCE = "maintenance", "Repairs and maintenance"
        SALARIES = "salaries", "Salaries"
        GARBAGE = "garbage", "Garbage collection"
        ADMIN = "admin", "Office and admin"
        EVENTS = "events", "Events"
        OTHER = "other", "Other"

    date = models.DateField(default=today)
    category = models.CharField(max_length=12, choices=Category)
    payee = models.CharField("paid to", max_length=120)
    description = models.CharField(max_length=200, blank=True)
    amount = money("amount")
    reference = models.CharField("voucher or receipt no.", max_length=80, blank=True)
    receipt = upload("receipt")

    class Meta(Tenant.Meta):
        ordering = ["-date", "-id"]

    def __str__(self):
        return f"₱{self.amount:,.2f} to {self.payee}"


class Vehicle(UnitRecord):
    class Kind(models.TextChoices):
        CAR = "car", "Car"
        MOTORCYCLE = "motorcycle", "Motorcycle"
        VAN = "van", "Van or truck"
        EBIKE = "ebike", "E-bike"

    class Status(models.TextChoices):
        PENDING = "pending", "For approval"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    resident = models.ForeignKey(Resident, null=True, blank=True, on_delete=models.SET_NULL, related_name="vehicles", verbose_name="used by",
                                 help_text="The person in this unit who drives it.")
    plate = models.CharField("plate number", max_length=20)
    kind = models.CharField("type", max_length=12, choices=Kind, default=Kind.CAR)
    make = models.CharField("make and model", max_length=80)
    color = models.CharField(max_length=30, blank=True)
    registration = upload("OR/CR")
    sticker = models.CharField("sticker number", max_length=30, blank=True)
    status = models.CharField(max_length=10, choices=Status, default=Status.PENDING)

    class Meta(UnitRecord.Meta):
        constraints = [models.UniqueConstraint(fields=["org", "plate"], name="one_vehicle_per_plate", violation_error_message="This plate number is already registered.")]

    def __str__(self):
        return self.plate

    def clean(self):
        self.plate = self.plate.upper().replace(" ", "").replace("-", "")
        if self.resident_id and self.unit_id and self.resident.unit_id != self.unit_id:
            raise ValidationError({"resident": f"{self.resident} belongs to {self.resident.unit}. Pick someone from this unit."})


class Complaint(UnitRecord):
    class Category(models.TextChoices):
        NOISE = "noise", "Noise"
        PARKING = "parking", "Parking"
        SECURITY = "security", "Security"
        UTILITIES = "utilities", "Water, power or lights"
        CLEANLINESS = "cleanliness", "Garbage and cleanliness"
        OTHER = "other", "Other"

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        WORKING = "working", "In progress"
        RESOLVED = "resolved", "Resolved"

    subject = models.CharField(max_length=140)
    category = models.CharField(max_length=12, choices=Category, default=Category.OTHER)
    details = models.TextField()
    attachment = upload("photo or file")
    status = models.CharField(max_length=10, choices=Status, default=Status.OPEN)
    response = models.TextField("association's reply", blank=True)

    def __str__(self):
        return self.subject


class Violation(UnitRecord):
    class Status(models.TextChoices):
        NOTICE = "notice", "Notice sent"
        SECOND = "second", "Second notice"
        RESOLVED = "resolved", "Resolved"

    date = models.DateField(default=today)
    rule = models.CharField("rule broken", max_length=160)
    details = models.TextField(blank=True)
    photo = upload("photo")
    fine = models.DecimalField(max_digits=10, decimal_places=2, default=0, validators=[MinValueValidator(0)], help_text="Added to the unit's account when you save.")
    status = models.CharField(max_length=10, choices=Status, default=Status.NOTICE)
    resolution = models.TextField(blank=True)

    def __str__(self):
        return self.rule


class Bond(UnitRecord):
    class Status(models.TextChoices):
        POSTED = "posted", "Bond posted"
        ONGOING = "ongoing", "Construction ongoing"
        INSPECTION = "inspection", "For inspection"
        REFUNDED = "refunded", "Refunded"
        FORFEITED = "forfeited", "Forfeited"

    project = models.CharField(max_length=140)
    contractor = models.CharField(max_length=120, blank=True)
    amount = money("bond amount")
    date_posted = models.DateField(default=today)
    target_end = models.DateField("target completion", null=True, blank=True)
    permit = upload("permit or plans")
    status = models.CharField(max_length=12, choices=Status, default=Status.POSTED)
    notes = models.TextField("inspection notes", blank=True)

    def __str__(self):
        return self.project


class Amenity(Tenant):
    name = models.CharField(max_length=80)
    description = models.TextField(blank=True)
    rules = models.TextField(blank=True)
    fee = models.DecimalField("fee per booking", max_digits=10, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    opens = models.TimeField(default="08:00")
    closes = models.TimeField(default="20:00")

    class Meta(Tenant.Meta):
        ordering = ["name"]

    def __str__(self):
        return self.name


class Booking(UnitRecord):
    class Status(models.TextChoices):
        PENDING = "pending", "For approval"
        APPROVED = "approved", "Approved"
        DECLINED = "declined", "Declined"
        CANCELLED = "cancelled", "Cancelled"

    amenity = models.ForeignKey(Amenity, on_delete=models.PROTECT, related_name="bookings")
    date = models.DateField()
    start = models.TimeField("from")
    end = models.TimeField("until")
    purpose = models.CharField(max_length=140, blank=True)
    status = models.CharField(max_length=10, choices=Status, default=Status.PENDING)

    class Meta(UnitRecord.Meta):
        ordering = ["-date", "start"]

    def __str__(self):
        return f"{self.amenity} on {self.date:%b %-d}"

    def clean(self):
        if self.status in (self.Status.DECLINED, self.Status.CANCELLED) or not (self.amenity_id and self.date and self.start and self.end):
            return
        if self.end <= self.start:
            raise ValidationError({"end": "End time must be after the start time."})
        if not self.pk and self.date < today():
            raise ValidationError({"date": "Pick today or a later date."})
        if self.start < self.amenity.opens or self.end > self.amenity.closes:
            raise ValidationError(f"{self.amenity} is open from {self.amenity.opens:%-I:%M %p} to {self.amenity.closes:%-I:%M %p}.")
        clash = Booking.objects.filter(
            amenity_id=self.amenity_id, date=self.date, start__lt=self.end, end__gt=self.start, status__in=["pending", "approved"]
        ).exclude(pk=self.pk).first()
        if clash:
            raise ValidationError(f"Already booked from {clash.start:%-I:%M %p} to {clash.end:%-I:%M %p}. Pick another time.")


class VisitorType(Tenant):
    DEFAULTS = ["Guest", "Delivery rider", "Ride or taxi", "Contractor or worker", "Service or repair"]

    name = models.CharField(max_length=60)
    fee = models.DecimalField("entry fee", max_digits=8, decimal_places=2, default=0, validators=[MinValueValidator(0)],
                              help_text="The guard collects this when they let the visitor in. Use 0 for no fee.")

    class Meta(Tenant.Meta):
        ordering = ["id"]

    def __str__(self):
        return f"{self.name} (₱{self.fee:,.2f} entry fee)" if self.fee else self.name

    @classmethod
    def seed(cls, org):
        cls.objects.bulk_create(cls(org=org, name=n) for n in cls.DEFAULTS)


class GatePass(UnitRecord):
    class Status(models.TextChoices):
        EXPECTED = "expected", "Expected"
        INSIDE = "inside", "Inside"
        LEFT = "left", "Left"
        CANCELLED = "cancelled", "Cancelled"

    type = models.ForeignKey(VisitorType, null=True, blank=True, on_delete=models.PROTECT, verbose_name="visitor type")
    visitor = models.CharField("visitor name", max_length=120)
    purpose = models.CharField(max_length=140, blank=True, help_text="Such as delivery, family visit or repair.")
    plate = models.CharField("plate number", max_length=20, blank=True)
    date = models.DateField("date of visit", default=today)
    code = models.CharField(max_length=12, unique=True, default=pass_code, editable=False)
    status = models.CharField(max_length=10, choices=Status, default=Status.EXPECTED, editable=False)
    time_in = models.DateTimeField(null=True, editable=False)
    time_out = models.DateTimeField(null=True, editable=False)
    fee = models.DecimalField("entry fee paid", max_digits=8, decimal_places=2, default=0, editable=False)
    fee_by = models.ForeignKey(User, null=True, editable=False, on_delete=models.SET_NULL, related_name="+")
    remittance = models.ForeignKey(Remittance, null=True, editable=False, on_delete=models.SET_NULL, related_name="passes")

    class Meta(UnitRecord.Meta):
        ordering = ["-date", "-id"]

    def __str__(self):
        return self.visitor


class Announcement(Tenant):
    title = models.CharField(max_length=140)
    body = models.TextField("message")
    pinned = models.BooleanField("keep at the top", default=False)
    send_sms = models.BooleanField("also send by SMS", default=False)

    class Meta(Tenant.Meta):
        ordering = ["-pinned", "-id"]

    def __str__(self):
        return self.title


class Document(Tenant):
    class Kind(models.TextChoices):
        MINUTES = "minutes", "Minutes of meeting"
        RESOLUTION = "resolution", "Resolution"
        BYLAWS = "bylaws", "By-laws and rules"
        FINANCIAL = "financial", "Financial report"
        FORM = "form", "Form"

    title = models.CharField(max_length=160)
    kind = models.CharField("type", max_length=12, choices=Kind)
    date = models.DateField(default=today)
    summary = models.TextField(blank=True)
    file = upload("file")
    public = models.BooleanField("visible to homeowners", default=True)

    class Meta(Tenant.Meta):
        ordering = ["-date", "-id"]

    def __str__(self):
        return self.title


class BoardMember(Tenant):
    name = models.CharField(max_length=120)
    position = models.CharField(max_length=80)
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    term_start = models.DateField(null=True, blank=True)
    term_end = models.DateField(null=True, blank=True)

    class Meta(Tenant.Meta):
        ordering = ["id"]

    def __str__(self):
        return self.name


class Poll(Tenant):
    question = models.CharField(max_length=200)
    details = models.TextField(blank=True)
    options = models.TextField(help_text="One choice per line. Choices can't change after you publish.")
    closes = models.DateField("last day to vote")

    def __str__(self):
        return self.question

    @property
    def choices(self):
        return list(dict.fromkeys(line.strip() for line in self.options.splitlines() if line.strip()))

    @property
    def is_open(self):
        return self.closes >= today()

    def clean(self):
        if self.options and len(self.choices) < 2:
            raise ValidationError({"options": "Add at least two different choices."})
        if any(len(c) > 200 for c in self.choices):
            raise ValidationError({"options": "Keep each choice under 200 characters."})


class Vote(UnitRecord):
    poll = models.ForeignKey(Poll, on_delete=models.PROTECT, related_name="votes")
    choice = models.CharField(max_length=200)

    class Meta(UnitRecord.Meta):
        constraints = [models.UniqueConstraint(fields=["poll", "unit"], name="one_vote_per_unit")]


class WorkOrder(Tenant):
    class Status(models.TextChoices):
        TODO = "todo", "To do"
        WORKING = "working", "In progress"
        DONE = "done", "Done"

    title = models.CharField("job", max_length=140)
    location = models.CharField(max_length=120, blank=True)
    details = models.TextField(blank=True)
    assigned_to = models.CharField(max_length=120, blank=True)
    due = models.DateField("target date", null=True, blank=True)
    cost = models.DecimalField("estimated cost", max_digits=10, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    photo = upload("photo")
    status = models.CharField(max_length=10, choices=Status, default=Status.TODO)

    def __str__(self):
        return self.title


class Incident(Tenant):
    class Kind(models.TextChoices):
        DISTURBANCE = "disturbance", "Disturbance"
        THEFT = "theft", "Theft or loss"
        ACCIDENT = "accident", "Accident"
        DAMAGE = "damage", "Damage"
        PATROL = "patrol", "Patrol note"
        OTHER = "other", "Other"

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        RESOLVED = "resolved", "Closed"

    title = models.CharField("what happened", max_length=140)
    kind = models.CharField("type", max_length=12, choices=Kind, default=Kind.OTHER)
    date = models.DateField(default=today)
    time = models.TimeField(null=True, blank=True)
    location = models.CharField(max_length=120, blank=True)
    people = models.CharField("people involved", max_length=200, blank=True)
    details = models.TextField()
    photo = upload("photo")
    status = models.CharField(max_length=10, choices=Status, default=Status.OPEN)
    action = models.TextField("action taken", blank=True)

    class Meta(Tenant.Meta):
        ordering = ["-date", "-id"]

    def __str__(self):
        return self.title


class Event(Tenant):
    title = models.CharField(max_length=140)
    date = models.DateField()
    start = models.TimeField("starts", null=True, blank=True)
    place = models.CharField(max_length=120, blank=True)
    details = models.TextField(blank=True)

    class Meta(Tenant.Meta):
        ordering = ["-date", "start"]

    def __str__(self):
        return self.title


class Contact(Tenant):
    name = models.CharField(max_length=120)
    service = models.CharField(max_length=80, help_text="Such as barangay, police, hospital or electrician.")
    phone = models.CharField(max_length=60)
    notes = models.CharField(max_length=200, blank=True)

    class Meta(Tenant.Meta):
        ordering = ["service", "name"]

    def __str__(self):
        return self.name


class Asset(Tenant):
    class Status(models.TextChoices):
        ACTIVE = "active", "In use"
        REPAIR = "repair", "For repair"
        GONE = "gone", "Disposed or lost"

    name = models.CharField("item", max_length=120)
    quantity = models.PositiveIntegerField(default=1)
    location = models.CharField(max_length=120, blank=True)
    keeper = models.CharField("kept by", max_length=120, blank=True)
    bought = models.DateField("date bought", null=True, blank=True)
    cost = models.DecimalField(max_digits=12, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    status = models.CharField(max_length=10, choices=Status, default=Status.ACTIVE)
    notes = models.TextField(blank=True)

    class Meta(Tenant.Meta):
        ordering = ["name"]

    def __str__(self):
        return self.name


class Notification(models.Model):
    """In-app message and outbox in one. The worker sends whatever is queued."""

    class State(models.TextChoices):
        NONE = "", "Not needed"
        QUEUED = "queued", "Queued"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"

    org = models.ForeignKey(Org, on_delete=models.CASCADE)
    user = models.ForeignKey(User, null=True, on_delete=models.CASCADE, related_name="notifications")
    title = models.CharField(max_length=200)
    body = models.TextField(blank=True)
    path = models.CharField(max_length=200, default="/")
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=30, blank=True)
    email_state = models.CharField(max_length=6, choices=State, default="", blank=True, db_index=True)
    sms_state = models.CharField(max_length=6, choices=State, default="", blank=True, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    retry_at = models.DateTimeField(default=timezone.now)
    read_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class AuditLog(models.Model):
    org = models.ForeignKey(Org, on_delete=models.CASCADE)
    user = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=300)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class DemoRequest(models.Model):
    """From the landing page. Belongs to the platform owner, not to any association."""

    association = models.CharField("association or subdivision", max_length=120)
    name = models.CharField("your name", max_length=120)
    email = models.EmailField()
    phone = models.CharField("mobile number", max_length=30, blank=True)
    units = models.PositiveIntegerField("number of units", null=True, blank=True)
    preferred_date = models.DateField(null=True, blank=True)
    message = models.TextField("anything we should know", blank=True, max_length=2000)
    done = models.BooleanField(default=False)
    created_at = models.DateTimeField("received", auto_now_add=True)

    class Meta:
        ordering = ["done", "-id"]

    def __str__(self):
        return f"{self.association} ({self.name})"

    def clean(self):
        if not self.pk and self.preferred_date and self.preferred_date < today():
            raise ValidationError({"preferred_date": "Pick today or a later date."})


class JobStatus(models.Model):
    """Last successful run of each background job, kept out of the cache so it can't be evicted."""

    name = models.CharField(max_length=40, primary_key=True)
    at = models.DateTimeField()


class Throttle(models.Model):
    """Atomic rate-limit counter, safe across concurrent threads and workers."""

    key = models.CharField(max_length=240, primary_key=True)
    count = models.PositiveIntegerField(default=0)
    reset_at = models.DateTimeField(db_index=True)

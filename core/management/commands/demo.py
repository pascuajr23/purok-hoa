from datetime import date, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from core import billing
from core import models as m

PASSWORD = "demo-village-2026"
PEOPLE = ["Reyes", "Santos", "Cruz", "Bautista", "Ocampo", "Garcia", "Mendoza", "Torres", "Castillo", "Flores", "Villanueva", "Ramos",
          "Aquino", "Navarro", "Salazar", "Mercado", "Dizon", "Lim", "Tan", "Soriano", "Pascual", "Valdez", "Aguilar", "Manalo"]


class Command(BaseCommand):
    help = "Creates a sample association at demo.<domain>. Accounts: admin@, cashier@, collector@, guard@ and owner@example.com. Development only."

    @transaction.atomic
    def handle(self, **kw):
        if not settings.DEBUG:
            raise CommandError("The demo uses a known password, so it only runs with DEBUG=1.")
        if m.Org.objects.filter(slug="demo").exists():
            raise CommandError("The demo association already exists.")
        now = timezone.localdate()
        org = m.Org.objects.create(name="Sampaguita Village HOA", slug="demo", default_dues=500, penalty_rate=2, status="active", share_finances=True,
                                   payment_instructions="GCash 0900 000 0000 (sample number)\nor pay at the clubhouse office.")
        m.VisitorType.seed(org)
        m.VisitorType.objects.filter(org=org, name="Delivery rider").update(fee=20)
        users = {}
        for role, name in (("admin", "Liza Manalo"), ("cashier", "Joy Santos"), ("collector", "Noel Dizon"), ("guard", "Ramon Cruz"), ("resident", "Ana Reyes")):
            email = {"resident": "owner"}.get(role, role) + "@example.com"
            users[role] = m.User(org=org, email=email, first_name=name, role=role)
            users[role].set_password(PASSWORD)
            users[role].save()
        units = []
        for i, name in enumerate(PEOPLE):
            u = m.Unit.objects.create(org=org, block=str(i // 8 + 1), lot=str(i % 8 + 1), lot_area=100 + i * 5, street=["Sampaguita St.", "Narra St.", "Ilang-Ilang St."][i // 8])
            head = m.Resident.objects.create(org=org, unit=u, name="Ana Reyes" if i == 0 else f"{name} family", email="owner@example.com" if i == 0 else "",
                                      phone="09000000000", user=users["resident"] if i == 0 else None)
            if i % 3 == 0:
                m.Resident.objects.create(org=org, unit=u, name=f"Mia {name}", kind="household", relationship="Daughter")
            if i % 4 != 3:
                m.Vehicle.objects.create(org=org, unit=u, resident=head if i % 5 else None, plate=f"NGA{1000 + i * 37}", make=["Toyota Vios", "Honda Click", "Mitsubishi L300"][i % 3],
                                         kind=["car", "motorcycle", "van"][i % 3], status="approved")
            units.append(u)
        for back in range(4, -1, -1):
            y, mo = divmod(now.year * 12 + now.month - 1 - back, 12)
            period = date(y, mo + 1, 1)
            billing.generate_dues(org, period)
            for i, u in enumerate(units):
                paid_on = period + timedelta(days=9)
                if i % 6 < 5 - (back == 0) * 2 and not (i % 7 == 3 and back < 3) and paid_on <= now:
                    m.Payment.objects.create(org=org, unit=u, amount=Decimal(500), date=paid_on, status="verified", method=["gcash", "cash", "bank"][i % 3], reference=f"SAMPLE-{back}{i:02}")
            m.Expense.objects.create(org=org, date=period, category="security", payee="Guard agency", amount=5200)
            m.Expense.objects.create(org=org, date=period, category="utilities", payee="Electric company", description="Streetlights", amount=1850)
        billing.apply_penalties(org)
        base = {"org": org, "unit": units[0], "created_by": users["resident"]}
        m.Payment.objects.create(**base, amount=500, method="gcash", reference="SAMPLE-NEW")
        m.Vehicle.objects.create(**base, plate="ABC1234", make="Toyota Vios", color="White", status="approved", sticker="0012")
        m.Vehicle.objects.create(**base, plate="123XYZ", kind="motorcycle", make="Honda Click")
        m.Complaint.objects.create(**base, subject="Streetlight out near the court", category="utilities", details="Dark since Tuesday night.")
        m.GatePass.objects.create(**base, visitor="Carlo Santos", purpose="Aircon repair", plate="NDA4567")
        court = m.Amenity.objects.create(org=org, name="Covered court", description="Basketball and volleyball", rules="Rubber shoes only. Lights off by 9 PM.", closes="21:00")
        m.Amenity.objects.create(org=org, name="Clubhouse", fee=1500, rules="Clean up after your event.")
        m.Booking.objects.create(**base, amenity=court, date=now + timedelta(days=3), start="17:00", end="19:00", purpose="Birthday game")
        m.Announcement.objects.create(org=org, title="Water interruption on Saturday", body="Expect no water from 9 AM to 3 PM while the main valve is replaced. Please store enough for the day.", pinned=True)
        poll = m.Poll.objects.create(org=org, question="How should we use the garden fund?", options="More streetlights\nPlayground repair\nCCTV at Gate 2", closes=now + timedelta(days=14))
        for i, u in enumerate(units[1:12]):
            m.Vote.objects.create(org=org, poll=poll, unit=u, choice=poll.choices[[0, 0, 2, 1][i % 4]])
        m.Document.objects.create(org=org, title="Annual general assembly", kind="minutes", summary="Approved the budget and the garden fund.")
        m.Event.objects.create(org=org, title="General assembly", date=now + timedelta(days=20), start="09:00", place="Clubhouse")
        m.Contact.objects.create(org=org, name="Barangay hall", service="Barangay", phone="000 0000 (sample)")
        m.Incident.objects.create(org=org, title="Gate 2 lock is stuck", kind="patrol", location="Gate 2", details="Noted at 2 AM. Needs oil or a new padlock.", created_by=users["guard"])
        m.BoardMember.objects.create(org=org, name="Liza Manalo", position="President")
        m.Bond.objects.create(org=org, unit=units[9], project="Second floor extension", contractor="Local builder", amount=20000, status="inspection")
        m.WorkOrder.objects.create(org=org, title="Repaint pedestrian lanes", location="Main gate", cost=3500)
        m.Notification.objects.update(email_state="")
        self.stdout.write(f"Sample association ready at {org.url}. Sign-in details are at the top of core/management/commands/demo.py.")

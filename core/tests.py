import re
import tempfile
import threading
import time
from datetime import date, timedelta
from decimal import Decimal as D
from unittest.mock import patch

from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection
from django.db.models import ForeignKey
from django.test import TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.utils import timezone

from . import billing, models
from .management.commands.worker import bill_all, warn_trials
from .modules import MODULES
from .models import Amenity, AuditLog, Remittance, Visit, VisitorType, Booking, Charge, Complaint, DemoRequest, Document, GatePass, JobStatus, Notification, Org, Payment, Poll, Resident, Unit, User, Vehicle, Violation, Vote
from .notify import deliver
from .views import import_rows

TODAY = timezone.localdate()


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(), ROOT_DOMAIN="localhost", PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.a, self.b = self.make("alpha"), self.make("bravo")

    def make(self, slug):
        org = Org.objects.create(name=slug.title(), slug=slug, default_dues=500, penalty_rate=2)
        out = {"org": org, "unit": Unit.objects.create(org=org, block="1", lot="1"), "other": Unit.objects.create(org=org, block="1", lot="2")}
        for role in ("admin", "officer", "cashier", "collector", "guard", "resident"):
            u = User(org=org, email=f"{role}@example.com", role=role)
            u.set_password("a-long-test-pass")
            u.save()
            out[role] = u
        out["person"] = Resident.objects.create(org=org, unit=out["unit"], name="Ana", email="resident@example.com", user=out["resident"])
        return out

    def go(self, user, path, data=None, org=None):
        self.client.logout()
        if user:
            self.client.force_login(user)
        host = f"{(org or user.org).slug}.localhost"
        return self.client.post(path, data, headers={"host": host}) if data is not None else self.client.get(path, headers={"host": host})


class Isolation(Base):
    def test_session_does_not_cross_associations(self):
        self.assertEqual(self.go(self.a["admin"], "/").status_code, 200)
        self.assertRedirects(self.go(self.a["admin"], "/", org=self.b["org"]), "/login/?next=/", fetch_redirect_response=False)

    def test_other_associations_rows_are_404(self):
        c = Complaint.objects.create(org=self.b["org"], unit=self.b["unit"], subject="Secret", details="x")
        for path in (f"/m/complaints/{c.pk}/", f"/m/complaints/{c.pk}/edit/", f"/m/units/{self.b['unit'].pk}/", f"/statement/{self.b['unit'].pk}/"):
            self.assertEqual(self.go(self.a["admin"], path).status_code, 404, path)
        self.assertEqual(self.go(self.a["admin"], f"/m/complaints/{c.pk}/delete/", {}).status_code, 404)
        self.assertNotContains(self.go(self.a["admin"], "/m/complaints/"), "Secret")

    def test_cannot_attach_to_another_associations_unit(self):
        res = self.go(self.a["officer"], "/m/charges/new/", {"unit": self.b["unit"].pk, "kind": "other", "description": "x", "amount": "5", "date": TODAY, "due_date": TODAY})
        self.assertEqual(res.status_code, 200)
        self.assertFalse(Charge.objects.exists())

    def test_every_page_loads_for_each_role_and_stays_closed_to_others(self):
        for role in ("admin", "officer", "cashier", "collector", "guard", "resident"):
            user = self.a[role]
            for key, mod in MODULES.items():
                self.assertEqual(self.go(user, f"/m/{key}/").status_code, 200 if mod.can(user, "read") else 404, (role, key))
                self.assertEqual(self.go(user, f"/m/{key}/new/").status_code, 200 if mod.can(user, "create") else 404, (role, key))
        for path in ("/delinquencies/", "/activity/", "/import/", "/reports/", "/team/", "/team/new/", "/settings/", "/gate/", "/links/", "/collect/", "/route/", "/cash/"):
            self.assertEqual(self.go(self.a["admin"], path).status_code, 200, path)
            for role in ("cashier", "collector", "guard", "resident"):
                own = (role, path) in {("cashier", "/collect/"), ("collector", "/route/"), ("guard", "/gate/")}
                self.assertEqual(self.go(self.a[role], path).status_code, 200 if own else 404, (role, path))
        self.assertEqual(self.go(self.a["officer"], "/team/").status_code, 404)


class ResidentAccess(Base):
    def test_only_own_unit(self):
        self.assertEqual(self.go(self.a["resident"], f"/statement/{self.a['unit'].pk}/").status_code, 200)
        self.assertEqual(self.go(self.a["resident"], f"/statement/{self.a['other'].pk}/").status_code, 404)

    def test_moving_out_ends_access(self):
        Resident.objects.update(is_current=False)
        self.assertEqual(self.go(self.a["resident"], "/").status_code, 403)
        self.assertEqual(self.go(self.a["resident"], "/m/documents/").status_code, 403)

    def test_cannot_verify_own_payment(self):
        self.go(self.a["resident"], "/m/payments/new/", {"unit": self.a["unit"].pk, "amount": "500", "date": TODAY, "method": "gcash", "status": "verified"})
        p = Payment.objects.get()
        self.assertEqual(p.status, "pending")
        self.assertEqual(self.go(self.a["resident"], f"/m/payments/{p.pk}/edit/", {"status": "verified"}).status_code, 404)

    def test_private_document_and_upload_checks(self):
        doc = Document.objects.create(org=self.a["org"], title="Draft", kind="minutes", public=False, file=SimpleUploadedFile("a.pdf", b"x"))
        self.assertEqual(self.go(self.a["resident"], f"/m/documents/{doc.pk}/file/file/").status_code, 404)
        self.assertIn("attachment", self.go(self.a["admin"], f"/m/documents/{doc.pk}/file/file/")["Content-Disposition"])
        self.assertEqual(self.go(self.a["admin"], f"/m/documents/{doc.pk}/file/title/").status_code, 404)
        self.go(self.a["resident"], "/m/complaints/new/", {"unit": self.a["unit"].pk, "subject": "s", "category": "other", "details": "d", "attachment": SimpleUploadedFile("x.html", b"<script>")})
        self.assertFalse(Complaint.objects.exists())


class Money(Base):
    def test_month_is_billed_once(self):
        org = self.a["org"]
        self.assertEqual(billing.generate_dues(org, date(2026, 3, 9)), 2)
        self.assertEqual(billing.generate_dues(org, date(2026, 3, 20)), 0)
        self.assertEqual(billing.balances(org)[self.a["unit"].pk], D(500))

    def test_rates(self):
        org, u = self.a["org"], self.a["unit"]
        org.dues_per_sqm, u.lot_area = D("5.55"), D("120.5")
        self.assertEqual(billing.dues_for(org, u), D("668.78"))
        u.monthly_dues = D(0)
        self.assertEqual(billing.dues_for(org, u), D(0))

    def test_penalty_is_monthly_and_never_compounds(self):
        org, u = self.a["org"], self.a["unit"]
        self.a["other"].delete()
        billing.generate_dues(org, date(2026, 1, 1))
        self.assertEqual(billing.apply_penalties(org, date(2026, 1, 15)), 0)
        self.assertEqual(billing.apply_penalties(org, date(2026, 1, 16)), 1)
        self.assertEqual(billing.apply_penalties(org, date(2026, 1, 31)), 0)
        self.assertEqual(billing.apply_penalties(org, date(2026, 2, 10)), 0)
        self.assertEqual(billing.apply_penalties(org, date(2026, 2, 16)), 1)
        self.assertEqual(billing.balances(org)[u.pk], D(520))

    def test_billing_late_in_the_month_is_not_overdue_on_arrival(self):
        org = self.a["org"]
        billing.generate_dues(org, date(2026, 1, 22))
        self.assertEqual(billing.apply_penalties(org, date(2026, 1, 22)), 0)
        self.assertEqual(billing.apply_penalties(org, date(2026, 2, 16)), 2)

    def test_on_time_payment_awaiting_check_is_not_penalised(self):
        org, u = self.a["org"], self.a["unit"]
        self.a["other"].delete()
        billing.generate_dues(org, date(2026, 1, 1))
        p = Payment.objects.create(org=org, unit=u, amount=500, date=date(2026, 1, 10))
        self.assertEqual(billing.apply_penalties(org, date(2026, 1, 16)), 0)
        p.status = "rejected"
        p.save()
        self.assertEqual(billing.apply_penalties(org, date(2026, 1, 17)), 1)

    def test_payments_cover_oldest_first_and_pending_does_not_count(self):
        org, u = self.a["org"], self.a["unit"]
        for days, amount in ((100, 300), (40, 200), (-5, 100)):
            Charge.objects.create(org=org, unit=u, amount=amount, description="x", due_date=TODAY - timedelta(days=days))
        Charge.objects.create(org=org, unit=u, amount=-50, kind="adjustment", description="fix")
        Payment.objects.create(org=org, unit=u, amount=300, status="verified")
        Payment.objects.create(org=org, unit=u, amount=999)
        row = billing.aging(org)[0]
        self.assertEqual((row["over"], row["d60"], row["current"], row["overdue"]), (0, 150, 100, 150))
        self.assertEqual(billing.statement(u)[1], D(250))

    def test_fine_is_charged_once(self):
        res = self.go(self.a["officer"], "/m/violations/new/", {"unit": self.a["unit"].pk, "date": TODAY, "rule": "Parking", "fine": "200", "status": "notice"})
        self.assertEqual(res.status_code, 302)
        self.go(self.a["officer"], f"/m/violations/{Violation.objects.get().pk}/edit/", {"status": "resolved"})
        self.assertEqual(Charge.objects.get().amount, 200)

    def test_import_is_all_or_nothing(self):
        org, user = self.a["org"], self.a["admin"]
        head = "Block,Lot,Owner Name,Email,Opening Balance\n"
        added, errors = import_rows(org, user, head + "7,1,Ben,ben@example.com,\"1,500\"\n7,1,Dup,,\n8,1,Cy,bad,\n9,1,Di,,abc\n")
        self.assertEqual((added, len(errors)), (0, 3))
        self.assertFalse(Unit.objects.filter(block="7").exists())
        self.assertEqual(import_rows(org, user, head + "7,1,Ben,ben@example.com,\"1,500\"\n"), (1, []))
        self.assertEqual(billing.balances(org)[Unit.objects.get(block="7").pk], 1500)

    def test_export_neutralises_formulas(self):
        Resident.objects.create(org=self.a["org"], unit=self.a["unit"], name="=HYPERLINK(1)")
        self.assertContains(self.go(self.a["admin"], "/m/residents/?export=1"), "'=HYPERLINK(1)")


class Community(Base):
    def book(self, start, end):
        return self.go(self.a["resident"], "/m/bookings/new/", {"amenity": self.court.pk, "unit": self.a["unit"].pk, "date": TODAY + timedelta(days=1), "start": start, "end": end})

    def test_no_double_booking(self):
        self.court = Amenity.objects.create(org=self.a["org"], name="Court")
        for times, count in ((("10:00", "12:00"), 1), (("11:00", "13:00"), 1), (("12:00", "13:00"), 2), (("06:00", "07:00"), 2)):
            self.book(*times)
            self.assertEqual(Booking.objects.count(), count, times)

    def test_one_vote_per_unit_owners_only(self):
        poll = Poll.objects.create(org=self.a["org"], question="?", options="Yes\nNo", closes=TODAY)
        ballot = {"unit": self.a["unit"].pk, "choice": "Yes"}
        for _ in range(2):
            self.go(self.a["resident"], f"/polls/{poll.pk}/vote/", ballot)
        self.go(self.a["resident"], f"/polls/{poll.pk}/vote/", {"unit": self.a["other"].pk, "choice": "Yes"})
        self.assertEqual(Vote.objects.count(), 1)
        Vote.objects.all().delete()
        Resident.objects.update(kind="tenant")
        self.go(self.a["resident"], f"/polls/{poll.pk}/vote/", ballot)
        self.assertEqual(Vote.objects.count(), 0)
        self.assertContains(self.go(self.a["admin"], f"/m/polls/{poll.pk}/"), '["Yes", 0, 0]')

    def test_gate_pass_works_once_and_only_today(self):
        p = GatePass.objects.create(org=self.a["org"], unit=self.a["unit"], visitor="Carlo", created_by=self.a["resident"])
        later = GatePass.objects.create(org=self.a["org"], unit=self.a["unit"], visitor="Dan", date=TODAY + timedelta(days=1))
        self.assertContains(self.go(self.a["resident"], f"/m/passes/{p.pk}/"), "\\u003Csvg")
        for move, status in (("in", "inside"), ("out", "left"), ("in", "left")):
            self.go(self.a["guard"], f"/gate/{p.code}/", {"move": move})
            p.refresh_from_db()
            self.assertEqual(p.status, status)
        self.go(self.a["guard"], f"/gate/{later.code}/", {"move": "in"})
        later.refresh_from_db()
        self.assertEqual(later.status, "expected")
        self.assertEqual(self.go(self.b["guard"], f"/gate/{p.code}/").status_code, 404)

    def test_duplicate_plate_shows_a_message(self):
        Vehicle.objects.create(org=self.a["org"], unit=self.a["other"], plate="ABC1234", make="x")
        res = self.go(self.a["resident"], "/m/vehicles/new/", {"unit": self.a["unit"].pk, "plate": "abc 1234", "kind": "car", "make": "Vios"})
        self.assertContains(res, "already registered")

    def test_announcement_reaches_people_and_failures_retry(self):
        self.go(self.a["officer"], "/m/announcements/new/", {"title": "Water", "body": "Off"})
        n = Notification.objects.get()
        self.assertEqual((n.user, n.email_state, n.sms_state), (self.a["resident"], "queued", ""))
        with patch("core.notify.send_mail", side_effect=OSError), self.assertLogs("core.notify", "ERROR"):
            deliver()
            deliver()  # not due for a retry yet
            n.refresh_from_db()
            self.assertEqual((n.attempts, n.email_state), (1, "queued"))
            for _ in range(5):
                Notification.objects.update(retry_at=timezone.now())
                deliver()
        n.refresh_from_db()
        self.assertEqual(n.email_state, "failed")
        Notification.objects.update(email_state="queued", attempts=0, retry_at=timezone.now())
        deliver()
        deliver()
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("http", mail.outbox[0].body)
        self.assertTrue(AuditLog.objects.filter(action__contains="Water").exists())


class Accounts(Base):
    def add_org(self, slug, user=None):
        self.client.force_login(user or User.objects.get_or_create(username="owner", is_staff=True, is_superuser=True)[0])
        data = {"name": "New Village", "slug": slug, "admin_name": "Lea", "admin_email": "new@example.com", "status": "trial", "trial_ends": TODAY}
        return self.client.post("/platform/orgs/new/", data, headers={"host": "localhost"})

    def test_owner_creates_association_and_its_admin_signs_in(self):
        self.assertEqual(self.add_org("new-village").status_code, 302)
        self.client.logout()
        path = re.search(r"/set-password/\S+", mail.outbox[0].body)[0]
        res = self.client.get(path, headers={"host": "new-village.localhost"})
        res = self.client.post(res["Location"], {"new_password1": "a-long-test-pass", "new_password2": "a-long-test-pass"}, headers={"host": "new-village.localhost"})
        self.assertEqual(res.status_code, 302)
        self.assertContains(self.client.get("/", headers={"host": "new-village.localhost"}), "Set your monthly dues")

    def test_nobody_else_can_create_an_association(self):
        self.assertEqual(self.client.get("/signup/", headers={"host": "localhost"}).status_code, 404)
        self.assertEqual(self.add_org("sneaky", self.a["admin"]).status_code, 302)  # sent to the owner sign-in
        for slug in ("www", "alpha", "a", "-x-", "a.b"):
            self.assertEqual(self.add_org(slug).status_code, 200, slug)
        self.assertEqual(Org.objects.count(), 2)

    def test_failed_invitation_can_be_resent_and_org_stays_editable(self):
        with patch("core.accounts.send_mail", side_effect=OSError):
            self.add_org("fresh")
        org = Org.objects.get(slug="fresh")
        self.assertEqual(VisitorType.objects.filter(org=org).count(), 5)
        path = f"/platform/accounts/{org.users.get().pk}/"
        self.client.post(path, {"what": "email"}, headers={"host": "localhost"})
        self.assertEqual(mail.outbox[0].to, ["new@example.com"])
        link = self.client.post(path, {"what": "link"}, headers={"host": "localhost", "X-Purok": "1"}).json()["props"]["secret"]
        self.assertIn("http://fresh.localhost:8000/set-password/" if "8000" in link else "https://fresh.localhost/set-password/", link)
        self.client.post(f"/platform/orgs/{org.pk}/", {"name": "Fresher", "slug": "fresh", "status": "active", "trial_ends": TODAY}, headers={"host": "localhost"})
        org.refresh_from_db()
        self.assertEqual((org.name, org.status), ("Fresher", "active"))
        self.assertTrue(AuditLog.objects.filter(org=org, action__contains="sign-in link").exists())

    def test_platform_is_only_for_its_owner(self):
        for path in ("", "orgs/new/", f"orgs/{self.a['org'].pk}/", "requests/", "accounts/", f"accounts/{self.a['admin'].pk}/"):
            for user in (None, self.a["admin"]):
                self.client.logout()
                if user:
                    self.client.force_login(user)
                for send in (self.client.get, self.client.post):
                    res = send(f"/platform/{path}", headers={"host": "localhost"})
                    self.assertTrue(res.status_code == 302 and res["Location"].startswith("/platform/login/"), path)
            self.assertEqual(self.go(self.a["admin"], f"/platform/{path}").status_code, 404)
        self.client.logout()
        creds = {"username": self.a["admin"].username, "password": "a-long-test-pass"}
        self.assertContains(self.client.post("/platform/login/", creds, headers={"host": "localhost"}), "match")

    def test_platform_owner_sets_a_password(self):
        owner = User.objects.create_superuser("owner", password="an-owner-pass-1")
        self.client.post("/platform/login/", {"username": "owner", "password": "an-owner-pass-1"}, headers={"host": "localhost"})
        for u in (self.a["cashier"], owner):
            res = self.client.post(f"/platform/accounts/{u.pk}/", {"what": "password", "new_password1": "kalabaw-9-river", "new_password2": "kalabaw-9-river"}, headers={"host": "localhost"})
            self.assertEqual(res.status_code, 302)
            u.refresh_from_db()
            self.assertTrue(u.check_password("kalabaw-9-river"))
        self.assertEqual(self.client.get("/platform/", headers={"host": "localhost"}).status_code, 200)

    def test_demo_request_is_saved_even_if_email_fails(self):
        def send(**extra):
            return self.client.post("/demo/", {"association": "Palm Village", "name": "Lea", "email": "lea@example.com", **extra}, headers={"host": "localhost"})
        self.assertEqual(send(preferred_date=TODAY - timedelta(days=1)).status_code, 200)
        self.assertEqual(send()["Location"], "/demo/thanks/")
        self.assertIn("Palm Village", mail.outbox[0].body)
        with patch("core.accounts.send_mail", side_effect=OSError), self.assertLogs("core.accounts", "ERROR"):
            self.assertEqual(send().status_code, 302)
        self.assertEqual(DemoRequest.objects.count(), 2)
        for _ in range(4):
            res = send()
        self.assertContains(res, "Too many requests")
        self.assertEqual(DemoRequest.objects.count(), 5)

    def test_password_link_is_tied_to_its_association(self):
        self.go(None, "/forgot/", {"email": "admin@example.com"}, org=self.a["org"])
        path = re.search(r"/set-password/\S+", mail.outbox[0].body)[0]
        self.assertEqual(self.go(None, path, org=self.b["org"]).status_code, 404)

    def test_login_throttle_and_safe_redirect(self):
        good = {"email": "admin@example.com", "password": "a-long-test-pass", "next": "https://evil.example"}
        self.assertEqual(self.go(None, "/login/", good, org=self.a["org"])["Location"], "/")
        for _ in range(10):
            self.go(None, "/login/", {**good, "password": "no"}, org=self.a["org"])
        self.assertContains(self.go(None, "/login/", good, org=self.a["org"]), "Too many tries")

    def test_invite_and_remove_access(self):
        r = Resident.objects.create(org=self.a["org"], unit=self.a["other"], name="Bo", email="bo@example.com")
        self.go(self.a["officer"], f"/residents/{r.pk}/invite/", {})
        r.refresh_from_db()
        self.assertEqual((r.user.role, r.user.has_usable_password()), ("resident", False))
        self.go(self.a["admin"], f"/team/{self.a['officer'].pk}/", {"what": "active"})
        self.assertEqual(self.go(self.a["officer"], "/").status_code, 302)

    def test_changing_a_residents_email_unlinks_the_old_account(self):
        data = {"unit": self.a["unit"].pk, "name": "New Owner", "kind": "owner", "is_current": "on"}
        path = f"/m/residents/{self.a['person'].pk}/edit/"
        self.go(self.a["officer"], path, {**data, "email": "Resident@example.com"})
        self.assertEqual(self.go(self.a["resident"], "/").status_code, 200)
        self.go(self.a["officer"], path, {**data, "email": "new@example.com"})
        self.assertEqual(self.go(self.a["resident"], "/").status_code, 403)

    def test_officer_can_return_to_homeowner(self):
        path = f"/team/{self.a['officer'].pk}/"
        self.go(self.a["admin"], path, {"what": "access", "role": "resident"})
        self.assertEqual(User.objects.get(pk=self.a["officer"].pk).role, "resident")
        self.assertEqual(self.go(self.a["admin"], path).status_code, 404)

    def test_trial_end_pauses_portal_and_unknown_is_404(self):
        Org.objects.filter(slug="alpha").update(trial_ends=TODAY - timedelta(days=1))
        self.assertContains(self.go(self.a["admin"], "/"), "paused", status_code=403)
        self.assertEqual(self.client.get("/", headers={"host": "nobody.localhost"}).status_code, 404)
        for domain, code in (("alpha.localhost", 200), ("nobody.localhost", 404), ("evil.com", 404)):
            self.assertEqual(self.client.get(f"/tls-check?domain={domain}", headers={"host": "web"}).status_code, code)


class Staff(Base):
    def bill(self, amount=500):
        return Charge.objects.create(org=self.a["org"], unit=self.a["unit"], amount=amount, description="Dues", kind="dues")

    def pay(self, who, **extra):
        return self.go(self.a[who], f"/collect/{self.a['unit'].pk}/", {"what": "pay", "amount": "300", "method": "cash", **extra})

    def balance(self):
        return billing.balances(self.a["org"])[self.a["unit"].pk]

    def test_cashier_takes_payments_and_nothing_else(self):
        self.bill()
        res = self.pay("cashier")
        p = Payment.objects.get()
        self.assertRedirects(res, f"/receipt/{p.pk}/", fetch_redirect_response=False)
        self.assertEqual((p.status, p.source, p.created_by, self.balance()), ("verified", "office", self.a["cashier"], D(200)))
        self.assertEqual(self.go(self.a["cashier"], f"/receipt/{p.pk}/").status_code, 200)
        self.assertEqual(self.go(self.a["resident"], f"/receipt/{p.pk}/").status_code, 200)
        self.assertEqual(self.go(self.a["collector"], f"/receipt/{p.pk}/").status_code, 404)
        self.assertEqual(self.go(self.b["admin"], f"/receipt/{p.pk}/").status_code, 404)
        self.assertEqual(self.go(self.a["cashier"], f"/m/payments/{p.pk}/edit/", {"status": "rejected"}).status_code, 404)
        self.assertEqual(self.go(self.a["cashier"], "/billing/run/", {}).status_code, 404)
        self.assertEqual(self.go(self.a["cashier"], f"/collect/{self.b['unit'].pk}/", {"what": "pay", "amount": "1", "method": "cash"}).status_code, 404)
        for who in ("guard", "resident"):
            self.assertEqual(self.pay(who).status_code, 404)
        self.assertEqual(Payment.objects.count(), 1)
        self.assertEqual(Notification.objects.get().user, self.a["resident"])

    def test_phone_payments_wait_for_the_treasurer(self):
        self.bill()
        self.assertEqual(self.pay("cashier", method="gcash").status_code, 200)
        self.assertFalse(Payment.objects.exists())
        self.pay("cashier", method="gcash", reference="123")
        self.assertEqual((Payment.objects.get().status, self.balance()), ("pending", D(500)))

    def test_a_payment_sent_twice_counts_once(self):
        self.client.force_login(self.a["cashier"])
        for _ in range(2):
            res = self.client.post(f"/collect/{self.a['unit'].pk}/", {"what": "pay", "amount": "300", "method": "cash"}, headers={"host": "alpha.localhost", "X-Once": "abcd-1234-efgh"})
            self.assertEqual(res["Location"], f"/receipt/{Payment.objects.get().pk}/")

    def test_a_changed_form_never_reuses_an_earlier_save(self):
        self.client.force_login(self.a["guard"])
        for name in ("Xavier", "Yolanda"):
            res = self.client.post("/gate/", {"unit": self.a["unit"].pk, "visitor": name}, headers={"host": "alpha.localhost", "X-Once": "abcd-1234-efgh"}, follow=True)
        self.assertEqual(GatePass.objects.get().visitor, "Xavier")
        self.assertContains(res, "earlier entry was already saved")
        self.assertNotContains(res, "Yolanda logged in")

    def test_paid_passes_stay_and_unit_notes_stay_private(self):
        p = GatePass.objects.create(org=self.a["org"], unit=self.a["unit"], visitor="X", fee=50, fee_by=self.a["guard"], status="left")
        self.go(self.a["admin"], f"/m/passes/{p.pk}/delete/", {})
        self.assertTrue(GatePass.objects.exists())
        Unit.objects.update(notes="gate code 99")
        User.objects.filter(pk=self.a["guard"].pk).update(access={"units": "read"})
        self.assertNotContains(self.go(User.objects.get(pk=self.a["guard"].pk), "/m/units/?export=1"), "gate code 99")
        self.assertContains(self.go(self.a["admin"], "/m/units/?export=1"), "gate code 99")

    def test_collector_route_and_visits(self):
        self.bill()
        path = f"/collect/{self.a['unit'].pk}/"
        self.assertContains(self.go(self.a["collector"], "/route/"), path)
        self.go(self.a["collector"], path, {"what": "visit", "outcome": "promised"})
        self.assertFalse(Visit.objects.exists())
        self.go(self.a["collector"], path, {"what": "visit", "outcome": "promised", "promised": TODAY})
        self.assertContains(self.go(self.a["collector"], "/route/"), "Promised")
        self.pay("collector", amount="500")
        self.assertEqual(Payment.objects.get().source, "field")
        self.assertNotContains(self.go(self.a["collector"], "/route/"), path)
        self.go(self.a["cashier"], path, {"what": "visit", "outcome": "away"})
        self.assertEqual(Visit.objects.count(), 1)

    def test_cash_is_handed_over_once_and_not_to_yourself(self):
        VisitorType.objects.create(org=self.a["org"], name="Rider", fee=20)
        self.pay("collector")
        self.pay("collector", method="gcash", reference="9")
        send = lambda who, amount, of="collector": self.go(self.a[who], "/cash/", {"member": self.a[of].pk, "amount": amount})
        send("officer", "299")
        self.assertEqual(send("cashier", "300").status_code, 404)
        self.assertFalse(Remittance.objects.exists())
        send("officer", "300.00")
        send("officer", "300.00")
        r = Remittance.objects.get()
        self.assertEqual((r.amount, r.items, r.member, r.created_by), (300, 1, self.a["collector"], self.a["officer"]))
        self.go(self.a["officer"], f"/collect/{self.a['unit'].pk}/", {"what": "pay", "amount": "50", "method": "cash"})
        send("officer", "50", of="officer")
        self.assertEqual(Remittance.objects.count(), 1)

    def test_guard_logs_a_rider_with_an_entry_fee(self):
        rider = VisitorType.objects.create(org=self.a["org"], name="Rider", fee=20)
        entry = {"unit": self.a["unit"].pk, "type": rider.pk, "visitor": "Grab rider", "purpose": "", "plate": ""}
        self.go(self.a["guard"], "/gate/", {**entry, "fee": "1"})
        p = GatePass.objects.get()
        self.assertEqual((p.status, p.fee, p.fee_by), ("inside", 20, self.a["guard"]))
        self.go(self.a["guard"], "/gate/", {**entry, "waive": "on"})
        self.assertEqual(GatePass.objects.first().fee, 0)
        expected = GatePass.objects.create(org=self.a["org"], unit=self.a["unit"], visitor="Dan", type=rider)
        for _ in range(2):
            self.go(self.a["guard"], f"/gate/{expected.code}/", {"move": "in"})
        self.assertEqual(billing.cash_on_hand(self.a["org"])[self.a["guard"].pk], (40, 2))
        self.assertEqual(billing.monthly(self.a["org"], TODAY.year)[TODAY.month - 1]["net"], 40)
        self.assertEqual(self.go(self.a["guard"], "/m/visitor-types/").status_code, 404)
        self.assertEqual(self.go(self.a["guard"], "/gate/", {**entry, "unit": self.b["unit"].pk}).status_code, 200)
        self.assertEqual(GatePass.objects.count(), 3)

    def test_permissions_can_be_tailored(self):
        guard, path = self.a["guard"], f"/team/{self.a['guard'].pk}/"
        same = {"what": "access", "role": "guard", "access-gate": "on", "access-passes": "create", "access-vehicles": "read", "access-incidents": "create"}
        self.go(self.a["admin"], path, same)
        guard.refresh_from_db()
        self.assertEqual(guard.access, {})
        self.go(self.a["admin"], path, {**same, "access-gate": "", "access-units": "read", "access-payments": "create", "access-team": "on"})
        guard.refresh_from_db()
        self.assertEqual(guard.access, {"gate": False, "units": "read", "payments": "create"})
        self.assertEqual([self.go(guard, p).status_code for p in ("/gate/", "/m/units/", "/m/units/new/", "/team/")], [404, 200, 404, 404])
        # Someone who can add but not manage doesn't get to approve their own entry.
        self.go(guard, "/m/payments/new/", {"unit": self.a["unit"].pk, "amount": "5", "date": TODAY, "method": "cash", "status": "verified"})
        self.assertEqual(Payment.objects.get().status, "pending")
        for who in ("officer", "guard"):
            self.assertEqual(self.go(self.a[who], path, {"what": "access", "role": "admin"}).status_code, 404)
        self.assertEqual(self.go(self.a["admin"], f"/team/{self.a['admin'].pk}/", {"what": "access", "role": "guard"}).status_code, 404)
        self.assertEqual(self.go(self.a["admin"], f"/team/{self.b['guard'].pk}/").status_code, 404)

    def test_staff_password_set_in_person(self):
        self.go(self.a["admin"], "/team/new/", {"name": "Joy", "email": "joy@example.com", "role": "cashier", "password": "kalabaw-9-river"})
        self.assertEqual(self.go(None, "/login/", {"email": "joy@example.com", "password": "kalabaw-9-river"}, org=self.a["org"])["Location"], "/")
        self.assertFalse(mail.outbox)
        # An administrator can't quietly take over a homeowner's or another administrator's account.
        self.assertEqual(self.go(self.a["admin"], f"/team/{self.a['resident'].pk}/", {"what": "password", "password": "kalabaw-9-river"}).status_code, 404)

    def test_people_and_vehicles_stay_in_their_unit(self):
        other = Resident.objects.create(org=self.a["org"], unit=self.a["other"], name="Neighbour")
        car = {"unit": self.a["unit"].pk, "plate": "AAA111", "kind": "car", "make": "Vios"}
        self.assertNotContains(self.go(self.a["resident"], "/m/vehicles/new/"), "Neighbour")
        for who in ("resident", "officer"):
            self.go(self.a[who], "/m/vehicles/new/", {**car, "status": "approved", "resident": other.pk})
        self.assertFalse(Vehicle.objects.exists())
        self.go(self.a["resident"], "/m/vehicles/new/", {**car, "resident": self.a["person"].pk})
        self.assertEqual(Vehicle.objects.get().resident, self.a["person"])
        self.assertContains(self.go(self.a["officer"], "/links/"), "AAA111")
        self.assertNotContains(self.go(self.b["officer"], "/links/"), "AAA111")

    def test_later_clicks_get_only_data(self):
        self.client.force_login(self.a["admin"])
        res = self.client.get("/m/units/", headers={"host": "alpha.localhost", "X-Purok": "1"})
        self.assertEqual((res.json()["component"], res["Vary"].count("X-Purok"), res["Cache-Control"]), ("List", 1, "no-store"))
        Notification.objects.create(org=self.a["org"], user=self.a["admin"], title="Hi")
        self.client.get("/inbox/", headers={"host": "alpha.localhost", "X-Purok": "1", "X-Prefetch": "1"})
        self.assertIsNone(Notification.objects.get().read_at)


def fill(o, word):
    """One record of every type for this association, each showing `word` in its list."""
    org, unit, admin = o["org"], o["unit"], o["admin"]
    Unit.objects.filter(pk=unit.pk).update(street=word)
    Resident.objects.filter(pk=o["person"].pk).update(name=word)
    own = {"org": org, "created_by": admin}
    at = {**own, "unit": unit}
    kind, court = VisitorType.objects.create(**own, name=word), Amenity.objects.create(**own, name=word)
    return {
        "units": unit, "residents": o["person"], "visitor-types": kind, "amenities": court,
        "vehicles": Vehicle.objects.create(**at, plate=word, make="x"), "payments": Payment.objects.create(**at, amount=77, reference=word, source="office", method="cash", status="verified"),
        "charges": Charge.objects.create(**at, amount=900, description=word, due_date=TODAY - timedelta(days=40)), "expenses": models.Expense.objects.create(**own, payee=word, amount=9, category="other"),
        "announcements": models.Announcement.objects.create(**own, title=word, body="x"), "events": models.Event.objects.create(**own, title=word, date=TODAY),
        "complaints": Complaint.objects.create(**at, subject=word, details="x"), "bookings": Booking.objects.create(**at, amenity=court, date=TODAY, start="09:00", end="10:00"),
        "polls": Poll.objects.create(**own, question=word, options="x\ny", closes=TODAY), "passes": GatePass.objects.create(**at, visitor=word, type=kind),
        "incidents": models.Incident.objects.create(**own, title=word, details="x"), "violations": Violation.objects.create(**at, rule=word),
        "bonds": models.Bond.objects.create(**at, project=word, amount=5), "maintenance": models.WorkOrder.objects.create(**own, title=word),
        "assets": models.Asset.objects.create(**own, name=word), "documents": Document.objects.create(**own, title=word, kind="form"),
        "board": models.BoardMember.objects.create(**own, name=word, position="x"), "contacts": models.Contact.objects.create(**own, name=word, service="x", phone="1"),
    }


class StaffMessages(Base):
    def told(self, **kw):
        return set(Notification.objects.filter(title__startswith="New ", **kw).values_list("user__role", flat=True))

    def test_only_staff_who_can_deal_with_it_are_told(self):
        court = Amenity.objects.create(org=self.a["org"], name="Court")
        User.objects.filter(pk=self.a["cashier"].pk).update(access={"complaints": "manage"})
        User.objects.filter(pk=self.a["guard"].pk).update(access={"vehicles": "manage"})  # still sees approved vehicles only
        unit = {"unit": self.a["unit"].pk}
        for key, data, roles in (
            ("payments", {"amount": "500", "date": TODAY, "method": "gcash"}, {"admin", "officer"}),
            ("complaints", {"subject": "Noise", "category": "other", "details": "Loud"}, {"admin", "officer", "cashier"}),
            ("bookings", {"amenity": court.pk, "date": TODAY + timedelta(days=1), "start": "09:00", "end": "10:00"}, {"admin", "officer"}),
            ("vehicles", {"plate": "ABC1234", "kind": "car", "make": "Vios"}, {"admin", "officer"}),
        ):
            self.go(self.a["resident"], f"/m/{key}/new/", {**unit, **data})
            self.assertEqual(self.told(path__startswith=f"/m/{key}/"), roles, key)
            self.assertEqual(self.go(self.a["officer"], Notification.objects.filter(path__startswith=f"/m/{key}/").first().path).status_code, 200)
        self.assertFalse(Notification.objects.filter(org=self.b["org"]).exists())

    def test_nothing_is_sent_when_nothing_waits(self):
        User.objects.filter(pk=self.a["admin"].pk).update(is_active=False)
        self.go(self.a["officer"], "/m/payments/new/", {"unit": self.a["unit"].pk, "amount": "500", "date": TODAY, "method": "cash", "status": "verified"})
        self.go(self.a["cashier"], f"/collect/{self.a['unit'].pk}/", {"what": "pay", "amount": "300", "method": "cash"})
        self.assertEqual(self.told(), set())
        self.go(self.a["cashier"], f"/collect/{self.a['unit'].pk}/", {"what": "pay", "amount": "300", "method": "gcash", "reference": "123"})
        self.assertEqual(self.told(), {"officer"})  # not the administrator whose access was removed

    def test_one_email_a_day_for_each_type(self):
        for subject in ("Noise", "Dogs"):
            self.go(self.a["resident"], "/m/complaints/new/", {"unit": self.a["unit"].pk, "subject": subject, "category": "other", "details": "d"})
        self.go(self.a["resident"], "/m/vehicles/new/", {"unit": self.a["unit"].pk, "plate": "ABC1234", "kind": "car", "make": "Vios"})
        mine = Notification.objects.filter(user=self.a["officer"]).order_by("id")
        self.assertEqual([n.email_state for n in mine], ["queued", "", "queued"])
        Notification.objects.update(created_at=timezone.now() - timedelta(days=1))
        self.go(self.a["resident"], "/m/complaints/new/", {"unit": self.a["unit"].pk, "subject": "Trash", "category": "other", "details": "d"})
        self.assertEqual(mine.last().email_state, "queued")


class ManyAssociations(Base):
    def test_nothing_of_another_association_can_be_seen_or_changed(self):
        fill(self.a, "ALPHAWORD")
        theirs, unit = fill(self.b, "BRAVOWORD"), self.b["unit"].pk
        self.assertEqual(set(theirs), set(MODULES), "Add the new record type to fill()")
        saved = lambda: {k: list(m.model.objects.filter(org=self.b["org"]).values()) for k, m in MODULES.items()} | {"team": list(User.objects.filter(org=self.b["org"]).values("pk", "is_active", "role", "password"))}
        before = saved()
        self.assertContains(self.go(self.b["admin"], "/m/contacts/"), "BRAVOWORD")  # the word does show where it should
        ids = {"unit": unit, "resident": theirs["residents"].pk, "amenity": theirs["amenities"].pk, "type": theirs["visitor-types"].pk}
        for role in ("admin", "resident"):
            who = self.a[role]
            for path in ["/", "/home/", "/links/", "/route/", "/cash/", "/gate/", "/inbox/", "/team/", "/activity/", "/reports/", "/delinquencies/", "/delinquencies/?export=1",
                         *(f"/m/{k}/{end}" for k in MODULES for end in ("", "?export=1", "new/"))]:
                self.assertNotIn(b"BRAVOWORD", self.go(who, path).content, (role, path))
            for k, o in theirs.items():
                for path in (f"/m/{k}/{o.pk}/", f"/m/{k}/{o.pk}/edit/", f"/m/{k}/{o.pk}/file/contract/"):
                    self.assertEqual(self.go(who, path).status_code, 404, (role, path))
                for end in ("edit", "delete", "cancel"):
                    self.go(who, f"/m/{k}/{o.pk}/{end}/", {"status": "cancelled"})
                self.go(who, f"/m/{k}/new/", {**ids, "org": self.b["org"].pk, "visitor": "v", "date": TODAY, "due_date": TODAY, "start": "11:00", "end": "12:00", "plate": "Z1", "kind": "other",
                                              "make": "x", "amount": "5", "method": "cash", "status": "pending", "subject": "s", "category": "other", "details": "d", "description": "q", "rule": "r", "fine": "0"})
            for path, data in ((f"/statement/{unit}/", None), (f"/receipt/{theirs['payments'].pk}/", None), (f"/collect/{unit}/", {"what": "pay", "amount": "5", "method": "cash"}),
                               (f"/gate/{theirs['passes'].code}/", {"move": "in"}), (f"/team/{self.b['officer'].pk}/", {"what": "active"}), (f"/polls/{theirs['polls'].pk}/vote/", {"unit": unit, "choice": "x"}),
                               (f"/residents/{theirs['residents'].pk}/invite/", {}), ("/cash/", {"member": self.b["admin"].pk, "amount": "77"})):
                self.assertEqual(self.go(who, path, data).status_code, 404, (role, path))
        self.assertEqual(saved(), before)
        for m in MODULES.values():
            for f in m.model._meta.fields:
                if isinstance(f, ForeignKey) and f.name != "org":
                    for o in m.model.objects.exclude(**{f.name: None}):
                        self.assertEqual(getattr(o, f.name).org_id, o.org_id, (m.key, f.name))

    def test_an_edit_never_silently_replaces_someone_elses(self):
        p = Payment.objects.create(org=self.a["org"], unit=self.a["unit"], amount=500)
        def opened(who):
            self.client.force_login(who)
            return self.client.get(f"/m/payments/{p.pk}/", headers={"host": "alpha.localhost", "X-Purok": "1"}).json()["props"]["edit"]["form"]["version"]
        path, mine, other = f"/m/payments/{p.pk}/edit/", opened(self.a["admin"]), opened(self.a["officer"])
        self.assertEqual(self.go(self.a["admin"], path, {"status": "rejected", "notes": "fake receipt", "version": mine}).status_code, 302)
        res = self.go(self.a["officer"], path, {"status": "verified", "notes": "", "version": other})
        self.assertContains(res, "Someone else changed this")
        self.assertContains(res, "Rejected")
        p.refresh_from_db()
        self.assertEqual((p.status, p.notes), ("rejected", "fake receipt"))
        # Seen and sent again on purpose, it goes through.
        self.assertEqual(self.go(self.a["officer"], path, {"status": "verified", "notes": "", "version": opened(self.a["officer"])}).status_code, 302)
        p.refresh_from_db()
        self.assertEqual(p.status, "verified")

    def test_settings_edit_is_protected_too(self):
        data = {"name": "Alpha", "default_dues": "700", "dues_per_sqm": "0", "due_day": "15", "grace_days": "0", "penalty_rate": "2"}
        self.assertContains(self.go(self.a["admin"], "/settings/", {**data, "version": "older"}), "Someone else changed this")
        self.assertEqual(self.go(self.a["admin"], "/settings/", data).status_code, 302)

    def test_permission_and_platform_edits_are_protected_too(self):
        who = self.a["cashier"]
        self.client.force_login(self.a["admin"])
        seen = self.client.get(f"/team/{who.pk}/", headers={"host": "alpha.localhost", "X-Purok": "1"}).json()["props"]["version"]
        change = {"what": "access", "role": "cashier", "version": seen}
        self.go(self.a["admin"], f"/team/{who.pk}/", change)  # removes "collect", because its box isn't ticked
        self.go(self.a["admin"], f"/team/{who.pk}/", {**change, "access-collect": "on"})
        who.refresh_from_db()
        self.assertEqual(who.access, {"collect": False})
        self.client.force_login(User.objects.create(username="owner", is_superuser=True))
        org = self.a["org"]
        data = {"name": "Old name", "slug": "alpha", "status": "active", "trial_ends": TODAY}
        res = self.client.post(f"/platform/orgs/{org.pk}/", {**data, "version": "older"}, headers={"host": "localhost"})
        self.assertContains(res, "Someone else changed this")
        org.refresh_from_db()
        self.assertEqual((org.name, org.status), ("Alpha", "trial"))

    def test_receipts_count_per_association(self):
        new = lambda o, **kw: Payment.objects.create(org=o["org"], unit=o["unit"], amount=1, **kw).receipt_no
        self.assertEqual([new(self.a, source="office"), new(self.b, source="field"), new(self.b, source="office"), new(self.a), new(self.a, source="office")], [1, 1, 2, None, 2])
        p = Payment.objects.filter(org=self.b["org"], receipt_no=2).get()
        self.assertContains(self.go(self.b["admin"], f"/receipt/{p.pk}/"), "Receipt 000002")

    def test_reminders_go_out_once_a_day(self):
        Charge.objects.create(org=self.a["org"], unit=self.a["unit"], amount=5, due_date=TODAY - timedelta(days=9), description="x")
        for role in ("admin", "officer"):
            self.go(self.a[role], "/delinquencies/", {})
        self.assertEqual(Notification.objects.filter(title__startswith="Reminder").count(), 1)

    def test_big_mailing_does_not_hold_up_other_associations(self):
        for o, n in ((self.a, 205), (self.b, 1)):
            Notification.objects.bulk_create(Notification(org=o["org"], title="Hi", email="x@example.com", email_state="queued") for _ in range(n))
        deliver()
        self.assertEqual(len(mail.outbox), 200)
        self.assertEqual(Notification.objects.get(org=self.b["org"]).email_state, "sent")

    def test_neighbours_on_one_connection_can_all_reset(self):
        for i in range(8):
            User.objects.create(org=self.a["org"], email=f"h{i}@example.com")
            self.go(None, "/forgot/", {"email": f"h{i}@example.com"}, org=self.a["org"])
        self.assertEqual(len(mail.outbox), 8)
        for _ in range(5):
            res = self.go(None, "/forgot/", {"email": "h0@example.com"}, org=self.a["org"])
        self.assertContains(res, "Too many tries")
        self.assertEqual(len(mail.outbox), 12)

    def test_no_mail_server_means_no_claim_that_mail_was_sent(self):
        with self.settings(EMAIL_ON=False):
            self.assertContains(self.go(None, "/forgot/", {"email": "resident@example.com"}, org=self.a["org"]), "send email yet")
            self.assertContains(self.go(self.a["admin"], "/team/new/", {"name": "J", "email": "j@example.com", "role": "cashier"}), "Set a password")
            p = Resident.objects.create(org=self.a["org"], unit=self.a["other"], name="Ben", email="ben@example.com")
            self.go(self.a["admin"], f"/residents/{p.pk}/invite/", {})
            self.assertContains(self.go(self.a["admin"], f"/residents/{p.pk}/invite/", {}) and self.client.get("/", headers={"host": "alpha.localhost"}), "nothing was sent")
            billing.generate_dues(self.a["org"], TODAY)
        p.refresh_from_db()
        self.assertTrue(p.user)  # the platform owner can still make them a link
        self.assertFalse(Notification.objects.exclude(email_state="").exists())
        self.assertEqual(mail.outbox, [])

    def test_administrators_hear_before_the_trial_ends(self):
        Org.objects.filter(pk=self.a["org"].pk).update(trial_ends=TODAY + timedelta(days=7))
        warn_trials()
        warn_trials()
        n = Notification.objects.get()
        self.assertEqual((n.user, n.email_state), (self.a["admin"], "queued"))

    @patch("core.management.commands.worker.close_old_connections", lambda: None)  # it would close the connection the tests share
    def test_health_says_which_job_stopped(self):
        def health():
            res = self.client.get("/health", headers={"host": "localhost"})
            return res.status_code, res.content.decode()

        def ago(name, **age):
            JobStatus.objects.update_or_create(name=name, defaults={"at": timezone.now() - timedelta(**age)})

        self.assertEqual(health(), (503, "Not working: worker, billing, messages"))
        call_command("worker", once=True)
        self.assertEqual(health(), (200, "OK"))
        ago("worker", minutes=11)
        self.assertEqual(health(), (503, "Not working: worker"))
        with patch("core.management.commands.worker.deliver", side_effect=OSError), self.assertLogs("core.management.commands.worker", "ERROR"):
            call_command("worker", once=True)
        self.assertEqual(health(), (503, "Not working: worker"))
        call_command("worker", once=True)
        # One association's failure is enough, and stays reported until a run succeeds for all.
        Org.objects.update(auto_billing=True)
        ago("billing", hours=4)
        with patch("core.management.commands.worker.generate_dues", side_effect=[ValueError, 0]), self.assertLogs("core.management.commands.worker", "ERROR"):
            bill_all()
        self.assertEqual(health(), (503, "Not working: billing"))
        bill_all()
        self.assertEqual(health(), (200, "OK"))
        # If every message in a batch of 2+ fails, /health flags messages after 30 minutes even during retry backoff.
        ago("messages", minutes=31)
        for i in range(2):
            Notification.objects.create(org=self.a["org"], title=f"Notice {i}", email=f"u{i}@example.com", email_state="queued")
        with patch("core.notify.send_mail", side_effect=OSError), self.assertLogs("core.notify", "ERROR"):
            deliver()
        deliver()  # next minute's tick while failed messages are waiting to retry must not clear the alert
        self.assertEqual(health(), (503, "Not working: messages"))
        Notification.objects.update(retry_at=timezone.now())
        deliver()
        self.assertEqual(health(), (200, "OK"))

    def test_missed_months_can_be_billed(self):
        org, this = self.a["org"], TODAY.replace(day=1)
        back = lambda n: this if not n else (back(n - 1) - timedelta(days=1)).replace(day=1)
        self.assertEqual(billing.missed_months(org), [])  # never billed, so nothing was missed
        Unit.objects.filter(org=org).update(created_at=timezone.now() - timedelta(days=200))
        billing.generate_dues(org, back(3))
        Unit.objects.create(org=org, block="9", lot="9")  # joined later, so owes nothing for those months
        self.assertEqual(billing.missed_months(org), [back(2), back(1)])
        self.go(self.a["admin"], "/billing/run/", {"what": "missed"})
        late = Charge.objects.filter(org=org, period__in=[back(2), back(1)])
        self.assertEqual((late.count(), billing.missed_months(org)), (4, []))
        self.assertTrue(all(c.due_date >= TODAY for c in late))


@skipUnlessDBFeature("has_select_for_update")
class AtTheSameTime(TransactionTestCase):
    """Needs Postgres, as on the server: POSTGRES_HOST=... uv run manage.py test"""

    def setUp(self):
        self.org = Org.objects.create(name="A", slug="alpha", default_dues=5)
        self.unit = Unit.objects.create(org=self.org, block="1", lot="1")

    def together(self, *jobs):
        def run(job):
            try:
                job()
            finally:
                connection.close()
        threads = [threading.Thread(target=run, args=(j,)) for j in jobs]
        [t.start() for t in threads]
        [t.join() for t in threads]

    def pay(self):
        Payment.objects.create(org=self.org, unit=self.unit, amount=1, source="office")

    def test_payments_do_not_wait_for_billing(self):
        real, waited = billing._add_charges, []
        def slow(org, new):
            time.sleep(1)
            return real(org, new)
        def cashier():
            time.sleep(0.3)
            start = time.monotonic()
            self.pay()
            waited.append(time.monotonic() - start)
        with patch.object(billing, "_add_charges", slow):
            self.together(cashier, lambda: billing.generate_dues(self.org, TODAY), lambda: billing.generate_dues(self.org, TODAY))
        self.assertLess(waited[0], 0.4)
        self.assertEqual(Charge.objects.count(), 1)

    def test_cashiers_never_share_a_receipt_number(self):
        self.together(*[self.pay] * 8)
        self.assertEqual(sorted(Payment.objects.values_list("receipt_no", flat=True)), list(range(1, 9)))

import re
import tempfile
from datetime import date, timedelta
from decimal import Decimal as D
from unittest.mock import patch

from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone

from . import billing
from .models import Amenity, AuditLog, Booking, Charge, Complaint, DemoRequest, Document, GatePass, Notification, Org, Payment, Poll, Resident, Unit, User, Vehicle, Violation, Vote
from .modules import MODULES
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
        for role in ("admin", "officer", "guard", "resident"):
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
        for role in ("admin", "officer", "guard", "resident"):
            user = self.a[role]
            for key, mod in MODULES.items():
                self.assertEqual(self.go(user, f"/m/{key}/").status_code, 200 if mod.can(user, "read") else 404, (role, key))
                self.assertEqual(self.go(user, f"/m/{key}/new/").status_code, 200 if mod.can(user, "create") else 404, (role, key))
        for path in ("/delinquencies/", "/activity/", "/import/", "/reports/", "/team/", "/settings/", "/gate/"):
            self.assertEqual(self.go(self.a["admin"], path).status_code, 200, path)
            self.assertEqual(self.go(self.a["resident"], path).status_code, 404, path)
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
        self.assertContains(self.go(self.a["admin"], f"/m/polls/{poll.pk}/"), "0 votes")

    def test_gate_pass_works_once_and_only_today(self):
        p = GatePass.objects.create(org=self.a["org"], unit=self.a["unit"], visitor="Carlo", created_by=self.a["resident"])
        later = GatePass.objects.create(org=self.a["org"], unit=self.a["unit"], visitor="Dan", date=TODAY + timedelta(days=1))
        self.assertContains(self.go(self.a["resident"], f"/m/passes/{p.pk}/"), "<svg")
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
        return self.client.post("/platform/core/org/add/", data, headers={"host": "localhost"})

    def test_owner_creates_association_and_its_admin_signs_in(self):
        self.assertEqual(self.add_org("new-village").status_code, 302)
        self.client.logout()
        path = re.search(r"/set-password/\S+", mail.outbox[0].body)[0]
        res = self.client.get(path, headers={"host": "new-village.localhost"})
        res = self.client.post(res["Location"], {"new_password1": "a-long-test-pass", "new_password2": "a-long-test-pass"}, headers={"host": "new-village.localhost"})
        self.assertEqual(res.status_code, 302)
        self.assertContains(self.client.get("/", headers={"host": "new-village.localhost"}), "Finish setting up")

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
        self.client.post("/platform/core/org/", {"action": "resend_links", "_selected_action": org.pk}, headers={"host": "localhost"})
        self.assertEqual(mail.outbox[0].to, ["new@example.com"])
        self.assertContains(self.client.get(f"/platform/core/org/{org.pk}/change/", headers={"host": "localhost"}), "payment_instructions")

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
        self.go(self.a["admin"], "/team/", {"member": self.a["officer"].pk})
        self.assertEqual(self.go(self.a["officer"], "/").status_code, 302)

    def test_changing_a_residents_email_unlinks_the_old_account(self):
        data = {"unit": self.a["unit"].pk, "name": "New Owner", "kind": "owner", "is_current": "on"}
        path = f"/m/residents/{self.a['person'].pk}/edit/"
        self.go(self.a["officer"], path, {**data, "email": "Resident@example.com"})
        self.assertEqual(self.go(self.a["resident"], "/").status_code, 200)
        self.go(self.a["officer"], path, {**data, "email": "new@example.com"})
        self.assertEqual(self.go(self.a["resident"], "/").status_code, 403)

    def test_officer_can_return_to_homeowner(self):
        for email in ("officer@example.com", "stranger@example.com"):
            self.go(self.a["admin"], "/team/", {"add": "1", "name": "x", "email": email, "role": "resident"})
        self.assertEqual(User.objects.get(pk=self.a["officer"].pk).role, "resident")
        self.assertFalse(User.objects.filter(email="stranger@example.com").exists())

    def test_trial_end_pauses_portal_and_unknown_is_404(self):
        Org.objects.filter(slug="alpha").update(trial_ends=TODAY - timedelta(days=1))
        self.assertContains(self.go(self.a["admin"], "/"), "paused", status_code=403)
        self.assertEqual(self.client.get("/", headers={"host": "nobody.localhost"}).status_code, 404)
        for domain, code in (("alpha.localhost", 200), ("nobody.localhost", 404), ("evil.com", 404)):
            self.assertEqual(self.client.get(f"/tls-check?domain={domain}", headers={"host": "web"}).status_code, code)

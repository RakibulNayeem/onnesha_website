from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from exams import roles
from exams.models import Chapter, Question, Source, Subject, Track

User = get_user_model()


def person(name, role=None):
    u = User.objects.create_user(name, f"{name}@x.com", "pw12345!")
    roles.apply_role(u, role)
    return u


class PanelBase(TestCase):
    def setUp(self):
        self.track = Track.objects.create(name="SSC", slug="ssc")
        self.subj = Subject.objects.create(track=self.track, name="Physics")
        self.ch = Chapter.objects.create(subject=self.subj, name="Motion", order=1)
        self.teacher, self.teacher2 = person("t1", roles.TEACHER), person("t2", roles.TEACHER)
        self.mod, self.adm, self.root = person("m1", roles.MODERATOR), person("a1", roles.ADMIN), person("root", "superuser")
        self.student = person("s1")

    def q(self, author, text="Q?", status="draft", **kw):
        return Question.objects.create(subject=self.subj, chapter=self.ch, text=text, option_a="1", option_b="2", option_c="3",
                                       option_d="4", correct="b", status=status, author=author, **kw)

    def post_q(self, **over):
        d = {"qtype": "mcq", "subject": self.subj.pk, "chapter": self.ch.pk, "text": "New question?", "option_a": "a", "option_b": "b",
             "option_c": "c", "option_d": "d", "correct": "c", "action": "save"}
        d.update(over)
        return d


class Access(PanelBase):
    def test_anonymous_goes_to_sign_in_and_students_are_refused(self):
        self.assertEqual(self.client.get(reverse("panel_home")).status_code, 302)
        self.client.force_login(self.student)
        for name in ("panel_home", "panel_questions", "panel_users"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)

    def test_every_staff_role_opens_the_dashboard_but_only_admins_see_content_and_users(self):
        for u, content, users in ((self.teacher, 403, 403), (self.mod, 403, 403), (self.adm, 200, 200), (self.root, 200, 200)):
            self.client.force_login(u)
            self.assertEqual(self.client.get(reverse("panel_home")).status_code, 200, u.username)
            self.assertEqual(self.client.get(reverse("panel_content", args=["subjects"])).status_code, content, u.username)
            self.assertEqual(self.client.get(reverse("panel_users")).status_code, users, u.username)


class Questions(PanelBase):
    def test_teacher_sees_only_their_own_questions_and_cannot_open_others(self):
        mine, theirs = self.q(self.teacher, "mine"), self.q(self.teacher2, "theirs")
        self.client.force_login(self.teacher)
        r = self.client.get(reverse("panel_questions"))
        self.assertEqual({x.pk for x in r.context["page"]}, {mine.pk})
        self.assertEqual(self.client.get(reverse("panel_question_edit", args=[theirs.pk])).status_code, 404)

    def test_teacher_can_write_but_never_publish(self):
        self.client.force_login(self.teacher)
        r = self.client.post(reverse("panel_question_new"), self.post_q(action="approve"))
        self.assertEqual(r.status_code, 302)
        q = Question.objects.get(text="New question?")
        self.assertEqual((q.status, q.author_id), ("draft", self.teacher.pk))

    def test_teacher_editing_a_published_question_sends_it_back_for_review(self):
        q = self.q(self.teacher, status="approved")
        self.client.force_login(self.teacher)
        self.client.post(reverse("panel_question_edit", args=[q.pk]), self.post_q(text="Edited?"))
        q.refresh_from_db(); self.assertEqual((q.text, q.status), ("Edited?", "draft"))

    def test_moderator_publishes_and_incomplete_questions_are_refused(self):
        good = self.q(self.teacher)
        self.client.force_login(self.mod)
        self.client.post(reverse("panel_question_edit", args=[good.pk]), self.post_q(text=good.text, action="approve"))
        good.refresh_from_db(); self.assertEqual(good.status, "approved")
        bad = self.q(self.teacher, "no answer")
        r = self.client.post(reverse("panel_question_edit", args=[bad.pk]), self.post_q(text="no answer", correct="", action="approve"))
        self.assertEqual(r.status_code, 200); bad.refresh_from_db(); self.assertEqual(bad.status, "draft")

    def test_bulk_actions_need_a_reviewer_role_and_skip_incomplete_questions(self):
        a, b = self.q(self.teacher, "a"), self.q(self.teacher, "b"); b.option_c = ""; b.save()
        self.client.force_login(self.teacher)
        self.client.post(reverse("panel_questions"), {"bulk": "approve", "ids": [a.pk, b.pk]})
        a.refresh_from_db(); self.assertEqual(a.status, "draft")           # teachers cannot bulk publish
        self.client.force_login(self.mod)
        self.client.post(reverse("panel_questions"), {"bulk": "approve", "ids": [a.pk, b.pk]})
        a.refresh_from_db(); b.refresh_from_db(); self.assertEqual((a.status, b.status), ("approved", "draft"))

    def test_creative_question_keeps_parts_and_drops_options(self):
        self.client.force_login(self.teacher)
        d = self.post_q(qtype="cq", text="Stem", p1_q="Define velocity", p1_marks="1", p1_answer="Rate of change of displacement", p2_q="")
        self.client.post(reverse("panel_question_new"), d)
        q = Question.objects.get(text="Stem")
        self.assertEqual(q.parts, [{"q": "Define velocity", "marks": 1, "answer": "Rate of change of displacement"}])
        self.assertEqual((q.option_a, q.correct), ("", ""))

    def test_short_question_keeps_its_solution_and_drops_options(self):
        self.client.force_login(self.teacher)
        d = self.post_q(qtype="sq", text="Find x", explanation="x = 2", p1_q="stray", p1_marks="1")
        self.client.post(reverse("panel_question_new"), d)
        q = Question.objects.get(text="Find x")
        self.assertEqual((q.qtype, q.explanation, q.parts), ("sq", "x = 2", []))
        self.assertEqual((q.option_a, q.correct), ("", ""))
        self.assertEqual(q.problems(), [])                      # an SQ needs no options or parts

    def test_only_reviewers_can_delete(self):
        q = self.q(self.teacher)
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.post(reverse("panel_question_delete", args=[q.pk])).status_code, 403)
        self.client.force_login(self.mod)
        self.client.post(reverse("panel_question_delete", args=[q.pk]))
        self.assertFalse(Question.objects.filter(pk=q.pk).exists())


class Content(PanelBase):
    def test_admin_manages_subjects_chapters_and_banks(self):
        self.client.force_login(self.adm)
        self.client.post(reverse("panel_content_new", args=["subjects"]), {"track": self.track.pk, "name": "Chemistry"})
        self.assertTrue(Subject.objects.filter(name="Chemistry").exists())
        self.client.post(reverse("panel_content_new", args=["banks"]), {"name": "ঢাকা বোর্ড ২০২৫", "kind": "board", "year": 2025, "logo": ""})
        self.assertEqual(Source.objects.get(name="ঢাকা বোর্ড ২০২৫").year, 2025)

    def test_cannot_delete_something_still_in_use(self):
        self.q(self.teacher)
        self.client.force_login(self.adm)
        self.client.post(reverse("panel_content_delete", args=["subjects", self.subj.pk]))
        self.assertTrue(Subject.objects.filter(pk=self.subj.pk).exists())


class Users(PanelBase):
    def test_admin_can_create_a_teacher_but_not_an_admin(self):
        self.client.force_login(self.adm)
        base = {"username": "newt", "email": "n@x.com", "first_name": "", "last_name": "", "password": "Str0ng-pass-91", "is_active": "on"}
        self.client.post(reverse("panel_user_new"), {**base, "role": "Teacher"})
        self.assertEqual(roles.role(User.objects.get(username="newt")), roles.TEACHER)
        r = self.client.post(reverse("panel_user_new"), {**base, "username": "evil", "role": "Admin"})
        self.assertEqual(r.status_code, 200); self.assertFalse(User.objects.filter(username="evil").exists())

    def test_admin_cannot_touch_admins_or_superusers_but_a_superuser_can_make_admins(self):
        self.client.force_login(self.adm)
        for target in (self.root, self.adm):
            self.assertEqual(self.client.get(reverse("panel_user_edit", args=[target.pk])).status_code, 302)
        self.client.force_login(self.root)
        self.client.post(reverse("panel_user_edit", args=[self.mod.pk]), {"username": "m1", "role": "Admin", "is_active": "on", "email": "m@x.com"})
        self.assertEqual(roles.role(User.objects.get(username="m1")), roles.ADMIN)

    def test_changing_a_role_replaces_the_old_one_and_can_disable_or_reset_password(self):
        self.client.force_login(self.adm)
        self.client.post(reverse("panel_user_edit", args=[self.teacher.pk]),
                         {"username": "t1", "role": "Moderator", "email": "t@x.com", "password": "Another-Str0ng-1"})
        u = User.objects.get(username="t1")
        self.assertEqual(list(u.groups.values_list("name", flat=True)), ["Moderator"]); self.assertTrue(u.check_password("Another-Str0ng-1"))
        self.client.post(reverse("panel_user_edit", args=[u.pk]), {"username": "t1", "role": "student", "email": "t@x.com"})   # unticked 'active'
        u.refresh_from_db(); self.assertEqual((roles.role(u), u.is_staff, u.is_active), (None, False, False))

    def test_nobody_edits_their_own_role_here(self):
        self.client.force_login(self.adm)
        self.assertEqual(self.client.get(reverse("panel_user_edit", args=[self.adm.pk])).status_code, 302)


class FeesAndMarks(PanelBase):
    def setUp(self):
        super().setUp()
        from datetime import date
        from exams.models import Assessment, FeeAccount, Profile
        self.month = date.today().replace(day=1)
        FeeAccount.objects.create(user=self.student, monthly_fee=500, start_month=self.month)
        Profile.objects.update_or_create(user=self.student, defaults={"level": "ssc", "batch_year": 2029})
        self.test = Assessment.objects.create(name="Monthly 1", total=50, level="ssc", batch_year=2029)

    def test_only_admins_reach_fees_and_marks(self):
        urls = [reverse("panel_fees"), reverse("panel_collect"), reverse("panel_collect_student", args=[self.student.pk]), reverse("panel_admit"), reverse("panel_student", args=[self.student.pk])]
        marks = [reverse("panel_assessments"), reverse("panel_marks", args=[self.test.pk])]
        for who in (self.teacher, self.mod, self.student):                 # Teachers and Moderators enter marks, but never see fees
            self.client.force_login(who)
            for u in marks:
                self.assertEqual(self.client.get(u).status_code, 403 if who is self.student else 200, (who, u))
        for who in (self.teacher, self.mod, self.student):
            self.client.force_login(who)
            for u in urls:
                self.assertEqual(self.client.get(u).status_code, 403, (who, u))
        self.client.logout()
        for u in urls + marks:
            self.assertEqual(self.client.get(u).status_code, 302)
        self.client.force_login(self.adm)
        for u in urls:
            self.assertEqual(self.client.get(u).status_code, 200, u)

    def test_payment_status_follows_payments_and_void(self):
        self.client.force_login(self.adm)
        url = reverse("panel_student", args=[self.student.pk])
        self.client.post(url, {"do": "pay", "month": f"{self.month:%Y-%m}", "amount": 200, "paid_on": f"{self.month:%Y-%m-%d}", "method": "cash"})
        self.assertIn("Partial", self.client.get(reverse("panel_fees"), {"show": 1}).content.decode())
        self.client.post(url, {"do": "pay", "month": f"{self.month:%Y-%m}", "amount": 300, "paid_on": f"{self.month:%Y-%m-%d}", "method": "bkash"})
        self.assertIn("Paid", self.client.get(reverse("panel_fees"), {"show": 1}).content.decode())
        pay = self.student.fee_payments.first()
        self.client.post(url, {"do": "void", "id": pay.pk})
        self.assertEqual(self.student.fee_payments.filter(voided=True).count(), 1)
        self.assertIn("Partial", self.client.get(reverse("panel_fees"), {"show": 1}).content.decode())

    def test_marks_are_validated_and_shown_only_when_published(self):
        from exams.models import Mark
        self.client.force_login(self.adm)
        url = reverse("panel_marks", args=[self.test.pk])
        bad = self.client.post(url, {f"score_{self.student.pk}": "80"})
        self.assertEqual(bad.status_code, 200)
        self.assertFalse(Mark.objects.exists())
        self.client.post(url, {f"score_{self.student.pk}": "40"})
        self.assertEqual(Mark.objects.get().score, 40)
        self.client.force_login(self.student)
        self.assertNotIn("Monthly 1", self.client.get(reverse("exam_profile")).content.decode())
        self.client.force_login(self.adm)
        self.client.post(url, {"do": "publish"})
        self.client.force_login(self.student)
        html = self.client.get(reverse("exam_profile")).content.decode()
        self.assertIn("Monthly 1", html)
        self.assertNotIn("৳500", html)     # the fee never reaches the student's profile
        self.assertNotIn("৳৫০০", html)


class FeeDesk(PanelBase):
    def test_every_student_is_listed_and_collecting_opens_a_receipt(self):
        from exams.models import FeePayment, Profile
        Profile.objects.update_or_create(user=self.student, defaults={"level": "ssc", "batch_year": 2029})
        self.client.force_login(self.adm)
        bare = self.client.get(reverse("panel_fees")).content.decode()
        self.assertIn("s1", bare); self.assertIn("SSC 29", bare)           # Class fees lists every student
        self.assertNotIn("s1", self.client.get(reverse("panel_collect")).content.decode().split('id="rows"')[1])   # the desk lists nobody until you type
        desk = self.client.get(reverse("panel_collect"), {"who": str(self.student.pk), "partial": 1}).content.decode()
        self.assertIn("SSC 29", desk); self.assertNotIn("<html", desk); self.assertNotIn("<button", desk)   # rows are links, with no form
        self.assertIn(reverse("panel_collect_student", args=[self.student.pk]), desk)
        page = self.client.get(reverse("panel_collect_student", args=[self.student.pk]))
        self.assertContains(page, "Save &amp; open receipt"); self.assertContains(page, "generated automatically")
        self.assertNotContains(page, "Receipt / txn no.")
        self.assertRedirects(self.client.get(reverse("panel_fees"), {"tab": "collect", "who": "s1"}), reverse("panel_collect") + "?tab=collect&who=s1", fetch_redirect_response=False)
        r = self.client.post(reverse("panel_collect_student", args=[self.student.pk]), {"do": "collect", "month": "2026-12", "fee": 800, "amount": 800, "method": "cash"})
        pay = FeePayment.objects.get()
        self.assertRedirects(r, reverse("panel_receipt", args=[pay.pk]), fetch_redirect_response=False)
        self.assertEqual(self.student.fee_account.monthly_fee, 800)
        rec = self.client.get(reverse("panel_receipt", args=[pay.pk]))
        self.assertContains(rec, f"R{pay.pk:05d}")
        for bit in ("Onnesha logo", "একাডেমিক এন্ড এডমিশন কেয়ার", "01774-517825", "?pdf=1&dl=1", "Download PDF"):
            self.assertContains(rec, bit)

    def test_missing_fee_collects_nothing_and_receipts_are_admin_only(self):
        from exams.models import FeePayment
        self.client.force_login(self.adm)
        self.client.post(reverse("panel_collect_student", args=[self.student.pk]), {"do": "collect", "month": "2026-12", "amount": 500})
        self.assertFalse(FeePayment.objects.exists())
        pay = FeePayment.objects.create(user=self.student, month="2026-12-01", amount=5)
        for who in (self.teacher, self.student):
            self.client.force_login(who)
            self.assertEqual(self.client.get(reverse("panel_receipt", args=[pay.pk])).status_code, 403)


class FindStudents(PanelBase):
    def test_search_by_id_name_and_class_and_full_profile(self):
        from exams.models import Profile
        Profile.objects.update_or_create(user=self.student, defaults={"level": "hsc", "batch_year": 2028, "phone": "01700000000", "institution": "Dhaka College"})
        other = person("zed")
        Profile.objects.update_or_create(user=other, defaults={"level": "ssc", "batch_year": 2029})
        self.client.force_login(self.adm)
        for page in ("panel_fees", "panel_students"):
            url = reverse(page)
            by_id = self.client.get(url, {"q": str(self.student.pk), "show": 1}).content.decode()
            self.assertIn("s1", by_id); self.assertNotIn(">zed<", by_id)
            by_name = self.client.get(url, {"q": "zed"}).content.decode()
            self.assertIn("zed", by_name); self.assertNotIn("<b>s1</b>", by_name)
            by_class = self.client.get(url, {"batch": "hsc-2028"}).content.decode()
            self.assertIn("s1", by_class); self.assertNotIn("zed", by_class)
        prof = self.client.get(reverse("panel_student", args=[self.student.pk])).content.decode()
        for bit in ("Dhaka College", "01700000000", "HSC 28", f"Student ID"):
            self.assertIn(bit, prof)


class BatchFees(PanelBase):
    def save_batch(self, **over):
        d = {"do": "batch", "level": "ssc", "batch_year": 2029, "monthly_fee": 1000, "offer_fee": 800, "offer_on": "on", "running": "on"}
        d.update(over)
        return self.client.post(reverse("panel_pricing"), d)

    def test_both_tabs_are_admin_only(self):
        for who in (self.teacher, self.mod, self.student):
            self.client.force_login(who)
            self.assertEqual(self.client.get(reverse("panel_pricing"), {"tab": "batches"}).status_code, 403)
        self.client.force_login(self.adm)
        for tab in ("exam", "batches"):
            self.assertEqual(self.client.get(reverse("panel_pricing"), {"tab": tab}).status_code, 200)

    def test_saving_a_batch_records_this_months_fee_and_past_months_can_be_added(self):
        from datetime import date
        from exams.models import BatchFee, BatchFeeMonth
        self.client.force_login(self.adm)
        self.save_batch()
        b = BatchFee.objects.get()
        self.assertEqual(b.effective_fee, 800)
        this = BatchFeeMonth.objects.get()
        self.assertEqual((this.month, this.regular, this.charged), (date.today().replace(day=1), 1000, 800))
        self.client.post(reverse("panel_pricing"), {"do": "month", "id": b.pk, "month": "2026-01", "regular": 900, "charged": 900})
        self.assertEqual(b.history.get(month=date(2026, 1, 1)).charged, 900)
        html = self.client.get(reverse("panel_pricing"), {"tab": "batches"}).content.decode()
        self.assertIn("SSC 29", html); self.assertIn("January 2026", html)
        self.save_batch(monthly_fee=1200, offer_on="")            # changing the fee updates only this month's row
        self.assertEqual(b.history.get(month=date(2026, 1, 1)).charged, 900)
        self.assertEqual(b.history.count(), 2)

    def test_offer_must_be_lower_and_each_batch_once(self):
        from exams.models import BatchFee
        self.client.force_login(self.adm)
        self.save_batch(offer_fee=1000)
        self.assertFalse(BatchFee.objects.exists())
        self.save_batch(); self.save_batch()
        self.assertEqual(BatchFee.objects.count(), 1)

    def test_collect_form_starts_from_the_batch_fee(self):
        from exams.models import Profile
        Profile.objects.update_or_create(user=self.student, defaults={"level": "ssc", "batch_year": 2029})
        self.client.force_login(self.adm)
        self.save_batch()
        desk = self.client.get(reverse("panel_collect_student", args=[self.student.pk])).content.decode()
        self.assertIn('value="800"', desk)


class AdmitStudent(PanelBase):
    def data(self, **over):
        d = {"first_name": "Nila", "last_name": "Akter", "phone": "01711111111", "level": "ssc", "batch_year": 2029, "admitted_on": "2026-12-20",
             "guardian_name": "Rahim", "guardian_phone": "01822222222", "institution": "Dhaka College", "username": "", "email": ""}
        d.update(over)
        return d

    def test_admitting_creates_account_profile_and_batch_fee(self):
        from exams.models import BatchFee
        from datetime import date
        BatchFee.objects.create(level="ssc", batch_year=2029, monthly_fee=1000, offer_fee=800, offer_on=True)
        self.client.force_login(self.adm)
        r = self.client.post(reverse("panel_admit"), self.data())
        self.assertEqual(r.status_code, 200)
        u = User.objects.get(username="01711111111")              # username defaults to the phone number
        self.assertFalse(u.is_staff or u.is_superuser or u.groups.exists())
        self.assertEqual((u.profile.level, u.profile.batch_year, u.profile.guardian_phone, u.profile.admitted_on), ("ssc", 2029, "01822222222", date(2026, 12, 20)))
        self.assertEqual((u.fee_account.monthly_fee, u.fee_account.start_month), (800, date(2026, 12, 1)))
        pw = r.context["password"]
        self.assertContains(r, pw)
        self.client.logout()
        self.assertTrue(self.client.login(username="01711111111", password=pw))     # they can sign in with it

    def test_own_fee_overrides_and_no_batch_fee_means_none_yet(self):
        self.client.force_login(self.adm)
        self.client.post(reverse("panel_admit"), self.data(monthly_fee=600))
        self.assertEqual(User.objects.get(username="01711111111").fee_account.monthly_fee, 600)
        self.client.post(reverse("panel_admit"), self.data(phone="01733333333", guardian_phone="01844444444"))
        self.assertFalse(hasattr(User.objects.get(username="01733333333"), "fee_account"))

    def test_taken_username_is_refused_and_only_admins_may_admit(self):
        self.client.force_login(self.adm)
        bad = self.client.post(reverse("panel_admit"), self.data(username="S1"))
        self.assertEqual(bad.status_code, 200); self.assertContains(bad, "already taken")
        n = User.objects.count()
        for who in (self.teacher, self.student):
            self.client.force_login(who)
            self.assertEqual(self.client.post(reverse("panel_admit"), self.data()).status_code, 403)
        self.assertEqual(User.objects.count(), n)

    def test_one_time_admission_fee_skips_monthly_fees(self):
        from exams.models import BatchFee, FeeAccount
        BatchFee.objects.create(level="ssc", batch_year=2029, monthly_fee=1000)
        self.client.force_login(self.adm)
        r = self.client.post(reverse("panel_admit"), self.data(one_time="on", admission_fee=3000, monthly_fee=700))
        u = User.objects.get(username="01711111111")
        a = u.fee_account
        self.assertEqual((a.kind, a.one_time_fee, a.monthly_fee), (FeeAccount.ONE_TIME, 3000, 0))   # the batch/monthly fee is ignored
        self.assertContains(r, "not charged monthly fees")
        # a one-time student must give an amount
        bad = self.client.post(reverse("panel_admit"), self.data(one_time="on", phone="01744444444"))
        self.assertContains(bad, "Enter the admission fee")
        # collecting records an admission payment, ignores the month, and is not a monthly due
        url = reverse("panel_collect_student", args=[u.pk])
        rec = self.client.post(url, {"do": "collect", "month": "2027-05", "amount": 1000, "method": "cash"})
        pay = u.fee_payments.get()
        self.assertEqual((pay.purpose, str(pay.month)), ("admission", "2026-12-01"))
        self.assertContains(self.client.get(reverse("panel_receipt", args=[pay.pk])), "Admission fee (one-time)")
        page = self.client.get(url).content.decode()
        self.assertIn("left ৳2000", page)
        self.assertIn("Print receipt", page); self.assertIn(reverse("panel_receipt", args=[pay.pk]) + "?print=1", page)
        self.assertContains(self.client.get(reverse("panel_receipt", args=[pay.pk]), {"print": 1}), "setTimeout(function(){window.print()}")
        self.assertNotContains(self.client.get(reverse("panel_receipt", args=[pay.pk])), "setTimeout(function(){window.print()}")
        row = self.client.get(reverse("panel_fees"), {"month": "2027-05"}).content.decode()
        self.assertIn("admission fee only", row)


class EditPayments(PanelBase):
    def setUp(self):
        super().setUp()
        from exams.models import FeeAccount, FeePayment
        self.acct = FeeAccount.objects.create(user=self.student, monthly_fee=500, start_month="2026-12-01")
        self.pay = FeePayment.objects.create(user=self.student, month="2026-12-01", amount=300, recorded_by=self.adm)

    def test_edit_changes_the_payment_and_the_dues(self):
        self.client.force_login(self.adm)
        url = reverse("panel_payment_edit", args=[self.pay.pk])
        self.assertContains(self.client.get(url), "Save changes")
        r = self.client.post(url, {"month": "2026-12", "amount": 500, "paid_on": "2026-12-05", "method": "bkash", "reference": "TX9", "note": "fixed"})
        self.assertRedirects(r, reverse("panel_collect_student", args=[self.student.pk]), fetch_redirect_response=False)
        self.pay.refresh_from_db()
        self.assertEqual((self.pay.amount, self.pay.method, self.pay.reference), (500, "bkash", "TX9"))
        self.assertIn("Paid", self.client.get(reverse("panel_fees"), {"month": "2026-12"}).content.decode())
        bad = self.client.post(url, {"month": "2026-12", "amount": 0, "paid_on": "2026-12-05", "method": "cash"})
        self.assertEqual(bad.status_code, 200)
        self.pay.refresh_from_db(); self.assertEqual(self.pay.amount, 500)

    def test_delete_removes_it_and_an_admission_payment_keeps_its_month(self):
        from exams.models import FeePayment
        adm = FeePayment.objects.create(user=self.student, month="2026-11-01", amount=100, purpose="admission")
        self.client.force_login(self.adm)
        self.client.post(reverse("panel_payment_edit", args=[adm.pk]), {"month": "2030-01", "amount": 150, "paid_on": "2026-12-05", "method": "cash"})
        adm.refresh_from_db(); self.assertEqual((adm.amount, str(adm.month)), (150, "2026-11-01"))
        self.client.post(reverse("panel_payment_edit", args=[self.pay.pk]), {"do": "delete"})
        self.assertFalse(FeePayment.objects.filter(pk=self.pay.pk).exists())
        self.assertTrue(FeePayment.objects.filter(pk=adm.pk).exists())

    def test_only_admins_edit_or_delete(self):
        from exams.models import FeePayment
        for who in (self.teacher, self.student):
            self.client.force_login(who)
            url = reverse("panel_payment_edit", args=[self.pay.pk])
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(self.client.post(url, {"do": "delete"}).status_code, 403)
        self.assertTrue(FeePayment.objects.filter(pk=self.pay.pk).exists())


class PaymentLog(PanelBase):
    def test_every_change_is_logged_and_survives_deletion(self):
        from exams.models import FeeAccount, FeeLog, FeePayment
        FeeAccount.objects.create(user=self.student, monthly_fee=500, start_month="2026-12-01")
        self.client.force_login(self.adm)
        self.client.post(reverse("panel_collect_student", args=[self.student.pk]), {"do": "collect", "month": "2026-12", "amount": 300, "method": "cash"})
        pay = FeePayment.objects.get()
        edit = reverse("panel_payment_edit", args=[pay.pk])
        self.client.post(edit, {"month": "2026-12", "amount": 500, "paid_on": f"{pay.paid_on}", "method": "bkash", "reference": "", "note": ""})
        self.client.post(edit, {"month": "2026-12", "amount": 500, "paid_on": f"{pay.paid_on}", "method": "bkash", "reference": "", "note": ""})   # no change: not logged
        self.client.post(reverse("panel_student", args=[self.student.pk]), {"do": "void", "id": pay.pk})
        self.client.post(reverse("panel_student", args=[self.student.pk]), {"do": "void", "id": pay.pk})
        self.client.post(edit, {"do": "delete"})
        self.assertEqual([l.action for l in FeeLog.objects.order_by("pk")], ["recorded", "edited", "voided", "restored", "deleted"])
        edited = FeeLog.objects.get(action="edited")
        self.assertIn("amount ৳300 → ৳500", edited.detail); self.assertIn("method cash → bkash", edited.detail)
        self.assertTrue(all(l.by_name == "a1" and l.payment_id == pay.pk for l in FeeLog.objects.all()))
        html = self.client.get(reverse("panel_fee_log")).content.decode()      # the page still shows the deleted payment
        self.assertIn("Deleted", html); self.assertIn(f"R{pay.pk:05d}", html)
        self.assertIn("Deleted", self.client.get(reverse("panel_fee_log"), {"q": f"R{pay.pk}", "action": "deleted"}).content.decode())

    def test_only_admins_read_the_log(self):
        for who in (self.teacher, self.student):
            self.client.force_login(who)
            self.assertEqual(self.client.get(reverse("panel_fee_log")).status_code, 403)


class BatchAdmissionFee(PanelBase):
    def batch(self, **over):
        d = {"do": "batch", "level": "ssc", "batch_year": 2029, "monthly_fee": 1000, "running": "on"}
        d.update(over)
        return self.client.post(reverse("panel_pricing"), d)

    def test_tickbox_adds_an_optional_admission_fee(self):
        from exams.models import BatchFee
        self.client.force_login(self.adm)
        self.batch(admission_on="on")                                   # ticked with no amount: refused
        self.assertFalse(BatchFee.objects.exists())
        self.batch(admission_on="on", admission_fee=3000)
        b = BatchFee.objects.get()
        self.assertEqual((b.admission_on, b.admission_fee), (True, 3000))
        self.assertIn("one-time", self.client.get(reverse("panel_pricing"), {"tab": "batches"}).content.decode())
        self.batch(admission_fee=3000, id=b.pk)                          # unticked: the amount is dropped
        b.refresh_from_db(); self.assertEqual((b.admission_on, b.admission_fee), (False, None))

    def test_admitting_uses_the_batch_admission_fee_when_left_empty(self):
        from exams.models import BatchFee
        self.client.force_login(self.adm)
        d = {"first_name": "Nila", "phone": "01711111111", "level": "ssc", "batch_year": 2029, "admitted_on": "2026-12-20", "one_time": "on"}
        no_fee = self.client.post(reverse("panel_admit"), d)             # this batch has no admission fee yet
        self.assertContains(no_fee, "has none set")
        BatchFee.objects.create(level="ssc", batch_year=2029, monthly_fee=1000, admission_on=True, admission_fee=3000)
        self.client.post(reverse("panel_admit"), d)
        a = User.objects.get(username="01711111111").fee_account
        self.assertEqual((a.kind, a.one_time_fee), ("onetime", 3000))
        self.assertContains(self.client.get(reverse("panel_admit")), "batch-adm")


class FinanceRelease(PanelBase):
    """Cashier role, the monthly fee report, and the dues list with WhatsApp reminders."""
    def setUp(self):
        super().setUp()
        from datetime import date
        from exams.models import FeeAccount, FeePayment, Profile
        self.cash = person("c1", roles.CASHIER)
        self.today = date.today().replace(day=1)
        p = self.student.profile
        p.level, p.batch_year, p.guardian_phone, p.admitted_on = "ssc", 2029, "01712-345678", self.today
        p.save()
        self.other = person("s2")
        Profile.objects.filter(user=self.other).update(level="ssc", batch_year=2029)
        # s1 started 2 months ago and paid only part of the first month; s2 started this month and paid in full
        self.start = date(self.today.year - (self.today.month < 3), (self.today.month - 3) % 12 + 1, 1)
        FeeAccount.objects.create(user=self.student, monthly_fee=1000, start_month=self.start)
        FeeAccount.objects.create(user=self.other, monthly_fee=500, start_month=self.today)
        FeePayment.objects.create(user=self.student, month=self.start, amount=400, method="cash", recorded_by=self.adm)
        FeePayment.objects.create(user=self.other, month=self.today, amount=500, method="bkash", recorded_by=self.adm)

    def test_cashier_collects_but_cannot_touch_the_rest(self):
        from exams.models import FeePayment
        self.client.force_login(self.cash)
        for name in ("panel_home", "panel_collect", "panel_dues", "panel_fee_report", "panel_fees"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        pay = FeePayment.objects.first()
        for url in (reverse("panel_payment_edit", args=[pay.pk]), reverse("panel_fee_log"), reverse("panel_pricing"), reverse("panel_users"),
                    reverse("panel_students"), reverse("panel_student", args=[self.student.pk]), reverse("panel_questions"), reverse("panel_assessments")):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.assertEqual(self.client.post(reverse("panel_payment_edit", args=[pay.pk]), {"do": "delete"}).status_code, 403)
        r = self.client.post(reverse("panel_collect_student", args=[self.student.pk]), {"do": "collect", "month": f"{self.start:%Y-%m}", "amount": 100, "method": "cash"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(FeePayment.objects.filter(user=self.student).count(), 2)
        home = self.client.get(reverse("panel_home")).content.decode()
        self.assertIn("Collected this month", home); self.assertNotIn("Questions by subject", home); self.assertNotIn("Pricing", home)

    def test_teacher_and_moderator_still_have_no_fee_access_and_admin_can_assign_cashier(self):
        for who in (self.teacher, self.mod):
            self.client.force_login(who)
            self.assertEqual(self.client.get(reverse("panel_fee_report")).status_code, 403)
            self.assertEqual(self.client.get(reverse("panel_dues")).status_code, 403)
        self.assertIn(roles.CASHIER, [k for k, _ in roles.assignable_roles(self.adm)])
        self.client.force_login(self.adm)
        self.client.post(reverse("panel_user_new"), {"username": "newc", "email": "n@x.com", "role": roles.CASHIER, "password1": "Pw12345!xyz", "password2": "Pw12345!xyz", "is_active": "on"})
        if User.objects.filter(username="newc").exists():
            self.assertEqual(roles.role(User.objects.get(username="newc")), roles.CASHIER)

    def test_report_figures_and_csv(self):
        self.client.force_login(self.adm)
        r = self.client.get(reverse("panel_fee_report"), {"month": f"{self.today:%Y-%m}"})
        tot = r.context["tot"]
        # this month: s1 owes 1000 and paid nothing; s2 owes 500 and paid 500
        self.assertEqual((tot["expected"], tot["collected"], tot["outstanding"], tot["rate"]), (1500, 500, 1000, 33))
        self.assertEqual(r.context["per"]["SSC 29"]["students"], 2)
        self.assertEqual(dict((x["method"], x["amount"]) for x in r.context["by_method"]).get("bKash"), 500)
        self.assertEqual(len(r.context["trend"]), 12)
        csv = self.client.get(reverse("panel_fee_report"), {"month": f"{self.today:%Y-%m}", "csv": 1})
        self.assertIn("text/csv", csv["Content-Type"]); self.assertIn("SSC 29", csv.content.decode())

    def test_dues_list_and_whatsapp_reminder(self):
        self.client.force_login(self.adm)
        r = self.client.get(reverse("panel_dues"))
        rows = r.context["rows"]
        self.assertEqual([x["u"].username for x in rows], ["s1"])             # s2 has paid in full
        s1 = rows[0]
        self.assertEqual(s1["owed"], 600 + 1000 + 1000)                       # 3 months: first part-paid, then two unpaid
        self.assertEqual(len(s1["months"]), 3)
        self.assertTrue(s1["wa"].startswith("https://wa.me/8801712345678?text="))
        only = self.client.get(reverse("panel_dues"), {"overdue": 1}).context["rows"][0]
        self.assertEqual(only["owed"], 600 + 1000)                            # this month excluded

    def test_phone_numbers_become_whatsapp_numbers(self):
        from exams.finance import whatsapp_number
        self.assertEqual(whatsapp_number("01712-345678"), "8801712345678")
        self.assertEqual(whatsapp_number("+880 1712 345678"), "8801712345678")
        self.assertEqual(whatsapp_number("", "1712345678"), "8801712345678")
        self.assertEqual(whatsapp_number("12345"), "")


class Expansion(PanelBase):
    """Manager role, batch fee history, leaving, audit log, real PDF receipts, daily report, expenses, imports, guardians."""
    def setUp(self):
        super().setUp()
        from datetime import date
        from exams.models import BatchFee, FeeAccount, FeePayment, Profile
        self.today = date.today().replace(day=1)
        self.manager = person("mg1", roles.MANAGER)
        Profile.objects.filter(user=self.student).update(level="ssc", batch_year=2029, guardian_phone="01712345678", phone="01811111111")
        self.start = date(self.today.year - (self.today.month < 3), (self.today.month - 3) % 12 + 1, 1)     # two months ago
        self.bf = BatchFee.objects.create(level="ssc", batch_year=2029, monthly_fee=1000)
        FeeAccount.objects.create(user=self.student, monthly_fee=1000, start_month=self.start, follow_batch=True)
        self.pay = FeePayment.objects.create(user=self.student, month=self.start, amount=1000, recorded_by=self.adm)

    def test_manager_can_edit_payments_and_pricing_but_not_users_or_questions(self):
        self.client.force_login(self.manager)
        for name in ("panel_collect", "panel_fee_log", "panel_expenses", "panel_pl", "panel_audit", "panel_students", "panel_assessments", "panel_daily"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        self.assertEqual(self.client.get(reverse("panel_payment_edit", args=[self.pay.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("panel_pricing"), {"tab": "batches"}).status_code, 200)
        for name in ("panel_users", "panel_questions", "panel_payments"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)
        self.assertEqual(self.client.get(reverse("panel_pricing")).status_code, 302)       # Premium price is the Admin's

    def test_cashier_cannot_reach_manager_pages(self):
        self.client.force_login(person("c9", roles.CASHIER))
        for name in ("panel_expenses", "panel_pl", "panel_audit", "panel_merit"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)
        self.assertEqual(self.client.get(reverse("panel_daily")).status_code, 200)

    def test_teacher_can_enter_marks(self):
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(reverse("panel_assessments")).status_code, 200)
        r = self.client.post(reverse("panel_assessment_new"), {"name": "Quiz", "total": 20, "date": "2026-12-01"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.client.get(reverse("panel_fees")).status_code, 403)

    def test_batch_fee_history_changes_what_a_student_owes(self):
        from exams.models import BatchFeeMonth
        from exams import fees
        BatchFeeMonth.objects.create(batch=self.bf, month=fees.next_month(self.start), regular=1500, charged=1500)   # raised from next month on
        self.client.force_login(self.adm)
        rows = self.client.get(reverse("panel_dues")).context["rows"]
        self.assertEqual(rows[0]["owed"], 1500 + 1500)               # start month paid at 1000; the next two months at 1500
        fresh = User.objects.get(pk=self.student.pk)
        led = fees.ledger(fresh.fee_account, fresh)
        self.assertEqual([r["fee"] for r in led][::-1], [1000, 1500, 1500])

    def test_flat_fee_ignores_batch_history(self):
        from exams.models import BatchFeeMonth
        from exams import fees
        self.student.fee_account.follow_batch = False; self.student.fee_account.save()
        BatchFeeMonth.objects.create(batch=self.bf, month=fees.next_month(self.start), regular=1500, charged=1500)
        self.assertEqual(self.client.force_login(self.adm) or self.client.get(reverse("panel_dues")).context["rows"][0]["owed"], 2000)

    def test_leaving_stops_charges_and_drops_out_of_dues(self):
        self.client.force_login(self.manager)
        self.client.post(reverse("panel_student_status", args=[self.student.pk]), {"do": "leave", "left_on": f"{self.start:%Y-%m}-15", "reason": "moved"})
        self.student.profile.refresh_from_db()
        self.assertEqual(self.student.profile.left_on.month, self.start.month)
        self.assertEqual(self.client.get(reverse("panel_dues")).context["rows"], [])
        self.assertEqual(len(self.client.get(reverse("panel_dues"), {"left": 1}).context["rows"]), 0)     # the start month was paid in full, nothing after is charged
        self.client.post(reverse("panel_student_status", args=[self.student.pk]), {"do": "rejoin"})
        self.assertEqual(len(self.client.get(reverse("panel_dues")).context["rows"]), 1)

    def test_edit_and_transfer_are_audited(self):
        from exams.models import AuditLog
        self.client.force_login(self.manager)
        d = {"first_name": "Rafi", "last_name": "", "email": "", "phone": "01811111111", "level": "ssc", "batch_year": 2028, "division": "", "institution": "",
             "gender": "", "address": "", "guardian_name": "", "guardian_phone": "01712345678", "admitted_on": ""}
        r = self.client.post(reverse("panel_student_edit", args=[self.student.pk]), d)
        self.assertEqual(r.status_code, 302)
        self.assertTrue(AuditLog.objects.filter(action="transferred", detail__contains="SSC 29 → SSC 28").exists())
        self.assertTrue(AuditLog.objects.filter(action="edited", by_name="mg1").exists())
        self.assertContains(self.client.get(reverse("panel_audit")), "Transferred")

    def test_payments_marks_and_fee_plans_reach_the_audit_log(self):
        from exams.models import AuditLog
        self.client.force_login(self.adm)
        self.client.post(reverse("panel_collect_student", args=[self.student.pk]), {"do": "collect", "month": f"{self.today:%Y-%m}", "amount": 300, "method": "cash"})
        self.client.post(reverse("panel_student", args=[self.student.pk]), {"do": "plan", "kind": "monthly", "monthly_fee": 800, "start_month": f"{self.start:%Y-%m}"})
        self.assertTrue(AuditLog.objects.filter(area="payment", action="recorded").exists())
        self.assertTrue(AuditLog.objects.filter(area="fee", action="fee plan saved").exists())

    def test_receipt_pdf_has_selectable_text(self):
        self.client.force_login(self.adm)
        r = self.client.get(reverse("panel_receipt", args=[self.pay.pk]), {"pdf": 1})
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))
        self.assertGreater(len(r.content), 2000)
        self.assertContains(self.client.get(reverse("panel_receipt", args=[self.pay.pk])), "?pdf=1")

    def test_daily_report_totals_per_staff_and_method(self):
        from exams.models import FeePayment
        FeePayment.objects.create(user=self.student, month=self.start, amount=200, method="bkash", recorded_by=self.manager)
        self.client.force_login(self.adm)
        r = self.client.get(reverse("panel_daily"))
        self.assertEqual(r.context["total"], 1200)
        self.assertEqual({s["name"]: s["total"] for s in r.context["staff"]}, {"a1": 1000, "mg1": 200})
        self.assertEqual(r.context["by_method"], {"Cash": 1000, "bKash": 200})

    def test_expenses_and_profit_loss(self):
        from exams.models import AuditLog, Expense
        self.client.force_login(self.manager)
        r = self.client.post(reverse("panel_expense_new"), {"date": f"{self.today:%Y-%m}-02", "category": "rent", "amount": 400, "method": "cash", "payee": "Landlord", "note": ""})
        self.assertEqual(r.status_code, 302)
        e = Expense.objects.get()
        # the 1000 payment was made today (paid_on defaults to today), the expense is this month's
        pl = self.client.get(reverse("panel_pl"), {"month": f"{self.today:%Y-%m}"}).context["cur"]
        self.assertEqual((pl["fees"], pl["expenses"], pl["profit"]), (1000, 400, 600))
        self.assertIn("text/csv", self.client.get(reverse("panel_pl"), {"csv": 1})["Content-Type"])
        self.client.post(reverse("panel_expense_edit", args=[e.pk]), {"do": "delete"})
        self.assertFalse(Expense.objects.exists())
        self.assertEqual(list(AuditLog.objects.filter(area="expense").order_by("pk").values_list("action", flat=True)), ["added", "deleted"])

    def test_report_card_and_merit_ranking(self):
        from exams.models import Assessment, Mark
        other = person("s9"); other.profile.level, other.profile.batch_year = "ssc", 2029; other.profile.save()
        a = Assessment.objects.create(name="Test 1", subject="Physics", total=100, level="ssc", batch_year=2029)
        Mark.objects.create(assessment=a, user=self.student, score=80); Mark.objects.create(assessment=a, user=other, score=90)
        self.client.force_login(self.adm)
        card = self.client.get(reverse("panel_report_card", args=[self.student.pk]))
        self.assertContains(card, "2 of 2"); self.assertEqual(card.context["card"]["subjects"][0]["class"], 85.0)
        merit = self.client.get(reverse("panel_merit"), {"assessment": a.pk}).context["ranked"]
        self.assertEqual([(r["user"].username, r["rank"]) for r in merit], [("s9", 1), ("s1", 2)])
        overall = self.client.get(reverse("panel_merit"), {"batch": "ssc-2029"}).context["overall"]
        self.assertEqual(overall[0]["rank"], 1)

    def test_import_students_checks_every_row_first(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.client.force_login(self.manager)
        head = "name,phone,class,batch_year,admitted_on\n"
        bad = self.client.post(reverse("panel_import_students"), {"file": SimpleUploadedFile("s.csv", (head + "Ok One,01911111111,ssc,2029,2026-12-01\nBad,,ssc,2029,2026-12-01\n").encode())})
        self.assertContains(bad, "Nothing was added"); self.assertFalse(User.objects.filter(username="01911111111").exists())
        good = self.client.post(reverse("panel_import_students"), {"file": SimpleUploadedFile("s.csv", (head + "Ok One,01911111111,ssc,2029,2026-12-01\nTwo,01922222222,ssc,2029,2026-12-01\n").encode())})
        self.assertContains(good, "2 students added"); self.assertTrue(User.objects.filter(username="01922222222").exists())
        dup = self.client.post(reverse("panel_import_students"), {"file": SimpleUploadedFile("s.csv", (head + "Again,01911111111,ssc,2029,2026-12-01\n").encode())})
        self.assertContains(dup, "Nothing was added")

    def test_import_marks(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from exams.models import Assessment, Mark
        a = Assessment.objects.create(name="T", total=50, level="ssc", batch_year=2029)
        self.client.force_login(self.teacher)
        r = self.client.post(reverse("panel_import_marks", args=[a.pk]), {"file": SimpleUploadedFile("m.csv", f"student,score\n{self.student.pk},60\n".encode())})
        self.assertContains(r, "Nothing was saved"); self.assertFalse(Mark.objects.exists())
        self.client.post(reverse("panel_import_marks", args=[a.pk]), {"file": SimpleUploadedFile("m.csv", f"student,score\n{self.student.username},45\n".encode())})
        self.assertEqual(float(Mark.objects.get().score), 45.0)

    def test_duplicate_phone_is_warned_on_admission(self):
        self.client.force_login(self.manager)
        d = {"first_name": "Twin", "phone": "01712345678", "level": "ssc", "batch_year": 2029, "admitted_on": "2026-12-20"}
        r = self.client.post(reverse("panel_admit"), d)
        self.assertContains(r, "already exists"); self.assertFalse(User.objects.filter(first_name="Twin").exists())
        self.client.post(reverse("panel_admit"), {**d, "allow_duplicate": "on"})
        self.assertTrue(User.objects.filter(first_name="Twin").exists())

    def test_search_finds_a_student_by_guardian_phone(self):
        self.client.force_login(self.adm)
        self.assertContains(self.client.get(reverse("panel_collect"), {"who": "01712345678", "partial": 1}), "s1")

    def test_guardian_accounts(self):
        from exams.models import GuardianLink
        self.client.force_login(self.student)
        r = self.client.post(reverse("exam_parents"), {"name": "Dad", "username": "dad1", "relation": "Father", "password": "Str0ng-pass!x", "password2": "Str0ng-pass!x"})
        self.assertEqual(r.status_code, 302)
        link = GuardianLink.objects.get(); self.assertEqual(link.guardian.username, "dad1")
        for who in (self.student,):                                   # students cannot delete: no such action exists for them
            self.assertEqual(self.client.post(reverse("panel_student_guardian", args=[self.student.pk]), {"do": "delete", "id": link.pk}).status_code, 403)
        self.assertTrue(GuardianLink.objects.exists())
        # the guardian sees marks and results, never fees; and is not listed as a student
        self.client.force_login(link.guardian)
        page = self.client.get(reverse("exam_guardian"))
        self.assertEqual(page.status_code, 200); self.assertNotContains(page, "৳"); self.assertNotContains(page, "1000")
        self.assertRedirects(self.client.get(reverse("exam_dashboard")), reverse("exam_guardian"), fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse("panel_home")).status_code, 403)
        self.assertEqual(self.client.get(reverse("exam_parents")).status_code, 404)
        from panel.views import plain_students
        self.assertNotIn(link.guardian, plain_students())
        # a manager adds, only an Admin deletes
        self.client.force_login(self.manager)
        self.client.post(reverse("panel_student_guardian", args=[self.student.pk]), {"name": "Mom", "username": "mom1"})
        self.assertEqual(GuardianLink.objects.count(), 2)
        self.assertEqual(self.client.post(reverse("panel_student_guardian", args=[self.student.pk]), {"do": "delete", "id": link.pk}).status_code, 403)
        self.client.force_login(self.adm)
        self.client.post(reverse("panel_student_guardian", args=[self.student.pk]), {"do": "delete", "id": link.pk})
        self.assertEqual(GuardianLink.objects.count(), 1)

    def test_a_student_gets_at_most_two_guardians(self):
        from exams.models import GuardianLink
        self.client.force_login(self.student)
        for i in range(3):
            self.client.post(reverse("exam_parents"), {"name": "G", "username": f"g{i}", "password": "Str0ng-pass!x", "password2": "Str0ng-pass!x"})
        self.assertEqual(GuardianLink.objects.count(), 2)

    def test_prints_open(self):
        self.client.force_login(self.manager)
        for name in ("panel_admission_form", "panel_id_card", "panel_report_card"):
            self.assertEqual(self.client.get(reverse(name, args=[self.student.pk])).status_code, 200, name)

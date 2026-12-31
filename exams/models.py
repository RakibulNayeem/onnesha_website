import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

OPTION_KEYS = ("a", "b", "c", "d")

# Which exam references students see on a question: board papers ("ঢা. বো.'২৩", "ঢা’২১", "কু, চ, ব, রা’১৮"),
# university admission tests with their session ("BUET'10-11", "RU 23-24", "বুয়েট’১০-১১") and school or
# college test papers ("ভিকারুননিসা নূন স্কুল এন্ড কলেজ"). Anything else (guide and question-bank books,
# "মূল বইয়ের প্রশ্ন", "সম্ভাব্য প্রশ্ন") is never shown.
_BOARD_REF = re.compile(r"বো[.'’]|বোর্ড|^(?:(?:ঢা|রা|য|কু|চ|ব|সি|দি|ম|মা|মাদ্রাসা)\.?\s*,?\s*)+['’]\s*[০-৯0-9]")
_UNI_REF = re.compile(r"^[^\s'’]+\.?\s*['’ ]\s*[০-৯0-9]{2}\s*-\s*[০-৯0-9]{2}"           # any name with a session
                      r"|^(?:[A-Z]{2,}[a-zA-Z]*|ঢাবি|জাবি|রাবি|চবি|খুবি|ইবি|শাবিপ্রবি|বুয়েট|রুয়েট|কুয়েট|চুয়েট)\s*['’]\s*[০-৯0-9]{2}")
_SCHOOL_REF = re.compile(r"স্কুল|কলেজ|বিদ্যালয়|বিদ্যাপীঠ|একাডেমি|মাদ্রাসা|মাদরাসা|ইনস্টিটিউট|School|College|Academy", re.I)
_BOOK_WORDS = re.compile(r"গাইড|প্রশ্নব্যাংক|বই|উদ্ভাস|নিউটন|অন্বেষা|পাঞ্জেরী|লেকচার|অনুশীলন|মডেল টেস্ট|প্র্যাকটিস")
SHOWN_SOURCE_KINDS = ("board", "university", "school", "madrasa", "job")


class Track(models.Model):
    """A stream a student prepares for: SSC, HSC, University admission, BCS..."""
    KINDS = [("academic", "একাডেমিক"), ("admission", "ভর্তি"), ("job", "চাকরি")]
    name = models.CharField(max_length=100)
    slug = models.SlugField(unique=True)
    kind = models.CharField(max_length=10, choices=KINDS, default="academic")
    order = models.PositiveSmallIntegerField(default=0)

    # Top-to-bottom position of the known tracks; the importers create tracks without an order.
    DEFAULT_ORDER = {"hsc": 1, "ssc": 2, "c8": 3, "c7": 4, "c6": 5, "admission": 6, "job": 7}

    class Meta:
        ordering = ["order", "name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.order:
            self.order = self.DEFAULT_ORDER.get(self.slug, 0)
        super().save(*args, **kwargs)


class Subject(models.Model):
    track = models.ForeignKey(Track, on_delete=models.CASCADE, related_name="subjects")
    name = models.CharField(max_length=100)

    class Meta:
        ordering = ["track__order", "name"]
        unique_together = [("track", "name")]

    def __str__(self):
        return f"{self.name} ({self.track.name})"


class Chapter(models.Model):
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE, related_name="chapters")
    name = models.CharField(max_length=150)
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["subject", "order", "name"]
        unique_together = [("subject", "name")]

    def __str__(self):
        return f"{self.subject.name} - {self.name}"


class Source(models.Model):
    """Where a question came from: 'Dhaka University 2022-23', 'Dhaka Board 2023'."""
    KINDS = [("university", "বিশ্ববিদ্যালয়"), ("board", "বোর্ড"), ("school", "স্কুল"), ("madrasa", "মাদ্রাসা"), ("job", "চাকরি"), ("other", "অন্যান্য")]
    name = models.CharField(max_length=150, unique=True)
    kind = models.CharField(max_length=12, choices=KINDS, default="university", db_index=True)
    year = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Exam year, for boards and past papers.")
    logo = models.CharField(
        max_length=120, blank=True,
        help_text="File name inside static/img/logos/ (e.g. buet.png). Leave blank for a letter badge.")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Figure(models.Model):
    """The picture a question refers to. Kept in the database because the web host's disk is temporary,
    in its own table so that question lists never load the bytes; questions on one diagram share a row."""
    data = models.BinaryField()
    content_type = models.CharField(max_length=30)
    digest = models.CharField(max_length=64, unique=True, help_text="SHA-256 of the file.")

    def __str__(self):
        return f"Picture {self.pk}"


class Question(models.Model):
    MCQ, CQ, SQ, NUM = "mcq", "cq", "sq", "num"
    TYPES = [(MCQ, "MCQ"), (CQ, "CQ"), (SQ, "SQ"), (NUM, "Numerical")]
    DRAFT, APPROVED = "draft", "approved"
    STATUSES = [(DRAFT, "Draft - needs review"), (APPROVED, "Approved")]

    subject = models.ForeignKey(Subject, on_delete=models.PROTECT, related_name="questions")
    chapter = models.ForeignKey(Chapter, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="questions")
    source = models.ForeignKey(Source, null=True, blank=True, on_delete=models.SET_NULL,
                               related_name="questions")
    qtype = models.CharField("type", max_length=3, choices=TYPES, default=MCQ)
    text = models.TextField("question / CQ stem")  # SQ / Numerical: the question; its solution goes in `explanation`
    option_a = models.CharField(max_length=500, blank=True)
    option_b = models.CharField(max_length=500, blank=True)
    option_c = models.CharField(max_length=500, blank=True)
    option_d = models.CharField(max_length=500, blank=True)
    correct = models.CharField(max_length=1, blank=True,
                               choices=[(k, k.upper()) for k in OPTION_KEYS])
    explanation = models.TextField(blank=True)
    figure = models.ForeignKey(Figure, null=True, blank=True, on_delete=models.PROTECT, related_name="questions")
    refs = models.CharField("exam references", max_length=200, blank=True,
                            help_text="Where it appeared, as printed in the book, e.g. ঢা. বো.'২৩; ব. বো.'২২")
    # CQ only: [{"q": "...", "marks": 1, "answer": "..."}, ...]
    parts = models.JSONField(default=list, blank=True)
    reserved = models.BooleanField(
        default=False, db_index=True,
        help_text="Held back for self-test exams: not shown in the question bank, practice or CQ pages.")
    status = models.CharField(max_length=10, choices=STATUSES, default=DRAFT, db_index=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                               on_delete=models.SET_NULL, related_name="questions")
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        permissions = [("approve_question", "Can approve (publish) questions")]

    def __str__(self):
        return self.text[:80]

    @property
    def exam_tag(self):
        """The 'where it appeared' tag for students: only board, university and school/college exams."""
        refs = [p.strip() for p in self.refs.split(";")]
        keep = [p for p in refs if p and (_BOARD_REF.search(p) or _UNI_REF.search(p)
                                          or (_SCHOOL_REF.search(p) and not _BOOK_WORDS.search(p)))]
        if keep:
            return "; ".join(keep)
        if not self.refs.strip() and self.source_id and self.source.kind in SHOWN_SOURCE_KINDS:
            return self.source.name
        return ""

    @property
    def options(self):
        return [(k, getattr(self, f"option_{k}")) for k in OPTION_KEYS]

    def problems(self):
        """Reasons this question is not fit to show students (empty = ok)."""
        out = []
        if self.qtype == self.MCQ:
            if not all(v.strip() for _, v in self.options):
                out.append("needs four options")
            if self.correct not in OPTION_KEYS:
                out.append("needs a correct answer")
        elif self.qtype == self.CQ and not self.parts:
            out.append("needs at least one part")
        return out

    def clean(self):
        if self.status == self.APPROVED and self.problems():
            raise ValidationError("Cannot approve: " + ", ".join(self.problems()))
        if self.chapter_id and self.subject_id and self.chapter.subject_id != self.subject_id:
            raise ValidationError("Chapter does not belong to that subject.")


class Exam(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name="exams")
    title = models.CharField(max_length=200)
    duration_minutes = models.PositiveSmallIntegerField()
    negative = models.FloatField(default=0)  # marks lost per wrong answer
    created = models.DateTimeField(default=timezone.now)
    submitted_at = models.DateTimeField(null=True, blank=True)
    correct = models.PositiveSmallIntegerField(default=0)
    wrong = models.PositiveSmallIntegerField(default=0)
    skipped = models.PositiveSmallIntegerField(default=0)
    score = models.FloatField(default=0)

    class Meta:
        ordering = ["-created"]

    @property
    def deadline(self):
        return self.created + timezone.timedelta(minutes=self.duration_minutes)

    @property
    def total(self):
        return self.correct + self.wrong + self.skipped

    @property
    def percent(self):
        return round(100 * self.correct / self.total) if self.total else 0

    def submit(self, answers):
        """Grade `answers` ({question_id: 'a'..'d'}) and close the exam. Only MCQs are marked: CQ and SQ
        items are written on paper and checked by the student against the model answers on the result
        page, so they never count towards the score, accuracy or points."""
        rows = [r for r in self.items.select_related("question") if r.question.qtype == Question.MCQ]
        for row in rows:
            row.chosen = answers.get(row.question_id, "")
            row.is_correct = (row.chosen == row.question.correct) if row.chosen else None
        ExamQuestion.objects.bulk_update(rows, ["chosen", "is_correct"])
        self.correct = sum(r.is_correct is True for r in rows)
        self.wrong = sum(r.is_correct is False for r in rows)
        self.skipped = len(rows) - self.correct - self.wrong
        self.score = self.correct - self.negative * self.wrong
        self.submitted_at = timezone.now()
        self.save()


class ExamQuestion(models.Model):
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name="items")
    question = models.ForeignKey(Question, on_delete=models.PROTECT)
    order = models.PositiveSmallIntegerField()
    chosen = models.CharField(max_length=1, blank=True)
    is_correct = models.BooleanField(null=True)

    class Meta:
        ordering = ["order"]


class Profile(models.Model):
    """Extra account details. The role itself comes from the user's group (see roles.py)."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile")
    phone = models.CharField(max_length=20, blank=True)
    institution = models.CharField("school / college", max_length=120, blank=True)
    target = models.ForeignKey(Track, null=True, blank=True, on_delete=models.SET_NULL,
                               verbose_name="preparing for")
    birth_date = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=1, blank=True, choices=[("m", "ছাত্র"), ("f", "ছাত্রী"), ("o", "অন্যান্য")])
    address = models.CharField(max_length=200, blank=True)
    # What the student is studying for. It decides which bank tabs they see (see bank_tabs).
    LEVELS = [("c6", "ক্লাস ৬"), ("c7", "ক্লাস ৭"), ("c8", "ক্লাস ৮"), ("ssc", "এসএসসি"),
              ("dakhil", "দাখিল"), ("hsc", "এইচএসসি / অ্যাডমিশন"), ("alim", "আলিম")]
    DIVISIONS = [("science", "বিজ্ঞান"), ("humanities", "মানবিক"), ("commerce", "ব্যবসায় শিক্ষা")]
    level = models.CharField(max_length=6, blank=True, choices=LEVELS)
    division = models.CharField(max_length=10, blank=True, choices=DIVISIONS)
    batch_year = models.PositiveSmallIntegerField(null=True, blank=True)
    # Filled in by staff when a student is admitted to an offline batch (see panel.views.admit_student).
    guardian_name = models.CharField(max_length=120, blank=True)
    guardian_phone = models.CharField(max_length=20, blank=True)
    admitted_on = models.DateField(null=True, blank=True)
    # Set when the student stops coming. They stop being charged after that month and drop out of the dues.
    left_on = models.DateField("left the batch on", null=True, blank=True)
    left_reason = models.CharField(max_length=200, blank=True)

    @property
    def uses_division(self):
        return self.level in ("ssc", "dakhil", "hsc", "alim")

    @property
    def bank_tabs(self):
        """Bank tabs this student sees: university/job institutions only matter after school."""
        return ("subject", "institution") if self.level in ("", "hsc") else ("subject",)

    # The academic track each class studies (Dakhil follows SSC, Alim follows HSC).
    OWN_TRACK = {"c6": "c6", "c7": "c7", "c8": "c8", "ssc": "ssc", "dakhil": "ssc", "hsc": "hsc", "alim": "hsc"}

    @property
    def bank_tracks_excluded(self):
        """Academic tracks hidden from the subject bank: a student sees only their own class's track
        (an SSC student does not see HSC or Class 7 content, and so on). Nothing is hidden for an unset class."""
        own = self.OWN_TRACK.get(self.level)
        return [t for t in sorted(set(self.OWN_TRACK.values())) if t != own] if own else []

    def __str__(self):
        return f"Profile of {self.user}"



class PremiumPlan(models.Model):
    """The one editable Premium price (a single row, edited in the admin panel)."""
    price = models.PositiveIntegerField("offer price (৳, one year)", default=199)
    original_price = models.PositiveIntegerField("original price (৳)", default=499,
                                                 help_text="Shown struck through while the offer is on.")
    offer_on = models.BooleanField("limited-time offer", default=True,
                                   help_text="On: students pay the offer price. Off: they pay the original price.")

    offer_ends = models.DateTimeField("offer ends at", null=True, blank=True,
                                      help_text="Optional. If set, the site counts down to this time and the offer stops then. Leave empty for an open-ended offer.")

    class Meta:
        verbose_name = "Premium price"
        verbose_name_plural = "Premium price"

    def __str__(self):
        return f"৳{self.price} (was ৳{self.original_price})" if self.offer_on else f"৳{self.original_price}"


class Subscription(models.Model):
    """A Premium purchase. Students pay by mobile banking and submit the transaction id;
    an admin approves it, which starts the year (see plans.py)."""
    METHODS = [("bkash", "bKash"), ("nagad", "Nagad"), ("rocket", "Rocket")]
    PENDING, ACTIVE, REJECTED = "pending", "active", "rejected"
    STATUSES = [(PENDING, "Waiting for approval"), (ACTIVE, "Active"), (REJECTED, "Rejected")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="subscriptions")
    method = models.CharField(max_length=10, choices=METHODS)
    sender_number = models.CharField(max_length=20)
    txn_id = models.CharField("transaction id", max_length=40, blank=True)
    amount = models.PositiveIntegerField(default=199)
    status = models.CharField(max_length=10, choices=STATUSES, default=PENDING, db_index=True)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True, db_index=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created"]
        constraints = [models.UniqueConstraint(fields=["txn_id"], condition=~models.Q(txn_id=""),
                                               name="unique_txn_when_given")]

    def __str__(self):
        return f"{self.user} - {self.get_status_display()} ({self.txn_id or 'no id'})"


class PaymentProof(models.Model):
    """The receipt screenshot or PDF for a payment. Kept in the database because the web host's disk
    is temporary; separate from Subscription so lists of payments never load the file bytes."""
    subscription = models.OneToOneField(Subscription, on_delete=models.CASCADE, related_name="proof")
    data = models.BinaryField()
    content_type = models.CharField(max_length=30)
    filename = models.CharField(max_length=120, blank=True)


class Friendship(models.Model):
    """A friend request (pending) that becomes a friendship once the other student accepts."""
    PENDING, ACCEPTED = "pending", "accepted"
    from_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="friend_requests_sent")
    to_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="friend_requests_received")
    status = models.CharField(max_length=10, default=PENDING, db_index=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["from_user", "to_user"], name="one_request_per_pair"),
                       models.CheckConstraint(check=~models.Q(from_user=models.F("to_user")), name="no_self_friend")]
        ordering = ["-created"]

    def __str__(self):
        return f"{self.from_user} -> {self.to_user} ({self.status})"


# ---- fees and marks: entered by admins in the panel -------------------------------------------
# Fees are private to staff (Admin and above): no student-facing view or template may read them.
class FeeAccount(models.Model):
    """What a student owes each month for classes (separate from the Premium subscription)."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="fee_account")
    monthly_fee = models.PositiveIntegerField("monthly fee (৳)", default=0, help_text="0 means no fee is charged.")
    start_month = models.DateField("first month charged", help_text="Fees count from this month.")
    note = models.CharField(max_length=200, blank=True, help_text="E.g. a waiver or a sibling discount.")
    # A student either pays a fee every month, or one single admission fee and is left out of the monthly dues.
    MONTHLY, ONE_TIME = "monthly", "onetime"
    kind = models.CharField(max_length=8, default=MONTHLY, choices=[(MONTHLY, "Monthly fee"), (ONE_TIME, "One-time admission fee")])
    one_time_fee = models.PositiveIntegerField("admission fee (৳)", default=0)
    # True: the fee for each month comes from the batch's month-by-month fee history (monthly_fee is the fallback for
    # months before the history starts). False: a flat personal fee, e.g. a waiver.
    follow_batch = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.user}: ৳{self.monthly_fee}/month"


class FeePayment(models.Model):
    """One payment received for one month. Never deleted: a mistake is voided so the history stays."""
    METHODS = [("cash", "Cash"), ("bkash", "bKash"), ("nagad", "Nagad"), ("rocket", "Rocket"), ("bank", "Bank")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="fee_payments")
    month = models.DateField(help_text="Always the 1st of the month this payment covers.")
    amount = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    paid_on = models.DateField(default=timezone.localdate)
    method = models.CharField(max_length=10, choices=METHODS, default="cash")
    reference = models.CharField("transaction / receipt no.", max_length=40, blank=True)
    note = models.CharField(max_length=200, blank=True)
    purpose = models.CharField(max_length=9, default="monthly", choices=[("monthly", "Monthly fee"), ("admission", "Admission fee")])
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    voided = models.BooleanField(default=False)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-month", "-created"]
        indexes = [models.Index(fields=["month", "voided"])]

    def __str__(self):
        return f"{self.user} {self.month:%b %Y} ৳{self.amount}"


class Assessment(models.Model):
    """A class test or exam that an admin enters marks for."""
    name = models.CharField(max_length=120)
    subject = models.CharField(max_length=100, blank=True)
    date = models.DateField(default=timezone.localdate)
    total = models.PositiveIntegerField("total marks", default=100)
    pass_marks = models.PositiveIntegerField(null=True, blank=True)
    level = models.CharField("class", max_length=6, blank=True, choices=Profile.LEVELS,
                             help_text="Only students of this class are listed for entry. Empty: all students.")
    batch_year = models.PositiveSmallIntegerField(null=True, blank=True)
    published = models.BooleanField(default=False, help_text="Students see marks only after you publish.")
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-pk"]

    def __str__(self):
        return f"{self.name} ({self.date})"


class Mark(models.Model):
    assessment = models.ForeignKey(Assessment, on_delete=models.CASCADE, related_name="marks")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="marks")
    score = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    absent = models.BooleanField(default=False)
    remark = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["assessment", "user"], name="one_mark_per_student")]

    def __str__(self):
        return f"{self.user} {self.assessment}: {'absent' if self.absent else self.score}"


class BatchFee(models.Model):
    """The monthly fee of one offline batch (a class and its exam year, e.g. SSC 29), with an optional offer.
    Staff-only, like all class fees. A student's own fee (FeeAccount) starts from this when it is first set."""
    level = models.CharField("class", max_length=6, choices=Profile.LEVELS)
    batch_year = models.PositiveSmallIntegerField("batch year (exam year)", help_text="E.g. 2029 for SSC 29.")
    monthly_fee = models.PositiveIntegerField("regular monthly fee (৳)")
    offer_fee = models.PositiveIntegerField("offer fee (৳)", null=True, blank=True)
    offer_on = models.BooleanField("offer running", default=False)
    offer_ends = models.DateField("offer ends on", null=True, blank=True, help_text="Optional. After this day the regular fee applies.")
    admission_on = models.BooleanField("one-time admission fee", default=False,
                                       help_text="Tick if this batch also has a one-time admission fee.")
    admission_fee = models.PositiveIntegerField("admission fee (৳)", null=True, blank=True)
    running = models.BooleanField("running offline", default=True)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-running", "level", "-batch_year"]
        constraints = [models.UniqueConstraint(fields=["level", "batch_year"], name="one_fee_per_batch")]

    @property
    def offer_active(self):
        return bool(self.offer_on and self.offer_fee is not None and self.offer_fee < self.monthly_fee
                    and (not self.offer_ends or self.offer_ends >= timezone.localdate()))

    @property
    def effective_fee(self):
        """What a student of this batch is charged now."""
        return self.offer_fee if self.offer_active else self.monthly_fee

    def __str__(self):
        return f"{self.get_level_display()} {self.batch_year}: ৳{self.effective_fee}"


class BatchFeeMonth(models.Model):
    """What a batch's fee was in one month, kept so old months can be looked up after the fee changes."""
    batch = models.ForeignKey(BatchFee, on_delete=models.CASCADE, related_name="history")
    month = models.DateField(help_text="Always the 1st of the month.")
    regular = models.PositiveIntegerField("regular fee (৳)")
    charged = models.PositiveIntegerField("fee charged (৳)", help_text="The offer fee if an offer was on, else the regular fee.")
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-month"]
        constraints = [models.UniqueConstraint(fields=["batch", "month"], name="one_row_per_batch_month")]

    def __str__(self):
        return f"{self.batch} {self.month:%b %Y}: ৳{self.charged}"


class FeeLog(models.Model):
    """Who did what to a fee payment, kept even after the payment is deleted (so it stores no link to the payment)."""
    ACTIONS = [("recorded", "Recorded"), ("edited", "Edited"), ("voided", "Voided"), ("restored", "Restored"), ("deleted", "Deleted")]
    payment_id = models.PositiveIntegerField(db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    student_name = models.CharField(max_length=150)
    action = models.CharField(max_length=9, choices=ACTIONS)
    amount = models.PositiveIntegerField()
    month = models.DateField(null=True)
    detail = models.CharField(max_length=500, blank=True)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    by_name = models.CharField(max_length=150)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-at", "-pk"]

    def __str__(self):
        return f"{self.by_name} {self.action} R{self.payment_id:05d}"


# ---- the wider audit log, guardians and expenses ---------------------------------------------------
class AuditLog(models.Model):
    """Who did what, kept even if the person or the thing they changed is later deleted (names are stored as text)."""
    at = models.DateTimeField(auto_now_add=True, db_index=True)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    by_name = models.CharField(max_length=150)
    area = models.CharField(max_length=20, db_index=True)           # student, fee, payment, marks, guardian, expense, pricing
    action = models.CharField(max_length=40)
    target = models.CharField(max_length=200, blank=True)
    target_id = models.PositiveIntegerField(null=True, blank=True)
    detail = models.CharField(max_length=800, blank=True)

    class Meta:
        ordering = ["-at", "-pk"]

    def __str__(self):
        return f"{self.by_name} {self.action} {self.target}"


class GuardianLink(models.Model):
    """A parent's own sign-in for one student. Students and staff can add one; only an Admin can remove it.
    A guardian sees the student's profile, marks and test results, never fees or payments."""
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="guardians")
    guardian = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="guardian_of")
    relation = models.CharField(max_length=30, blank=True)
    added_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.guardian} guards {self.student}"


class Expense(models.Model):
    """Money the centre spends: rent, teacher salaries and so on. Staff-only, for profit and loss."""
    CATEGORIES = [("rent", "Rent"), ("salary", "Salaries"), ("utilities", "Utilities"), ("supplies", "Supplies & printing"),
                  ("marketing", "Marketing"), ("maintenance", "Maintenance"), ("other", "Other")]
    date = models.DateField(default=timezone.localdate)
    category = models.CharField(max_length=12, choices=CATEGORIES, default="other")
    amount = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    payee = models.CharField("paid to", max_length=120, blank=True, help_text="E.g. the teacher or landlord.")
    method = models.CharField(max_length=10, choices=FeePayment.METHODS, default="cash")
    note = models.CharField(max_length=200, blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-pk"]

    def __str__(self):
        return f"{self.get_category_display()} ৳{self.amount} {self.date}"

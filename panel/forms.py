from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password

from exams import roles
from exams.models import Assessment, BatchFee, Expense, Profile, Chapter, FeeAccount, FeePayment, PremiumPlan, Question, Source, Subject, Track

User = get_user_model()
PARTS = range(1, 5)          # a creative question has up to four parts (ক খ গ ঘ)


class QuestionForm(forms.ModelForm):
    class Meta:
        model = Question
        fields = ["qtype", "subject", "chapter", "source", "text", "option_a", "option_b", "option_c",
                  "option_d", "correct", "explanation", "refs", "reserved"]
        widgets = {"text": forms.Textarea(attrs={"rows": 5}), "explanation": forms.Textarea(attrs={"rows": 3}),
                   "correct": forms.RadioSelect}
        labels = {"qtype": "Type", "text": "Question (or CQ stem)", "refs": "Where it appeared",
                  "option_a": "ক  (a)", "option_b": "খ  (b)", "option_c": "গ  (c)", "option_d": "ঘ  (d)",
                  "correct": "Correct option", "source": "Question bank",
                  "reserved": "Hold back for exams"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["chapter"].required = False
        self.fields["chapter"].queryset = Chapter.objects.select_related("subject")
        self.fields["source"].required = False
        self.fields["correct"].choices = [(k, k.upper()) for k in "abcd"]
        self.fields["correct"].required = False
        self.fields["refs"].help_text = ""
        self.fields["refs"].widget.attrs["placeholder"] = "e.g. ঢা. বো.'২৩; ব. বো.'২২"
        parts = (self.instance.parts if self.instance.pk else []) or []
        for i in PARTS:
            p = parts[i - 1] if i <= len(parts) else {}
            self.fields[f"p{i}_q"] = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}), initial=p.get("q", ""))
            self.fields[f"p{i}_marks"] = forms.IntegerField(required=False, min_value=0, initial=p.get("marks", i))
            self.fields[f"p{i}_answer"] = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}), initial=p.get("answer", ""))

    def part_rows(self):
        """[(number, question field, marks field, answer field), ...] for the template."""
        return [(i, self[f"p{i}_q"], self[f"p{i}_marks"], self[f"p{i}_answer"]) for i in PARTS]

    def clean(self):
        d = super().clean()
        subj, ch = d.get("subject"), d.get("chapter")
        if ch and subj and ch.subject_id != subj.id:
            self.add_error("chapter", "That chapter belongs to a different subject.")
        self.parts = []
        if d.get("qtype") in (Question.CQ, Question.SQ, Question.NUM):
            for i in PARTS if d["qtype"] == Question.CQ else ():
                q = (d.get(f"p{i}_q") or "").strip()
                if q:
                    part = {"q": q, "marks": d.get(f"p{i}_marks") or 0, "answer": (d.get(f"p{i}_answer") or "").strip()}
                    old = self.instance.parts or []
                    if i <= len(old) and old[i - 1].get("label"):     # keep a গ / ঘ letter through edits
                        part["label"] = old[i - 1]["label"]
                    self.parts.append(part)
            for k in ("option_a", "option_b", "option_c", "option_d", "correct"):
                d[k] = ""
        else:
            if d.get("correct") and not all((d.get(f"option_{x}") or "").strip() for x in "abcd"):
                self.add_error("correct", "Fill in all four options before choosing the correct one.")
        return d


class ContentForm(forms.ModelForm):
    """Tracks, subjects, chapters and banks share this; `Meta.model` is set per kind in views."""


def content_form(model, fields):
    meta = type("Meta", (), {"model": model, "fields": fields})
    return type(f"{model.__name__}Form", (ContentForm,), {"Meta": meta})


CONTENT = {
    "tracks": (Track, ["name", "slug", "kind", "order"], "Tracks", "A stream such as SSC, HSC, Admission or Job."),
    "subjects": (Subject, ["track", "name"], "Subjects", "A subject inside a track."),
    "chapters": (Chapter, ["subject", "name", "order"], "Chapters", "A chapter of a subject, in book order."),
    "banks": (Source, ["name", "kind", "year", "logo"], "Question banks", "A board and year, a university or an exam a question came from."),
}


class UserForm(forms.Form):
    username = forms.CharField(max_length=150)
    email = forms.EmailField(required=False)
    first_name = forms.CharField(max_length=150, required=False)
    last_name = forms.CharField(max_length=150, required=False)
    role = forms.ChoiceField()
    is_active = forms.BooleanField(required=False, initial=True, label="Active (can sign in)")
    password = forms.CharField(required=False, widget=forms.PasswordInput(render_value=False), label="Password")

    def __init__(self, *args, actor, instance=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance = instance
        self.fields["role"].choices = [("student" if k is None else k, v) for k, v in roles.assignable_roles(actor)]
        if instance:
            self.fields["password"].label = "New password (leave blank to keep the current one)"
            self.fields["username"].disabled = True
            # Always set: a disabled field takes its value from `initial`, even on a submitted form.
            for f in ("username", "email", "first_name", "last_name", "is_active"):
                self.initial[f] = getattr(instance, f)
            self.initial["role"] = roles.role(instance) or "student"
        else:
            self.fields["password"].required = True

    def clean_username(self):
        u = self.cleaned_data["username"].strip()
        if not self.instance and User.objects.filter(username__iexact=u).exists():
            raise forms.ValidationError("That username is taken.")
        return u

    def clean_password(self):
        pw = self.cleaned_data["password"]
        if pw:
            validate_password(pw)
        return pw

    def save(self):
        d = self.cleaned_data
        u = self.instance or User(username=d["username"])
        u.email, u.first_name, u.last_name, u.is_active = d["email"], d["first_name"], d["last_name"], d["is_active"]
        if d["password"]:
            u.set_password(d["password"])
        u.save()
        roles.apply_role(u, None if d["role"] == "student" else d["role"])
        return u


class PremiumPlanForm(forms.ModelForm):
    class Meta:
        model = PremiumPlan
        fields = ["price", "original_price", "offer_on", "offer_ends"]
        widgets = {"offer_ends": forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"})}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["offer_ends"].input_formats = ["%Y-%m-%dT%H:%M"]

    def clean(self):
        d = super().clean()
        if d.get("offer_on") and d.get("price") is not None and d.get("original_price") is not None and d["price"] >= d["original_price"]:
            self.add_error("price", "The offer price must be lower than the original price.")
        return d


def _month_field(label):
    return forms.DateField(label=label, input_formats=["%Y-%m"], widget=forms.DateInput(format="%Y-%m", attrs={"type": "month"}))


class FeeAccountForm(forms.ModelForm):
    start_month = _month_field("First month charged")

    class Meta:
        model = FeeAccount
        fields = ["kind", "monthly_fee", "one_time_fee", "start_month", "follow_batch", "note"]
        labels = {"kind": "Fee type", "follow_batch": "Follow the batch fee (month by month)"}
        help_texts = {"follow_batch": "Tick to charge each month what the batch fee was in that month. Untick for a flat personal fee such as a waiver."}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["kind"].required = False
        self.fields["one_time_fee"].required = False
        self.fields["monthly_fee"].required = False

    def clean(self):
        d = super().clean()
        d["kind"] = d.get("kind") or FeeAccount.MONTHLY
        if d["kind"] == FeeAccount.ONE_TIME:
            if not d.get("one_time_fee"):
                self.add_error("one_time_fee", "Enter the admission fee.")
            d["monthly_fee"] = 0
        else:
            d["one_time_fee"] = d.get("one_time_fee") or 0
            d["monthly_fee"] = d.get("monthly_fee") or 0
        return d

    def clean_start_month(self):
        return self.cleaned_data["start_month"].replace(day=1)


class FeePaymentForm(forms.ModelForm):
    month = _month_field("For month")

    class Meta:
        model = FeePayment
        fields = ["month", "amount", "paid_on", "method", "reference", "note"]
        widgets = {"paid_on": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})}
        labels = {"reference": "Transaction ID (optional)"}
        help_texts = {"reference": "bKash / Nagad ID. The receipt number is generated automatically."}

    def clean_month(self):
        return self.cleaned_data["month"].replace(day=1)


class AssessmentForm(forms.ModelForm):
    class Meta:
        model = Assessment
        fields = ["name", "subject", "date", "total", "pass_marks", "level", "batch_year", "published"]
        widgets = {"date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})}
        labels = {"batch_year": "Batch year (exam year)"}
        help_texts = {"batch_year": "E.g. 2029 for SSC 29 (class 9), 2028 for SSC 28 (class 10) or HSC 28 (class 11). Empty: every year."}

    def clean(self):
        d = super().clean()
        if d.get("total") is not None and d["total"] < 1:
            self.add_error("total", "Total marks must be at least 1.")
        if d.get("pass_marks") is not None and d.get("total") and d["pass_marks"] > d["total"]:
            self.add_error("pass_marks", "Pass marks cannot be more than the total.")
        if self.instance.pk and d.get("total") and self.instance.marks.filter(score__gt=d["total"]).exists():
            self.add_error("total", "Some entered marks are above this total. Fix those marks first.")
        return d


class BatchFeeForm(forms.ModelForm):
    class Meta:
        model = BatchFee
        fields = ["level", "batch_year", "monthly_fee", "offer_fee", "offer_on", "offer_ends", "admission_on", "admission_fee", "running", "note"]
        widgets = {"offer_ends": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})}

    def clean(self):
        d = super().clean()
        if d.get("offer_on"):
            if d.get("offer_fee") is None:
                self.add_error("offer_fee", "Enter the offer fee, or untick the offer.")
            elif d.get("monthly_fee") is not None and d["offer_fee"] >= d["monthly_fee"]:
                self.add_error("offer_fee", "The offer fee must be lower than the regular fee.")
        if d.get("admission_on"):
            if not d.get("admission_fee"):
                self.add_error("admission_fee", "Enter the admission fee, or untick the option.")
        else:
            d["admission_fee"] = None
        return d


class BatchMonthForm(forms.Form):
    month = _month_field("Month")
    regular = forms.IntegerField(label="Regular fee (৳)", min_value=0)
    charged = forms.IntegerField(label="Fee charged (৳)", min_value=0)

    def clean_month(self):
        return self.cleaned_data["month"].replace(day=1)

    def clean(self):
        d = super().clean()
        if d.get("regular") is not None and d.get("charged") is not None and d["charged"] > d["regular"]:
            self.add_error("charged", "The fee charged cannot be above the regular fee.")
        return d


def digits(p):
    d = "".join(ch for ch in (p or "") if ch.isdigit())
    return d[-10:] if len(d) >= 10 else d          # 01712345678, +8801712345678 and 1712345678 all match


def phone_clashes(phones, exclude_pk=None):
    """['Rahim (ID 4)', ...]: students whose own or guardian's phone matches any of `phones`."""
    want = {digits(p) for p in phones if digits(p)}
    if not want:
        return []
    out = []
    for p in Profile.objects.exclude(user_id=exclude_pk).exclude(phone="", guardian_phone="").select_related("user"):
        if {digits(p.phone), digits(p.guardian_phone)} & want:
            out.append(f"{p.user.get_full_name() or p.user.username} (ID {p.user_id})")
    return out[:5]


class AdmitStudentForm(forms.Form):
    """Admit a student to an offline batch: an account to sign in with, a profile, and their monthly fee."""
    first_name = forms.CharField(label="Name", max_length=150)
    last_name = forms.CharField(label="Surname", max_length=150, required=False)
    phone = forms.CharField(label="Student's phone", max_length=20)
    level = forms.ChoiceField(label="Class", choices=[("", "Choose…")] + Profile.LEVELS)
    batch_year = forms.IntegerField(label="Batch year (exam year)", min_value=2020, max_value=2050,
                                    help_text="E.g. 2029 for SSC 29 (class 9), 2028 for SSC 28 (class 10) or HSC 28 (class 11).")
    division = forms.ChoiceField(label="Group", required=False, choices=[("", "—")] + Profile.DIVISIONS)
    institution = forms.CharField(label="School / college", max_length=120, required=False)
    gender = forms.ChoiceField(label="Gender", required=False, choices=[("", "—"), ("m", "Boy"), ("f", "Girl"), ("o", "Other")])
    birth_date = forms.DateField(label="Date of birth", required=False, widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    address = forms.CharField(label="Address", max_length=200, required=False)
    guardian_name = forms.CharField(label="Guardian's name", max_length=120, required=False)
    guardian_phone = forms.CharField(label="Guardian's phone", max_length=20, required=False)
    admitted_on = forms.DateField(label="Admission date", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    one_time = forms.BooleanField(label="One-time admission fee (no monthly fees)", required=False,
                                  help_text="Tick this if the student pays a single admission fee instead of paying every month.")
    admission_fee = forms.IntegerField(label="Admission fee (৳)", required=False, min_value=1,
                                       help_text="Leave empty to use the batch's admission fee from Pricing.")
    monthly_fee = forms.IntegerField(label="Monthly fee (৳)", required=False, min_value=1,
                                     help_text="Leave empty to use the batch fee from Pricing. Fill it in for a waiver or a special fee.")
    username = forms.CharField(label="Username", max_length=150, required=False,
                               help_text="Leave empty to use the phone number.")
    email = forms.EmailField(label="Email", required=False)
    allow_duplicate = forms.BooleanField(label="Admit anyway: this phone number is already on file (e.g. a sibling)", required=False)

    def clean(self):
        d = super().clean()
        clash = phone_clashes([d.get("phone"), d.get("guardian_phone")])
        if clash and not d.get("allow_duplicate"):
            self.add_error("allow_duplicate", "A student with this phone number already exists: " + "; ".join(clash) + ". Tick the box to admit anyway.")
        if d.get("one_time"):
            if not d.get("admission_fee"):               # blank: use the batch's own admission fee, if it has one
                bf = BatchFee.objects.filter(level=d.get("level"), batch_year=d.get("batch_year"), admission_on=True).first()
                if bf and bf.admission_fee:
                    d["admission_fee"] = bf.admission_fee
                else:
                    self.add_error("admission_fee", "Enter the admission fee. This batch has none set on the Pricing page.")
            d["monthly_fee"] = None          # a one-time student is left out of the monthly system
        return d

    def clean_username(self):
        name = (self.cleaned_data.get("username") or "").strip()
        if not name:
            name = "".join(c for c in self.data.get("phone", "") if c.isdigit())
        if not name:
            raise forms.ValidationError("Enter a username or a phone number.")
        User._meta.get_field("username").run_validators(name)
        if User.objects.filter(username__iexact=name).exists():
            raise forms.ValidationError(f"“{name}” is already taken. Choose another username.")
        return name

    def clean_email(self):
        mail = (self.cleaned_data.get("email") or "").strip()
        if mail and User.objects.filter(email__iexact=mail).exists():
            raise forms.ValidationError("Another account already uses this email.")
        return mail


class StudentEditForm(forms.Form):
    """A student's details as staff keep them. Changing class or batch year moves the student to another batch."""
    first_name = forms.CharField(label="Name", max_length=150)
    last_name = forms.CharField(label="Surname", max_length=150, required=False)
    email = forms.EmailField(label="Email", required=False)
    phone = forms.CharField(label="Student's phone", max_length=20, required=False)
    level = forms.ChoiceField(label="Class", required=False, choices=[("", "—")] + Profile.LEVELS)
    batch_year = forms.IntegerField(label="Batch year (exam year)", required=False, min_value=2020, max_value=2050)
    division = forms.ChoiceField(label="Group", required=False, choices=[("", "—")] + Profile.DIVISIONS)
    institution = forms.CharField(label="School / college", max_length=120, required=False)
    gender = forms.ChoiceField(label="Gender", required=False, choices=[("", "—"), ("m", "Boy"), ("f", "Girl"), ("o", "Other")])
    birth_date = forms.DateField(label="Date of birth", required=False, widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    address = forms.CharField(label="Address", max_length=200, required=False)
    guardian_name = forms.CharField(label="Guardian's name", max_length=120, required=False)
    guardian_phone = forms.CharField(label="Guardian's phone", max_length=20, required=False)
    admitted_on = forms.DateField(label="Admission date", required=False, widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))

    def __init__(self, *a, user=None, **kw):
        self.student = user
        super().__init__(*a, **kw)

    def clean_email(self):
        mail = (self.cleaned_data.get("email") or "").strip()
        if mail and User.objects.filter(email__iexact=mail).exclude(pk=self.student.pk).exists():
            raise forms.ValidationError("Another account already uses this email.")
        return mail

    def clean(self):
        d = super().clean()
        if bool(d.get("level")) != bool(d.get("batch_year")) and not self.errors:
            self.add_error("batch_year" if d.get("level") else "level", "Set the class and the batch year together, or leave both empty.")
        return d


class ExpenseForm(forms.ModelForm):
    class Meta:
        model = Expense
        fields = ["date", "category", "amount", "payee", "method", "note"]
        widgets = {"date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})}

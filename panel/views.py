"""The staff panel (/panel/). Every view checks the role on the server; hiding a menu item is only cosmetic."""
from datetime import timedelta
from functools import wraps

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.views import redirect_to_login
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, ProtectedError, Q, Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from exams import roles
from exams import audit, fees, finance, plans
from exams.models import Assessment, BatchFee, FeeLog, Profile, BatchFeeMonth, Chapter, Exam, FeeAccount, FeePayment, Mark, PremiumPlan, Question, PaymentProof, Source, Subject, Subscription, Track

from .forms import CONTENT, AdmitStudentForm, AssessmentForm, BatchFeeForm, BatchMonthForm, FeeAccountForm, FeePaymentForm, PremiumPlanForm, QuestionForm, UserForm, content_form

User = get_user_model()
ROLE_NAMES = {None: "Student", roles.CASHIER: "Cashier", roles.MANAGER: "Manager", roles.TEACHER: "Teacher", roles.MODERATOR: "Moderator", roles.ADMIN: "Admin", "superuser": "Superuser"}


def panel_view(check=roles.can_write_questions):
    def deco(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path(), "account_login")
            if not check(request.user):
                return render(request, "panel/forbidden.html", {"nav": nav(request)}, status=403)
            return view(request, *args, **kwargs)
        return wrapper
    return deco


def nav(request):
    u = request.user
    return {"org": ORG, "can_approve": roles.can_approve(u), "can_questions": roles.can_write_questions(u), "can_fees": roles.can_collect_fees(u), "can_money": roles.can_manage_money(u), "can_students": roles.can_manage_students(u), "can_marks": roles.can_enter_marks(u), "can_content": roles.can_manage_content(u),
            "can_users": roles.can_manage_users(u), "role": ROLE_NAMES[roles.role(u)] if u.is_authenticated else "",
            "drafts": visible(u).filter(status=Question.DRAFT).count() if roles.can_write_questions(u) else 0,
            "pending_payments": Subscription.objects.filter(status=Subscription.PENDING).count() if roles.can_manage_users(u) else 0}


def visible(user):
    """Questions this person may see: reviewers see all, teachers only their own."""
    qs = Question.objects.select_related("subject", "chapter", "source", "author")
    return qs if roles.can_approve(user) else qs.filter(author=user)


def page(request, qs, per=25):
    return Paginator(qs, per).get_page(request.GET.get("page"))


# ---------------------------------------------------------------- dashboard
def finance_cards(today):
    """The money figures for the dashboard: this month, today, overdue students, new admissions and batch sizes."""
    month = fees.first_of(today)
    data = finance.load()
    tot = finance.month_figures(data, month)[0]
    last_month = fees.first_of(month - timedelta(days=1))
    overdue = finance.dues(data, today, overdue_only=True)
    sizes = {}
    for u in plain_students().select_related("profile"):
        b = batch_of(u)
        if b and not getattr(u.profile, "left_on", None):
            sizes[b] = sizes.get(b, 0) + 1
    return {"month": month, "tot": tot, "today": FeePayment.objects.filter(voided=False, paid_on=today).aggregate(s=Sum("amount"))["s"] or 0,
            "today_n": FeePayment.objects.filter(voided=False, paid_on=today).count(), "overdue_n": len(overdue), "overdue_sum": sum(r["owed"] for r in overdue),
            "admitted": Profile.objects.filter(admitted_on__gte=month, user__in=plain_students()).count(), "batches": sorted(sizes.items()),
            "prev": finance.month_figures(data, last_month)[0]}


@panel_view(roles.can_use_panel)
def dashboard(request):
    ctx = {"nav": nav(request), "section": "home"}
    if roles.can_collect_fees(request.user):
        ctx["fin"] = finance_cards(timezone.localdate())
    if not roles.can_write_questions(request.user):         # a Cashier's start page is the money
        return render(request, "panel/dashboard.html", ctx)
    qs = visible(request.user)
    s = qs.aggregate(total=Count("id"), published=Count("id", filter=Q(status=Question.APPROVED)),
                     drafts=Count("id", filter=Q(status=Question.DRAFT)), mcq=Count("id", filter=Q(qtype=Question.MCQ)),
                     cq=Count("id", filter=Q(qtype=Question.CQ)))
    week = timezone.now() - timedelta(days=7)
    subjects = (Subject.objects.filter(questions__in=qs).annotate(n=Count("questions", distinct=True))
                .select_related("track").order_by("-n")[:8])
    top = max([x.n for x in subjects] or [1])
    ctx.update({"stats": s, "new_week": qs.filter(created__gte=week).count(), "subjects": [(x, round(100 * x.n / top)) for x in subjects],
                "queue": qs.filter(status=Question.DRAFT).order_by("-id")[:8], "questions": True})
    if roles.can_manage_users(request.user):
        ctx["people"] = {"students": User.objects.filter(is_staff=False).count(), "staff": User.objects.filter(is_staff=True).count()}
        ctx["tests_week"] = Exam.objects.filter(submitted_at__gte=week).count()
    return render(request, "panel/dashboard.html", ctx)


# ---------------------------------------------------------------- questions
@panel_view()
def questions(request):
    user = request.user
    base = visible(user)
    if request.method == "POST":
        return _bulk(request, base)
    qs = base
    f = {k: request.GET.get(k, "") for k in ("q", "status", "type", "subject", "chapter", "source", "author")}
    if f["q"]:
        qs = qs.filter(Q(text__icontains=f["q"]) | Q(refs__icontains=f["q"]))
    if f["status"] in (Question.DRAFT, Question.APPROVED):
        qs = qs.filter(status=f["status"])
    if f["type"] in dict(Question.TYPES):
        qs = qs.filter(qtype=f["type"])
    for key, col in (("subject", "subject_id"), ("chapter", "chapter_id"), ("source", "source_id"), ("author", "author_id")):
        if f[key].isdigit():
            qs = qs.filter(**{col: f[key]})
    params = request.GET.copy(); params.pop("page", None)
    ctx = {"nav": nav(request), "page": page(request, qs.order_by("-id")), "f": f, "qs": params.urlencode(), "section": "questions",
           "subjects": Subject.objects.select_related("track"), "chapters": Chapter.objects.filter(subject_id=f["subject"]).order_by("order", "name") if f["subject"].isdigit() else [],
           "sources": Source.objects.all(), "authors": User.objects.filter(questions__isnull=False).distinct() if roles.can_approve(user) else []}
    return render(request, "panel/questions.html", ctx)


def _bulk(request, base):
    action = request.POST.get("bulk")
    if not roles.can_approve(request.user):
        return render(request, "panel/forbidden.html", {"nav": nav(request)}, status=403)
    picked = base.filter(pk__in=[int(x) for x in request.POST.getlist("ids") if x.isdigit()])
    if action == "approve":
        ok = [q for q in picked if not q.problems()]
        Question.objects.filter(pk__in=[q.pk for q in ok]).update(status=Question.APPROVED)
        messages.success(request, f"{len(ok)} published.")
        if len(ok) < picked.count():
            messages.warning(request, f"{picked.count() - len(ok)} skipped: missing options, answer or parts.")
    elif action == "draft":
        messages.success(request, f"{picked.update(status=Question.DRAFT)} sent back to draft.")
    elif action == "delete":
        done = blocked = 0
        for q in picked:
            try:
                q.delete(); done += 1
            except ProtectedError:
                blocked += 1
        messages.success(request, f"{done} deleted.")
        if blocked:
            messages.warning(request, f"{blocked} are used in student tests and cannot be deleted - send them back to draft instead.")
    return redirect(request.META.get("HTTP_REFERER") or reverse("panel_questions"))


@panel_view()
def question_edit(request, pk=None):
    user = request.user
    obj = get_object_or_404(visible(user), pk=pk) if pk else None
    form = QuestionForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        q = form.save(commit=False)
        q.parts = form.parts
        creating = q.pk is None
        if creating:
            q.author = user
        action = request.POST.get("action", "save")
        if roles.can_approve(user):
            target = Question.APPROVED if action in ("approve", "approve_next") else Question.DRAFT if action == "draft" else (q.status or Question.DRAFT)
        else:
            target = Question.DRAFT            # teachers can never publish; editing sends a question back for review
        q.status = target
        if target == Question.APPROVED and q.problems():
            form.add_error(None, "Cannot publish yet: " + ", ".join(q.problems()) + ".")
        else:
            q.save()
            messages.success(request, "Published." if target == Question.APPROVED else "Saved as draft." if not roles.can_approve(user) else "Saved.")
            if action == "approve_next":
                nxt = visible(user).filter(status=Question.DRAFT).exclude(pk=q.pk).order_by("id").first()
                return redirect("panel_question_edit", pk=nxt.pk) if nxt else redirect(reverse("panel_questions") + "?status=draft")
            return redirect("panel_question_edit", pk=q.pk)
    chapters = [{"id": c.pk, "subject": c.subject_id, "name": c.name} for c in Chapter.objects.all()]
    return render(request, "panel/question_form.html", {"nav": nav(request), "form": form, "obj": obj, "chapters": chapters,
                                                       "section": "questions", "problems": obj.problems() if obj else []})


@panel_view()
def question_delete(request, pk):
    q = get_object_or_404(visible(request.user), pk=pk)
    if request.method != "POST" or not roles.can_approve(request.user):
        return render(request, "panel/forbidden.html", {"nav": nav(request)}, status=403)
    try:
        q.delete(); messages.success(request, "Question deleted.")
    except ProtectedError:
        messages.error(request, "This question is used in student tests, so it cannot be deleted. Send it back to draft instead.")
        return redirect("panel_question_edit", pk=pk)
    return redirect("panel_questions")


# ---------------------------------------------------------------- content (tracks, subjects, chapters, banks)
def _kind(kind):
    if kind not in CONTENT:
        raise Http404
    return CONTENT[kind]


def _rows(kind):
    if kind == "tracks":
        qs = Track.objects.annotate(n=Count("subjects", distinct=True))
        return ["Name", "Slug", "Kind", "Order", "Subjects"], [(o, [o.name, o.slug, o.get_kind_display(), o.order, o.n]) for o in qs]
    if kind == "subjects":
        qs = Subject.objects.select_related("track").annotate(c=Count("chapters", distinct=True), n=Count("questions", distinct=True))
        return ["Name", "Track", "Chapters", "Questions"], [(o, [o.name, o.track.name, o.c, o.n]) for o in qs]
    if kind == "chapters":
        qs = Chapter.objects.select_related("subject__track").annotate(n=Count("questions")).order_by("subject__track__order", "subject__name", "order", "name")
        return ["Name", "Subject", "Order", "Questions"], [(o, [o.name, o.subject.name, o.order, o.n]) for o in qs]
    qs = Source.objects.annotate(n=Count("questions")).order_by("kind", "-year", "name")
    return ["Name", "Kind", "Year", "Logo", "Questions"], [(o, [o.name, o.get_kind_display(), o.year or "", o.logo or "", o.n]) for o in qs]


@panel_view(roles.can_manage_content)
def content_list(request, kind):
    model, fields, title, hint = _kind(kind)
    heads, rows = _rows(kind)
    q = request.GET.get("q", "").strip().lower()
    if q:
        rows = [r for r in rows if q in " ".join(str(c) for c in r[1]).lower()]
    return render(request, "panel/content_list.html", {"nav": nav(request), "kind": kind, "title": title, "hint": hint, "heads": heads,
                                                      "page": page(request, rows, 50), "q": q, "section": kind, "tabs": CONTENT})


@panel_view(roles.can_manage_content)
def content_edit(request, kind, pk=None):
    model, fields, title, hint = _kind(kind)
    obj = get_object_or_404(model, pk=pk) if pk else None
    form = content_form(model, fields)(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        form.save(); messages.success(request, "Saved.")
        return redirect("panel_content", kind=kind)
    return render(request, "panel/content_form.html", {"nav": nav(request), "kind": kind, "title": title, "form": form, "obj": obj, "section": kind})


@panel_view(roles.can_manage_content)
def content_delete(request, kind, pk):
    model = _kind(kind)[0]
    obj = get_object_or_404(model, pk=pk)
    if request.method == "POST":
        try:
            obj.delete(); messages.success(request, "Deleted.")
        except ProtectedError:
            messages.error(request, "It is still used by questions, so it cannot be deleted. Move or remove those first.")
    return redirect("panel_content", kind=kind)


# ---------------------------------------------------------------- users & roles
@panel_view(roles.can_manage_users)
def users(request):
    qs = User.objects.annotate(tests=Count("exams", distinct=True)).prefetch_related("groups").order_by("-date_joined")
    q, r = request.GET.get("q", "").strip(), request.GET.get("role", "")
    if q:
        qs = qs.filter(Q(username__icontains=q) | Q(email__icontains=q) | Q(first_name__icontains=q) | Q(last_name__icontains=q))
    rows = [(u, ROLE_NAMES[roles.role(u)], roles.can_manage_user(request.user, u)) for u in qs]
    rows = [x for x in rows if x[1] != ROLE_NAMES[None]]      # students have their own tab
    if r:
        rows = [x for x in rows if x[1].lower() == r]
    return render(request, "panel/users.html", {"nav": nav(request), "page": page(request, rows, 30), "q": q, "role_f": r, "section": "users",
                                                "role_names": [v for k, v in ROLE_NAMES.items() if k]})


@panel_view(roles.can_manage_students)
def students(request):
    """Everyone who is just a student, with their plan. Staff can give or end Premium here."""
    now = timezone.now()
    if request.method == "POST":
        u = get_object_or_404(User, pk=request.POST.get("id"))
        if roles.role(u) is not None or u.is_staff:
            messages.error(request, "Only students are managed here.")
        elif not roles.can_manage_users(request.user):
            messages.error(request, "Only an Admin can give or end Premium.")
        elif request.POST.get("do") == "grant":
            try:
                days = int(request.POST.get("days", ""))
            except ValueError:
                days = 0
            if 1 <= days <= 3650:
                sub = plans.grant(u, days)
                messages.success(request, f"{u.username} is Premium until {sub.ends_at:%d %b %Y}.")
            else:
                messages.error(request, "Enter a number of days between 1 and 3650.")
        elif request.POST.get("do") == "revoke":
            plans.revoke(u)
            messages.info(request, f"{u.username} is back on the Free plan.")
        return redirect(request.get_full_path())
    live = Subscription.objects.filter(user=OuterRef("pk"), status=Subscription.ACTIVE, ends_at__gt=now)
    qs = (User.objects.filter(is_superuser=False, is_staff=False, groups__isnull=True)
          .annotate(tests=Count("exams", distinct=True), premium=Exists(live)).order_by("-date_joined"))
    q, plan = request.GET.get("q", "").strip(), request.GET.get("plan", "")
    qs = search_students(qs, q)
    batch = request.GET.get("batch", "")
    if "-" in batch:
        lv, _, yr = batch.partition("-")
        qs = qs.filter(profile__level=lv, profile__batch_year=int(yr) if yr.isdigit() else None)
    if plan in ("premium", "free"):
        qs = qs.filter(premium=(plan == "premium"))
    pg = page(request, qs, 30)
    rows = list(pg)
    until = {s.user_id: s.ends_at for s in Subscription.objects.filter(user__in=rows, status=Subscription.ACTIVE, ends_at__gt=now).order_by("ends_at")}
    for u in rows:
        u.premium_until = until.get(u.pk)
    return render(request, "panel/students.html", {"nav": nav(request), "page": pg, "rows": rows, "q": q, "plan_f": plan, "batch": batch, "batches": _batches(), "section": "students",
                                                    "n_premium": Subscription.objects.filter(status=Subscription.ACTIVE, ends_at__gt=now).values("user").distinct().count()})


@panel_view(roles.can_manage_users)
def user_edit(request, pk=None):
    obj = get_object_or_404(User, pk=pk) if pk else None
    if obj and not roles.can_manage_user(request.user, obj):
        messages.error(request, "You cannot change this account." if obj.pk != request.user.pk else "Change your own details from your profile page.")
        return redirect("panel_users")
    form = UserForm(request.POST or None, actor=request.user, instance=obj)
    if request.method == "POST" and form.is_valid():
        u = form.save(); messages.success(request, f"Saved {u.username} as {ROLE_NAMES[roles.role(u)]}.")
        return redirect("panel_users")
    return render(request, "panel/user_form.html", {"nav": nav(request), "form": form, "obj": obj, "section": "users"})


# ---------------------------------------------------------------- premium payments
@panel_view(roles.can_manage_users)
def payments(request):
    """Premium payments students have submitted. Approving starts their year."""
    if request.method == "POST":
        sub = get_object_or_404(Subscription, pk=request.POST.get("id"))
        if sub.status == Subscription.PENDING:
            if request.POST.get("do") == "approve":
                plans.approve(sub)
                messages.success(request, f"Premium started for {sub.user.username} until {sub.ends_at:%d %b %Y}.")
            elif request.POST.get("do") == "reject":
                sub.status = Subscription.REJECTED
                sub.save(update_fields=["status"])
                messages.info(request, f"Payment {sub.txn_id} rejected.")
        return redirect(request.get_full_path())
    status = request.GET.get("status", "pending")
    qs = Subscription.objects.select_related("user")
    if status in ("pending", "active", "rejected"):
        qs = qs.filter(status=status)
    return render(request, "panel/payments.html", {"nav": nav(request), "page": page(request, list(qs), 30),
                                                    "status": status, "section": "payments", "price": plans.pricing()[0]})


def _batch_tab(request):
    """Offline batch fees: add/edit a batch's fee and offer, and correct what any past month's fee was."""
    do = request.POST.get("do") if request.method == "POST" else None
    editing = BatchFee.objects.filter(pk=request.GET.get("edit") or 0).first()
    if do == "batch":
        obj = BatchFee.objects.filter(pk=request.POST.get("id") or 0).first()
        form = BatchFeeForm(request.POST, instance=obj)
        if form.is_valid():
            was = obj.effective_fee if obj else None
            b = form.save()
            fees.record_month(b, timezone.localdate())
            audit.record(request.user, "pricing", "batch fee saved", batch_label(b.level, b.batch_year), b.pk,
                         f"now ৳{b.effective_fee}/month" + (f" (was ৳{was})" if was is not None and was != b.effective_fee else ""))
            messages.success(request, f"{batch_label(b.level, b.batch_year)} fee saved; this month's fee is recorded as ৳{b.effective_fee}.")
            return redirect(reverse("panel_pricing") + "?tab=batches")
    else:
        pre = {"level": request.GET.get("level"), "batch_year": request.GET.get("year")} if request.GET.get("level") else None
        form = BatchFeeForm(instance=editing, initial=pre)
    mform, mbatch = None, None
    if do == "month":
        mbatch = get_object_or_404(BatchFee, pk=request.POST.get("id"))
        mform = BatchMonthForm(request.POST)
        if mform.is_valid():
            d = mform.cleaned_data
            fees.record_month(mbatch, d["month"], d["regular"], d["charged"])
            audit.record(request.user, "pricing", "batch month set", batch_label(mbatch.level, mbatch.batch_year), mbatch.pk, f"{d['month']:%b %Y}: charged ৳{d['charged']} (regular ৳{d['regular']}); applies to later months too")
            messages.success(request, f"Saved {d['month']:%B %Y} for {batch_label(mbatch.level, mbatch.batch_year)}.")
            return redirect(reverse("panel_pricing") + f"?tab=batches&open={mbatch.pk}")
    rows = []
    for b in BatchFee.objects.prefetch_related("history"):
        rows.append({"b": b, "label": batch_label(b.level, b.batch_year), "history": list(b.history.all())[:24],
                     "students": plain_students().filter(profile__level=b.level, profile__batch_year=b.batch_year).count(),
                     "mform": mform if mbatch and mbatch.pk == b.pk else BatchMonthForm(initial={"month": fees.first_of(timezone.localdate()), "regular": b.monthly_fee, "charged": b.effective_fee})})
    have = {(b.level, b.batch_year) for b in BatchFee.objects.all()}
    from exams.models import Profile
    unset = sorted(((lv, yr, batch_label(lv, yr)) for lv, yr in Profile.objects.filter(user__in=plain_students()).exclude(level="").exclude(batch_year=None)
                    .values_list("level", "batch_year").distinct() if (lv, yr) not in have), key=lambda x: x[2])
    return {"form": form, "editing": editing or (BatchFee.objects.filter(pk=request.POST.get("id")).first() if do == "batch" else None),
            "rows": rows, "unset": unset, "open": int(request.GET.get("open") or (mbatch.pk if mbatch else 0))}


@panel_view(roles.can_manage_money)
def pricing(request):
    """Two tabs: the exam Premium subscription price, and the offline batch fees."""
    tab = "batches" if request.GET.get("tab") == "batches" or request.POST.get("do") in ("batch", "month") else "exam"
    if tab == "batches":
        ctx = _batch_tab(request)
        if not isinstance(ctx, dict):
            return ctx
        return render(request, "panel/pricing.html", {"nav": nav(request), "section": "pricing", "tab": tab, **ctx})
    if not roles.can_manage_users(request.user):
        return redirect(reverse("panel_pricing") + "?tab=batches")      # the Premium price is an Admin's decision
    form = PremiumPlanForm(request.POST or None, instance=PremiumPlan.objects.first() or PremiumPlan())
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Premium price saved.")
        return redirect("panel_pricing")
    price, was, until = plans.pricing()
    return render(request, "panel/pricing.html", {"nav": nav(request), "form": form, "section": "pricing", "tab": tab, "price": price,
                                                   "was": was, "until": until, "per_month": round(price / 12)})


@panel_view(roles.can_manage_users)
def payment_proof(request, pk):
    """The receipt a student uploaded. Staff only; the stored type decides what the browser is told."""
    proof = get_object_or_404(PaymentProof, subscription_id=pk)
    resp = HttpResponse(bytes(proof.data), content_type=proof.content_type)
    resp["Content-Disposition"] = 'inline; filename="receipt-%s"' % pk
    resp["X-Content-Type-Options"] = "nosniff"
    resp["Content-Security-Policy"] = "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'"
    return resp


# ---------------------------------------------------------------- fees and marks (Admin and above)
plain_students = finance.plain_students


def one_student(pk):
    return get_object_or_404(plain_students(), pk=pk)


def _name(u):
    return u.get_full_name() or u.username


def search_students(qs, q):
    """Match a name, username, e-mail or phone, or a student ID (the account number shown as 'ID 12')."""
    q = q.strip().lstrip("#")
    if not q:
        return qs
    cond = (Q(username__icontains=q) | Q(first_name__icontains=q) | Q(last_name__icontains=q) | Q(email__icontains=q)
            | Q(profile__phone__icontains=q) | Q(profile__guardian_phone__icontains=q) | Q(profile__guardian_name__icontains=q))
    return qs.filter(cond | Q(pk=int(q))) if q.isdigit() else qs.filter(cond)


LEVEL_SHORT = {"c6": "Class 6", "c7": "Class 7", "c8": "Class 8", "ssc": "SSC", "dakhil": "Dakhil", "hsc": "HSC", "alim": "Alim"}


def batch_label(level, year):
    """'SSC 29' for the SSC batch of 2029; blank when the student has not set a class."""
    if not level:
        return ""
    return f"{LEVEL_SHORT[level]} {year % 100:02d}" if year else LEVEL_SHORT[level]


def _prof(u):
    return getattr(u, "profile", None)


def batch_of(u):
    p = _prof(u)
    return batch_label(p.level, p.batch_year) if p else ""


def _temp_password(n=8):
    import secrets
    return "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(n))   # no look-alike characters


def admit(d, by):
    """Create the sign-in account, profile and fee plan for one admitted student from validated form data.
    Returns (user, temporary password, fee). The caller shows the password once."""
    password = _temp_password()
    with transaction.atomic():
        u = User.objects.create_user(d["username"], d["email"], password, first_name=d["first_name"], last_name=d["last_name"])
        u.profile, _ = Profile.objects.update_or_create(user=u, defaults={k: d[k] for k in (
            "phone", "level", "batch_year", "division", "institution", "gender", "birth_date", "address",
            "guardian_name", "guardian_phone", "admitted_on")})
        start = fees.first_of(d["admitted_on"])
        bf = None if d["one_time"] else fees.batch_fee_for(u)
        if d["one_time"]:
            fee = d["admission_fee"]
            FeeAccount.objects.create(user=u, kind=FeeAccount.ONE_TIME, one_time_fee=fee, monthly_fee=0, start_month=start, note="One-time admission fee")
        else:
            fee = d["monthly_fee"] or (bf.effective_fee if bf else 0)
            if fee:
                FeeAccount.objects.create(user=u, monthly_fee=fee, start_month=start, follow_batch=bool(bf and not d["monthly_fee"]),
                                          note="" if d["monthly_fee"] or not bf else f"Batch fee, {batch_label(bf.level, bf.batch_year)}")
    audit.record(by, "student", "admitted", f"{_name(u)} (ID {u.pk})", u.pk, f"{batch_of(u)}, fee ৳{fee}" + (" one-time" if d["one_time"] else "/month"))
    return u, password, fee


@panel_view(roles.can_manage_students)
def admit_student(request):
    """Admit a student to an offline batch: create the sign-in account and profile, and set the monthly fee
    (the batch fee unless one is typed). The temporary password is shown once, on the page that follows."""
    form = AdmitStudentForm(request.POST or None, initial={"admitted_on": timezone.localdate()})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        u, password, fee = admit(d, request.user)
        return render(request, "panel/admitted.html", {"nav": nav(request), "section": "students", "s": u, "name": _name(u), "password": password,
                                                        "batch": batch_of(u), "fee": fee, "one_time": d["one_time"], "from_batch": bool(fee and not d["one_time"] and not d["monthly_fee"]),
                                                        "month": fees.first_of(d["admitted_on"])})
    adm = {f"{b.level}-{b.batch_year}": b.admission_fee for b in BatchFee.objects.filter(admission_on=True, admission_fee__gt=0)}
    return render(request, "panel/admit_form.html", {"nav": nav(request), "section": "students", "form": form, "batch_admission": adm})


@panel_view(roles.can_manage_students)
def student_detail(request, pk):
    """One student's fee plan, month-by-month payments and published marks. Fees are shown nowhere else."""
    u = one_student(pk)
    account = FeeAccount.objects.filter(user=u).first()
    do = request.POST.get("do") if request.method == "POST" else None
    plan_form = FeeAccountForm(request.POST if do == "plan" else None, instance=account,
                               initial={} if account else {"start_month": fees.first_of(timezone.localdate())})
    ledger = fees.ledger(account, u) if account else []
    first_open = next((r for r in reversed(ledger) if r["left"]), None)
    one_time = bool(account and account.kind == FeeAccount.ONE_TIME)
    pay_initial = {"month": first_open["month"] if first_open else fees.first_of(timezone.localdate()),
                   "amount": first_open["left"] if first_open else (account.monthly_fee if account else None)}
    pay_form = FeePaymentForm(request.POST if do == "pay" else None, initial=pay_initial)
    if do == "plan" and plan_form.is_valid():
        old = (f"৳{account.monthly_fee}/month" + (" (follows batch)" if account.follow_batch else "") if account.kind == "monthly" else f"admission ৳{account.one_time_fee}") if account else "none"
        acct = plan_form.save(commit=False)
        acct.user = u
        acct.save()
        audit.record(request.user, "fee", "fee plan saved", f"{_name(u)} (ID {u.pk})", u.pk,
                     f"{old} → " + (f"৳{acct.monthly_fee}/month" + (" (follows batch)" if acct.follow_batch else "") if acct.kind == "monthly" else f"admission ৳{acct.one_time_fee}") + f", from {acct.start_month:%b %Y}")
        messages.success(request, "Fee plan saved.")
        return redirect("panel_student", pk=u.pk)
    if do == "pay" and account and pay_form.is_valid():
        pay = pay_form.save(commit=False)
        pay.user, pay.recorded_by = u, request.user
        if one_time:
            pay.purpose, pay.month = "admission", account.start_month
        pay.save()
        fees.log_payment(pay, "recorded", request.user, "Admission fee" if one_time else f"For {pay.month:%B %Y}")
        messages.success(request, f"Recorded ৳{pay.amount} for " + ("the admission fee." if one_time else f"{pay.month:%B %Y}."))
        return redirect("panel_student", pk=u.pk)
    if do == "void":
        pay = get_object_or_404(FeePayment, pk=request.POST.get("id"), user=u)
        pay.voided = not pay.voided
        pay.save(update_fields=["voided"])
        fees.log_payment(pay, "voided" if pay.voided else "restored", request.user)
        messages.info(request, "Payment voided." if pay.voided else "Payment restored.")
        return redirect("panel_student", pk=u.pk)
    marks = Mark.objects.filter(user=u).select_related("assessment").order_by("-assessment__date")
    return render(request, "panel/student_detail.html", {
        "nav": nav(request), "section": "students", "s": u, "name": _name(u), "batch": batch_of(u), "prof": _prof(u),
        "premium_until": getattr(plans.active_subscription(u), "ends_at", None), "n_exams": u.exams.filter(submitted_at__isnull=False).count(), "account": account, "plan_form": plan_form,
        "pay_form": pay_form, "one_time": one_time, "ledger": ledger, "owed": fees.owed(ledger), "labels": fees.LABELS,
        "history": u.fee_payments.select_related("recorded_by")[:60], "marks": marks,
        "guardians": u.guardians.select_related("guardian", "added_by")})


def _batches():
    """[(value, label)] for every class+year students have chosen, e.g. ('ssc-2029', 'SSC 29')."""
    from exams.models import Profile
    pairs = (Profile.objects.filter(user__in=plain_students()).exclude(level="").values_list("level", "batch_year").distinct())
    return sorted(((f"{lv}-{yr or ''}", batch_label(lv, yr)) for lv, yr in pairs), key=lambda x: x[1])


def _collect(request, u):
    """Take a payment at the desk. A student with no fee yet gets one from this month on. Opens the receipt."""
    month = fees.parse_month(request.POST.get("month"), fees.first_of(timezone.localdate()))
    back = request.get_full_path()
    account = FeeAccount.objects.filter(user=u).first()
    one_time = bool(account and account.kind == FeeAccount.ONE_TIME)
    if one_time:
        month = account.start_month            # an admission fee is not tied to the month it is paid in
    elif not account or not account.monthly_fee:
        fee_form = FeeAccountForm({"monthly_fee": request.POST.get("fee", ""), "start_month": f"{month:%Y-%m}"}, instance=account)
        if not fee_form.is_valid() or not fee_form.cleaned_data["monthly_fee"]:
            messages.error(request, f"{_name(u)}: enter the monthly fee first.")
            return redirect(back)
        acct = fee_form.save(commit=False)
        acct.user = u
        acct.save()
    form = FeePaymentForm({"month": f"{month:%Y-%m}", "amount": request.POST.get("amount", ""), "paid_on": request.POST.get("paid_on") or timezone.localdate().isoformat(),
                           "method": request.POST.get("method", "cash"), "reference": request.POST.get("reference", ""),
                           "note": request.POST.get("note", "")})
    if not form.is_valid():
        messages.error(request, f"{_name(u)}: " + " ".join(e for errs in form.errors.values() for e in errs))
        return redirect(back)
    pay = form.save(commit=False)
    pay.user, pay.recorded_by = u, request.user
    pay.purpose = "admission" if one_time else "monthly"
    pay.save()
    fees.log_payment(pay, "recorded", request.user, "Admission fee" if one_time else f"For {pay.month:%B %Y}")
    return redirect("panel_receipt", pk=pay.pk)


def _find_student(who, limit=15):
    """The students typed at the desk: an exact ID wins, otherwise every name/username/phone match."""
    who = who.strip().lstrip("#")
    if who.isdigit():
        hit = plain_students().filter(pk=int(who)).select_related("profile").first()
        if hit:
            return [hit]
    return list(search_students(plain_students().select_related("profile"), who).order_by("first_name", "username")[:limit]) if who else []


def _desk_card(u, month):
    """What the person at the desk needs to see about one student: for one month, or for the one-time admission fee."""
    account = FeeAccount.objects.filter(user=u).first()
    base = {"u": u, "name": _name(u), "batch": batch_of(u), "prof": _prof(u), "batch_fee": fees.batch_fee_for(u),
            "last": FeePayment.objects.filter(user=u, voided=False).first(), "one_time": False}
    if account and account.kind == FeeAccount.ONE_TIME:
        paid = fees.admission_paid(u)
        return {**base, "one_time": True, "fee": account.one_time_fee, "paid": paid, "left": max(account.one_time_fee - paid, 0),
                "owed": max(account.one_time_fee - paid, 0), "charged": True, "status": fees.one_time_status(account.one_time_fee, paid)}
    book = fees.FeeBook()
    fee = book.fee(account, month) if account else 0
    ledger = fees.ledger(account, u, book) if account and (fee or account.monthly_fee) else []
    paid = sum(p.amount for p in FeePayment.objects.filter(user=u, month=month, voided=False, purpose="monthly"))
    charged = bool(fee and account.start_month <= month <= fees.last_charged(u, month))
    return {**base, "fee": fee, "paid": paid, "left": max(fee - paid, 0) if charged else 0, "owed": fees.owed(ledger), "charged": charged,
            "left_batch": bool(getattr(_prof(u), "left_on", None)), "status": fees.status(fee, paid, month) if charged else "nofee"}


@panel_view(roles.can_collect_fees)
def fee_collect(request):
    """The desk: type part of a name, an ID or a phone and the matching students appear as rows. Opening a row
    goes to that student's collect page. The rows refresh as you type (?partial=1)."""
    who = request.GET.get("who", "").strip()
    cmonth = fees.parse_month(request.GET.get("cmonth"), fees.first_of(timezone.localdate()))
    cards = [_desk_card(u, cmonth) for u in _find_student(who)]
    ctx = {"who": who, "cmonth": cmonth, "cards": cards, "methods": FeePayment.METHODS}
    if request.GET.get("partial"):
        return render(request, "panel/_collect_rows.html", ctx)
    return render(request, "panel/collect.html", {"nav": nav(request), "section": "collect", **ctx})


@panel_view(roles.can_collect_fees)
def fee_collect_student(request, pk):
    """One student's collect page: their fee status and history, and the full form to receive a payment."""
    u = one_student(pk)
    if request.method == "POST" and request.POST.get("do") == "collect":
        return _collect(request, u)
    cmonth = fees.parse_month(request.GET.get("cmonth"), fees.first_of(timezone.localdate()))
    account = FeeAccount.objects.filter(user=u).first()
    ledger = fees.ledger(account, u) if account and (account.monthly_fee or account.follow_batch or account.kind == FeeAccount.ONE_TIME) else []
    return render(request, "panel/collect_student.html", {
        "nav": nav(request), "section": "collect", "c": _desk_card(u, cmonth), "cmonth": cmonth, "methods": FeePayment.METHODS,
        "ledger": ledger[:12], "labels": fees.LABELS, "today": timezone.localdate(),
        "latest": u.fee_payments.filter(voided=False).order_by("-created").first(),
        "history": u.fee_payments.select_related("recorded_by")[:10]})


@panel_view(roles.can_manage_money)
def fee_payment_edit(request, pk):
    """Correct a payment (amount, month, date, method, reference, note) or delete it for good."""
    pay = get_object_or_404(FeePayment.objects.select_related("user"), pk=pk, user__in=plain_students())
    u, admission = pay.user, pay.purpose == "admission"
    back = reverse("panel_collect_student", args=[u.pk])
    if request.method == "POST" and request.POST.get("do") == "delete":
        no, amt = f"R{pay.pk:05d}", pay.amount
        fees.log_payment(pay, "deleted", request.user, f"{'Admission fee' if admission else pay.month.strftime('%B %Y')}, {pay.get_method_display()}"
                         + (f", {pay.reference}" if pay.reference else "") + (" (was voided)" if pay.voided else ""))
        pay.delete()
        messages.info(request, f"Payment {no} (৳{amt}) was deleted.")
        return redirect(back)
    data = request.POST.copy() if request.method == "POST" else None
    if data is not None and admission:
        data["month"] = f"{pay.month:%Y-%m}"          # an admission payment is not tied to a month
    old = fees.snapshot(pay)
    form = FeePaymentForm(data, instance=pay)
    if data is not None and form.is_valid():
        form.save()
        if diff := fees.changes(old, pay):
            fees.log_payment(pay, "edited", request.user, diff)
        messages.success(request, f"Payment R{pay.pk:05d} updated.")
        return redirect(back)
    return render(request, "panel/payment_form.html", {"nav": nav(request), "section": "collect", "p": pay, "u": u, "name": _name(u), "form": form,
                                                       "no": f"R{pay.pk:05d}", "admission": admission, "back": back,
                                                       "log": FeeLog.objects.filter(payment_id=pay.pk)[:20]})


@panel_view(roles.can_manage_money)
def fee_log(request):
    """Every change to a fee payment: who, when, what. Newest first."""
    q, action = request.GET.get("q", "").strip().lstrip("#"), request.GET.get("action", "")
    qs = FeeLog.objects.all()
    if action in dict(FeeLog.ACTIONS):
        qs = qs.filter(action=action)
    if q:
        cond = Q(student_name__icontains=q) | Q(by_name__icontains=q)
        if q.lower().startswith("r") and q[1:].isdigit():
            cond |= Q(payment_id=int(q[1:]))
        elif q.isdigit():
            cond |= Q(payment_id=int(q)) | Q(user_id=int(q))
        qs = qs.filter(cond)
    return render(request, "panel/fee_log.html", {"nav": nav(request), "section": "feelog", "page": page(request, qs, 50), "q": q, "action": action, "actions": FeeLog.ACTIONS})


@panel_view(roles.can_collect_fees)
def fee_dues(request):
    """Every student's fee status for a month, narrowed by class, status or a search."""
    if request.GET.get("tab") == "collect" or "who" in request.GET:      # old address of the desk
        return redirect(reverse("panel_collect") + "?" + request.GET.urlencode())
    month = fees.parse_month(request.GET.get("month"), fees.first_of(timezone.localdate()))
    want, q, batch = request.GET.get("status", ""), request.GET.get("q", "").strip(), request.GET.get("batch", "")
    rows, totals = [], {"fee": 0, "paid": 0}
    studs = plain_students().select_related("profile").order_by("profile__level", "-profile__batch_year", "first_name", "username")
    if "-" in batch:
        lv, _, yr = batch.partition("-")
        studs = studs.filter(profile__level=lv, profile__batch_year=int(yr) if yr.isdigit() else None)
    studs = list(search_students(studs, q))
    accts = {a.user_id: a for a in FeeAccount.objects.filter(user__in=studs)}
    for u in studs:
        if u.pk in accts:
            accts[u.pk].user = u
    book = fees.FeeBook()
    got = dict(FeePayment.objects.filter(month=month, voided=False, purpose="monthly", user__in=studs).values_list("user").annotate(s=Sum("amount")))
    adm = dict(FeePayment.objects.filter(voided=False, purpose="admission", user__in=studs).values_list("user").annotate(s=Sum("amount")))
    for u in studs:
        a = accts.get(u.pk)
        if a and a.kind == FeeAccount.ONE_TIME:                    # not part of the monthly dues: one admission fee in total
            paid = adm.get(u.pk, 0)
            st = fees.one_time_status(a.one_time_fee, paid)
            if a.start_month == month:                              # counted in the totals only for the admission month
                totals["fee"] += a.one_time_fee
                totals["paid"] += min(paid, a.one_time_fee)
            if not want or want == st:
                rows.append({"u": u, "name": _name(u), "batch": batch_of(u) or "No class set", "fee": a.one_time_fee, "paid": paid,
                             "left": max(a.one_time_fee - paid, 0), "status": st, "charged": True, "one_time": True})
            continue
        paid = got.get(u.pk, 0)
        fee = book.fee(a, month) if a else 0
        charged = bool(fee and a.start_month <= month <= fees.last_charged(u, month))
        st = fees.status(fee, paid, month) if charged else ("nofee" if not fee else ("left" if getattr(u.profile, "left_on", None) else "notyet"))
        if charged:
            totals["fee"] += fee
            totals["paid"] += min(paid, fee)
        if not want or want == st:
            rows.append({"u": u, "name": _name(u), "batch": batch_of(u) or "No class set", "fee": fee, "paid": paid,
                         "left": max(fee - paid, 0) if charged else 0, "status": st, "charged": charged})
    return render(request, "panel/fees.html", {"nav": nav(request), "section": "fees", "rows": rows, "month": month, "q": q, "want": want,
        "batch": batch, "batches": _batches(), "totals": totals, "left": totals["fee"] - totals["paid"], "labels": {**fees.LABELS, "nofee": "No fee set", "left": "Left the batch"}})


def _fin_data():
    return finance.load()


@panel_view(roles.can_collect_fees)
def fee_report(request):
    """A month's money: expected, collected, outstanding and the collection rate; the same per class; cash received by method;
    a 12-month trend. ?csv=1 downloads it as a spreadsheet; the page itself prints cleanly."""
    month = fees.parse_month(request.GET.get("month"), fees.first_of(timezone.localdate()))
    data = _fin_data()
    tot, per = finance.month_figures(data, month, batch_of=lambda u: batch_of(u))
    by_method, received = finance.received(month)
    tr = finance.trend(data, month)
    if request.GET.get("csv"):
        import csv
        resp = HttpResponse(content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = f'attachment; filename="fee-report-{month:%Y-%m}.csv"'
        resp.write("\ufeff")                                   # so Excel reads the Bengali text as UTF-8
        w = csv.writer(resp)
        w.writerows([["অন্বেষা Onnesha", ORG["tagline"]], [ORG["address"], " · ".join(ORG["phones"])], []])
        w.writerow(["Fee report", f"{month:%B %Y}"])
        w.writerow(["Class", "Students charged", "Expected", "Collected", "Outstanding", "Collection rate %"])
        for name, r in per.items():
            w.writerow([name, r["students"], r["expected"], r["collected"], r["outstanding"], r["rate"]])
        w.writerow(["Total", tot["students"], tot["expected"], tot["collected"], tot["outstanding"], tot["rate"]])
        w.writerow([])
        w.writerow(["Cash received in " + f"{month:%B %Y}", "Amount"])
        for r in by_method:
            w.writerow([r["method"], r["amount"]])
        w.writerow(["Total received", received])
        w.writerow([])
        w.writerow(["Month", "Expected", "Collected", "Outstanding", "Collection rate %"])
        for r in tr:
            w.writerow([f"{r['month']:%b %Y}", r["expected"], r["collected"], r["outstanding"], r["rate"]])
        return resp
    top = max([r["expected"] for r in tr] + [1])
    for r in tr:
        r["h_exp"], r["h_got"] = round(100 * r["expected"] / top), round(100 * r["collected"] / top)
    return render(request, "panel/fee_report.html", {"nav": nav(request), "section": "report", "month": month, "tot": tot, "per": per,
                                                     "by_method": by_method, "received": received, "trend": tr, "today": timezone.localdate()})


@panel_view(roles.can_collect_fees)
def fee_dues_list(request):
    """Everyone who owes money, biggest debt first, each with a ready-written WhatsApp reminder to the guardian."""
    q, batch = request.GET.get("q", "").strip(), request.GET.get("batch", "")
    overdue_only = request.GET.get("overdue") == "1"
    include_left = request.GET.get("left") == "1"
    rows = finance.dues(_fin_data(), timezone.localdate(), overdue_only, include_left)
    ids = {r["u"].pk for r in rows}
    keep = {u.pk for u in search_students(plain_students().filter(pk__in=ids), q)} if q else ids
    if "-" in batch:
        lv, _, yr = batch.partition("-")
        keep &= set(plain_students().filter(pk__in=keep, profile__level=lv, profile__batch_year=int(yr) if yr.isdigit() else None).values_list("pk", flat=True))
    rows = [r for r in rows if r["u"].pk in keep]
    for r in rows:
        u, p = r["u"], _prof(r["u"])
        r["name"], r["batch"] = _name(u), batch_of(u)
        r["phone"] = (p.guardian_phone if p and p.guardian_phone else "") or (p.phone if p else "")
        r["to_guardian"] = bool(p and p.guardian_phone)
        r["wa"] = finance.whatsapp_link(finance.whatsapp_number(p.guardian_phone if p else "", p.phone if p else ""),
                                        finance.reminder(r["name"], r["batch"], r))
        r["month_names"] = "Admission fee" if r["admission"] else ", ".join(f"{m:%b %Y}" for m in r["months"])
    return render(request, "panel/fee_dues_list.html", {"nav": nav(request), "section": "dues", "rows": rows, "q": q, "batch": batch, "batches": _batches(),
                                                        "overdue_only": overdue_only, "include_left": include_left, "total": sum(r["owed"] for r in rows)})


ORG = {"tagline": "একাডেমিক এন্ড এডমিশন কেয়ার", "address": "টাউন কলোনী চারমাথা, শেরপুর, বগুড়া", "phones": ["01774-517825", "01571-346877"]}


@panel_view(roles.can_collect_fees)
def fee_receipt(request, pk):
    """A payment receipt with the Onnesha header. The page prints it or saves it as a PDF; ?print=1 opens the print dialog."""
    pay = get_object_or_404(FeePayment.objects.select_related("user", "user__profile", "recorded_by"), pk=pk)
    u = pay.user
    account = FeeAccount.objects.filter(user=u).first()
    admission = pay.purpose == "admission"
    fee = (account.one_time_fee if admission else account.monthly_fee) if account else 0
    month_paid = sum(p.amount for p in FeePayment.objects.filter(user=u, voided=False, purpose=pay.purpose, **({} if admission else {"month": pay.month})))
    ctx = {"p": pay, "u": u, "name": _name(u), "batch": batch_of(u), "no": f"R{pay.pk:05d}", "admission": admission, "fee": fee,
           "month_paid": month_paid, "left": max(fee - month_paid, 0), "back": reverse("panel_collect") + f"?cmonth={pay.month:%Y-%m}",
           "org": ORG, "autoprint": request.GET.get("print") == "1"}
    if request.GET.get("pdf"):                    # a real PDF made here, so its text can be selected and copied
        from exams import pdf
        resp = HttpResponse(pdf.receipt(ctx), content_type="application/pdf")
        resp["Content-Disposition"] = f'{"attachment" if request.GET.get("dl") else "inline"}; filename="receipt-{ctx["no"]}.pdf"'
        return resp
    return render(request, "panel/receipt.html", ctx)


@panel_view(roles.can_enter_marks)
def assessments(request):
    return render(request, "panel/assessments.html", {"nav": nav(request), "section": "marks", "rows": Assessment.objects.annotate(
        entered=Count("marks", filter=Q(marks__score__isnull=False) | Q(marks__absent=True)))})


@panel_view(roles.can_enter_marks)
def assessment_edit(request, pk=None):
    obj = get_object_or_404(Assessment, pk=pk) if pk else None
    if obj and request.method == "POST" and request.POST.get("do") == "delete":
        if not roles.can_manage_students(request.user):
            return render(request, "panel/forbidden.html", {"nav": nav(request)}, status=403)
        audit.record(request.user, "marks", "assessment deleted", obj.name, obj.pk, f"{obj.marks.count()} marks removed")
        obj.delete()
        messages.info(request, f"{obj.name} and its marks were deleted.")
        return redirect("panel_assessments")
    form = AssessmentForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        was = obj.pk if obj else None
        obj = form.save()
        audit.record(request.user, "marks", "assessment edited" if was else "assessment created", obj.name, obj.pk, f"total {obj.total}, {obj.date}")
        messages.success(request, "Saved.")
        return redirect("panel_marks", pk=obj.pk)
    return render(request, "panel/assessment_form.html", {"nav": nav(request), "section": "marks", "form": form, "obj": obj})


def _marks_roster(a):
    qs = plain_students().select_related("profile").filter(profile__left_on__isnull=True).order_by("first_name", "username")
    if a.level:
        qs = qs.filter(profile__level=a.level)
    if a.batch_year:
        qs = qs.filter(profile__batch_year=a.batch_year)
    return qs


@panel_view(roles.can_enter_marks)
def marks_entry(request, pk):
    """Type every student's marks for one assessment and save once. Nothing is saved if any row is invalid."""
    from decimal import Decimal, InvalidOperation
    a = get_object_or_404(Assessment, pk=pk)
    students = list(_marks_roster(a))
    existing = {m.user_id: m for m in a.marks.all()}
    posted, errors = {}, []
    if request.method == "POST":
        if request.POST.get("do") in ("publish", "unpublish"):
            a.published = request.POST["do"] == "publish"
            a.save(update_fields=["published"])
            audit.record(request.user, "marks", "published" if a.published else "unpublished", a.name, a.pk)
            messages.success(request, "Published: students can now see these marks." if a.published else "Unpublished: hidden from students.")
            return redirect("panel_marks", pk=a.pk)
        clean = {}
        for s in students:
            raw, absent, remark = (request.POST.get(f"score_{s.pk}", "").strip(), bool(request.POST.get(f"absent_{s.pk}")),
                                   request.POST.get(f"remark_{s.pk}", "").strip()[:200])
            posted[s.pk] = {"score": raw, "absent": absent, "remark": remark}
            score = None
            if raw and not absent:
                try:
                    score = Decimal(raw).quantize(Decimal("0.01"))
                except InvalidOperation:
                    score = None
                if score is None or not (0 <= score <= a.total):
                    errors.append(f"{_name(s)}: enter a number from 0 to {a.total}.")
                    continue
            clean[s.pk] = (score, absent, remark)
        if not errors:
            changed = []
            for uid, (score, absent, remark) in clean.items():       # what actually changed, for the audit log
                m = existing.get(uid)
                was = None if not m else ("absent" if m.absent else (None if m.score is None else f"{m.score:g}"))
                now = "absent" if absent else (None if score is None else f"{score:g}")
                if (was, (m.remark if m else "")) != (now, remark):
                    changed.append(f"{_name(next(x for x in students if x.pk == uid))}: {was or '—'} → {now or '—'}")
            with transaction.atomic():
                for uid, (score, absent, remark) in clean.items():
                    if score is None and not absent and not remark:
                        a.marks.filter(user_id=uid).delete()
                    else:
                        Mark.objects.update_or_create(assessment=a, user_id=uid, defaults={"score": score, "absent": absent, "remark": remark})
            if changed:
                audit.record(request.user, "marks", "marks edited", a.name, a.pk, f"{len(changed)} changed. " + "; ".join(changed[:12]) + (" …" if len(changed) > 12 else ""))
            messages.success(request, f"Marks saved for {len(clean)} students.")
            return redirect("panel_marks", pk=a.pk)
    rows = []
    for s in students:
        m = existing.get(s.pk)
        v = posted.get(s.pk) or ({"score": "" if not m or m.score is None else f"{m.score:g}", "absent": m.absent, "remark": m.remark} if m else {"score": "", "absent": False, "remark": ""})
        rows.append({"u": s, "name": _name(s), "batch": batch_of(s), **v})
    return render(request, "panel/marks_entry.html", {"nav": nav(request), "section": "marks", "a": a, "rows": rows, "errors": errors,
                                                      "entered": sum(1 for m in existing.values() if m.score is not None or m.absent)})

"""Staff pages beyond the fee desk: edit/transfer/discontinue students, guardians, printable forms, report cards and
merit lists, bulk import, the daily collection report, expenses with profit and loss, and the audit log."""
import csv
import io
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from exams import audit, fees, finance, guardians, marks as marklib, roles
from exams.models import Assessment, AuditLog, Expense, FeePayment, GuardianLink, Mark, Profile, Subscription

from .forms import AdmitStudentForm, ExpenseForm, StudentEditForm
from .views import (ORG, _batches, _name, _prof, _temp_password, admit, batch_label, batch_of, nav, one_student, page, panel_view, plain_students,
                    search_students, User)

PROFILE_FIELDS = ("phone", "level", "batch_year", "division", "institution", "gender", "birth_date", "address", "guardian_name", "guardian_phone", "admitted_on")
USER_FIELDS = ("first_name", "last_name", "email")


def _csv_response(name):
    resp = HttpResponse(content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="{name}"'
    resp.write("\ufeff")                                   # so Excel reads Bengali text as UTF-8
    return resp, csv.writer(resp)


# ================================================================ students: edit, transfer, leave, guardians
@panel_view(roles.can_manage_students)
def student_edit(request, pk):
    """Change a student's details. A new class or batch year is a transfer: the student's batch fee follows the new batch."""
    u = one_student(pk)
    p = _prof(u) or Profile.objects.create(user=u)
    initial = {**{f: getattr(u, f) for f in USER_FIELDS}, **{f: getattr(p, f) for f in PROFILE_FIELDS}}
    form = StudentEditForm(request.POST or None, user=u, initial=initial)
    if request.method == "POST" and form.is_valid():
        d, old_batch, diffs = form.cleaned_data, batch_of(u), []
        for f in USER_FIELDS + PROFILE_FIELDS:
            new, old = d[f], (getattr(u, f) if f in USER_FIELDS else getattr(p, f))
            if (new or None) != (old or None):
                diffs.append(f"{f.replace('_', ' ')}: {old or '—'} → {new or '—'}")
                setattr(u if f in USER_FIELDS else p, f, new)
        with transaction.atomic():
            u.save(update_fields=list(USER_FIELDS))
            p.save()
        new_batch = batch_of(u)
        if old_batch != new_batch:
            audit.record(request.user, "student", "transferred", f"{_name(u)} (ID {u.pk})", u.pk, f"{old_batch or 'no class'} → {new_batch or 'no class'}")
        if diffs:
            audit.record(request.user, "student", "edited", f"{_name(u)} (ID {u.pk})", u.pk, "; ".join(diffs))
        messages.success(request, "Student saved." + (f" Moved to {new_batch}." if old_batch != new_batch and new_batch else ""))
        return redirect("panel_student", pk=u.pk)
    return render(request, "panel/student_edit.html", {"nav": nav(request), "section": "students", "form": form, "s": u, "name": _name(u), "batch": batch_of(u)})


@panel_view(roles.can_manage_students)
def student_status(request, pk):
    """Mark a student as having left the batch (charged up to that month, then out of the dues) or bring them back."""
    u = one_student(pk)
    p = _prof(u) or Profile.objects.create(user=u)
    if request.method == "POST":
        if request.POST.get("do") == "leave":
            try:
                when = timezone.datetime.strptime(request.POST.get("left_on", ""), "%Y-%m-%d").date()
            except ValueError:
                when = timezone.localdate()
            p.left_on, p.left_reason = when, request.POST.get("reason", "").strip()[:200]
            p.save(update_fields=["left_on", "left_reason"])
            audit.record(request.user, "student", "left the batch", f"{_name(u)} (ID {u.pk})", u.pk, f"on {when:%d %b %Y}" + (f": {p.left_reason}" if p.left_reason else ""))
            messages.info(request, f"{_name(u)} is marked as left. No fee is charged after {when:%B %Y}.")
        elif request.POST.get("do") == "rejoin":
            p.left_on, p.left_reason = None, ""
            p.save(update_fields=["left_on", "left_reason"])
            audit.record(request.user, "student", "rejoined", f"{_name(u)} (ID {u.pk})", u.pk)
            messages.success(request, f"{_name(u)} is back in the batch.")
    return redirect("panel_student", pk=u.pk)


@panel_view(roles.can_manage_students)
def student_guardian(request, pk):
    """Staff add a guardian sign-in (a temporary password is shown once). Only an Admin can delete one."""
    u = one_student(pk)
    if request.method == "POST":
        if request.POST.get("do") == "delete":
            if not roles.can_manage_users(request.user):
                return render(request, "panel/forbidden.html", {"nav": nav(request)}, status=403)
            link = get_object_or_404(GuardianLink, pk=request.POST.get("id"), student=u)
            who = link.guardian.username
            link.guardian.delete()                           # the account exists only for this link
            audit.record(request.user, "guardian", "deleted", f"{who} (guardian of {_name(u)}, ID {u.pk})", u.pk)
            messages.info(request, f"Guardian account {who} was deleted.")
        else:
            pw = _temp_password()
            try:
                g = guardians.create(u, request.POST.get("name", ""), request.POST.get("username", ""), pw, request.POST.get("relation", ""), request.user)
            except ValidationError as e:
                messages.error(request, " ".join(e.messages))
            else:
                audit.record(request.user, "guardian", "added", f"{g.username} (guardian of {_name(u)}, ID {u.pk})", u.pk)
                messages.success(request, f"Guardian account created. Username {g.username}, temporary password {pw}. Give it to them now; it is not shown again.")
    return redirect("panel_student", pk=u.pk)


@panel_view(roles.can_manage_students)
def admission_form(request, pk):
    u = one_student(pk)
    return render(request, "panel/print_admission.html", {"u": u, "name": _name(u), "p": _prof(u), "batch": batch_of(u), "org": ORG,
                                                          "account": getattr(u, "fee_account", None), "back": reverse("panel_student", args=[u.pk])})


@panel_view(roles.can_manage_students)
def id_card(request, pk):
    u = one_student(pk)
    return render(request, "panel/print_idcard.html", {"u": u, "name": _name(u), "p": _prof(u), "batch": batch_of(u), "org": ORG, "back": reverse("panel_student", args=[u.pk])})


# ================================================================ marks: report card, merit list
def _batch_choice(request):
    b = request.GET.get("batch", "")
    if "-" in b:
        lv, _, yr = b.partition("-")
        return lv, int(yr) if yr.isdigit() else None, b
    return "", None, ""


@panel_view(roles.can_enter_marks)
def merit_list(request):
    """Class ranking. With ?assessment=<id>: the ranking of one test. With ?batch=ssc-2029: everyone's average over all tests."""
    a = Assessment.objects.filter(pk=request.GET.get("assessment") or 0).first()
    lv, yr, bval = _batch_choice(request)
    ctx = {"nav": nav(request), "section": "merit", "a": a, "batches": _batches(), "batch": bval, "assessments": Assessment.objects.all()[:60]}
    if a:
        ctx["ranked"], ctx["avg"] = marklib.assessment_ranking(a)
    elif lv:
        ctx["overall"], ctx["batch_name"] = marklib.overall_ranking(lv, yr), batch_label(lv, yr)
    return render(request, "panel/merit.html", ctx)


@panel_view(roles.can_enter_marks)
def report_card(request, pk):
    u = one_student(pk)
    card = marklib.report_card(u)
    return render(request, "panel/report_card.html", {"u": u, "name": _name(u), "p": _prof(u), "batch": batch_of(u), "card": card, "org": ORG,
                                                      "today": timezone.localdate(), "back": reverse("panel_student", args=[u.pk])})


# ================================================================ bulk import (CSV or Excel)
LEVEL_WORDS = {"c6": "c6", "class 6": "c6", "6": "c6", "c7": "c7", "class 7": "c7", "7": "c7", "c8": "c8", "class 8": "c8", "8": "c8",
               "ssc": "ssc", "dakhil": "dakhil", "hsc": "hsc", "alim": "alim"}
STUDENT_COLUMNS = ["name", "surname", "phone", "class", "batch_year", "group", "school", "gender", "birth_date", "address", "guardian_name",
                   "guardian_phone", "admitted_on", "monthly_fee", "username", "email"]


def read_table(upload):
    """A CSV or .xlsx upload as a list of {lower-case header: text} rows. Raises ValueError with a readable message."""
    name = (upload.name or "").lower()
    raw = upload.read()
    if len(raw) > 2_000_000:
        raise ValueError("The file is too large (limit 2 MB).")
    if name.endswith(".xlsx"):
        from openpyxl import load_workbook
        rows = [[("" if c is None else (c.date().isoformat() if hasattr(c, "date") else str(c))) for c in r]
                for r in load_workbook(io.BytesIO(raw), read_only=True, data_only=True).active.iter_rows(values_only=True)]
    elif name.endswith((".csv", ".txt")):
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig", errors="replace"))))
    else:
        raise ValueError("Upload a .csv or .xlsx file.")
    rows = [r for r in rows if any(str(c).strip() for c in r)]
    if len(rows) < 2:
        raise ValueError("The file has no data rows.")
    head = [str(h).strip().lower().replace(" ", "_") for h in rows[0]]
    if len(rows) > 501:
        raise ValueError("At most 500 rows at a time.")
    return [{h: str(c).strip() for h, c in zip(head, r)} for r in rows[1:]]


@panel_view(roles.can_manage_students)
def import_students(request):
    """Add many students from a file. Every row is checked first; if any row is wrong nothing is added."""
    if request.GET.get("template"):
        resp, w = _csv_response("students-template.csv")
        w.writerow(STUDENT_COLUMNS)
        w.writerow(["Rahim", "Uddin", "01712345678", "SSC", "2029", "science", "Sherpur High School", "m", "2012-05-20", "Sherpur, Bogura", "Karim Uddin", "01812345678", timezone.localdate().isoformat(), "", "", ""])
        return resp
    ctx = {"nav": nav(request), "section": "students", "columns": STUDENT_COLUMNS}
    if request.method == "POST" and request.FILES.get("file"):
        try:
            table = read_table(request.FILES["file"])
        except Exception as e:                                # a bad file must show a message, not crash the page
            messages.error(request, f"Could not read the file: {e}")
            return redirect("panel_import_students")
        allow = bool(request.POST.get("allow_duplicate"))
        errors, good, seen_user = [], [], set()
        for i, r in enumerate(table, start=2):
            lvl = LEVEL_WORDS.get(r.get("class", "").lower(), "")
            data = {"first_name": r.get("name", ""), "last_name": r.get("surname", ""), "phone": r.get("phone", ""), "level": lvl,
                    "batch_year": r.get("batch_year", ""), "division": r.get("group", "").lower(), "institution": r.get("school", ""),
                    "gender": r.get("gender", "").lower()[:1], "birth_date": r.get("birth_date", ""), "address": r.get("address", ""),
                    "guardian_name": r.get("guardian_name", ""), "guardian_phone": r.get("guardian_phone", ""),
                    "admitted_on": r.get("admitted_on") or timezone.localdate().isoformat(), "monthly_fee": r.get("monthly_fee", ""),
                    "username": r.get("username", ""), "email": r.get("email", ""), "allow_duplicate": "on" if allow else ""}
            f = AdmitStudentForm(data)
            if not f.is_valid():
                errors.append((i, r.get("name", ""), " ".join(f"{k}: {' '.join(v)}" for k, v in f.errors.items())))
            elif f.cleaned_data["username"] in seen_user:
                errors.append((i, r.get("name", ""), "username appears twice in this file"))
            else:
                seen_user.add(f.cleaned_data["username"])
                good.append(f.cleaned_data)
        if errors:
            ctx["errors"] = errors
        else:
            with transaction.atomic():
                made = [admit(d, request.user) for d in good]
            audit.record(request.user, "student", "bulk import", f"{len(made)} students", None, ", ".join(u.username for u, _, _ in made[:15]))
            return render(request, "panel/import_done.html", {"nav": nav(request), "section": "students", "made": [(u, _name(u), batch_of(u), pw, fee) for u, pw, fee in made]})
    return render(request, "panel/import_students.html", ctx)


@panel_view(roles.can_enter_marks)
def import_marks(request, pk):
    """Fill one assessment's marks from a file with columns: student (ID, username or phone), score, absent, remark."""
    from .views import _marks_roster
    a = get_object_or_404(Assessment, pk=pk)
    if request.GET.get("template"):
        resp, w = _csv_response(f"marks-{a.pk}-template.csv")
        w.writerow(["student", "name", "score", "absent", "remark"])
        for s in _marks_roster(a):
            w.writerow([s.pk, _name(s), "", "", ""])
        return resp
    ctx = {"nav": nav(request), "section": "marks", "a": a}
    if request.method == "POST" and request.FILES.get("file"):
        try:
            table = read_table(request.FILES["file"])
        except Exception as e:
            messages.error(request, f"Could not read the file: {e}")
            return redirect("panel_import_marks", pk=a.pk)
        roster = list(_marks_roster(a))
        by = {}
        for s in roster:
            by[str(s.pk)] = s
            by[s.username.lower()] = s
            if s.profile.phone:
                by[s.profile.phone] = s
        errors, clean = [], {}
        for i, r in enumerate(table, start=2):
            key = r.get("student", "").strip()
            s = by.get(key) or by.get(key.lower())
            if not s:
                errors.append((i, key, "no student in this assessment's class matches"))
                continue
            absent = r.get("absent", "").lower() in ("1", "y", "yes", "true", "a", "absent")
            raw, score = r.get("score", "").strip(), None
            if raw and not absent:
                try:
                    score = Decimal(raw).quantize(Decimal("0.01"))
                except InvalidOperation:
                    score = None
                if score is None or not (0 <= score <= a.total):
                    errors.append((i, _name(s), f"score must be a number from 0 to {a.total}"))
                    continue
            if s.pk in clean:
                errors.append((i, _name(s), "student appears twice"))
                continue
            clean[s.pk] = (score, absent, r.get("remark", "")[:200])
        if errors:
            ctx["errors"] = errors
        else:
            with transaction.atomic():
                for uid, (score, absent, remark) in clean.items():
                    if score is None and not absent and not remark:
                        continue
                    Mark.objects.update_or_create(assessment=a, user_id=uid, defaults={"score": score, "absent": absent, "remark": remark})
            audit.record(request.user, "marks", "marks imported", a.name, a.pk, f"{len(clean)} rows from a file")
            messages.success(request, f"Imported marks for {len(clean)} students.")
            return redirect("panel_marks", pk=a.pk)
    return render(request, "panel/import_marks.html", ctx)


# ================================================================ money: daily report, expenses, profit and loss, audit
@panel_view(roles.can_collect_fees)
def daily_report(request):
    """Today's payments with totals per staff member and per method, for counting the cash at the end of the day."""
    try:
        day = timezone.datetime.strptime(request.GET.get("date", ""), "%Y-%m-%d").date()
    except ValueError:
        day = timezone.localdate()
    pays = list(FeePayment.objects.filter(paid_on=day, voided=False).select_related("user", "recorded_by").order_by("created"))
    by_method, by_staff = defaultdict(int), defaultdict(lambda: defaultdict(int))
    methods = dict(FeePayment.METHODS)
    for p in pays:
        by_method[methods[p.method]] += p.amount
        by_staff[p.recorded_by.username if p.recorded_by else "—"][methods[p.method]] += p.amount
    staff = [{"name": n, "total": sum(v.values()), "methods": dict(v)} for n, v in sorted(by_staff.items())]
    mine = request.GET.get("mine") == "1"
    return render(request, "panel/daily.html", {"nav": nav(request), "section": "daily", "day": day, "pays": [p for p in pays if not mine or p.recorded_by_id == request.user.pk],
                                                "total": sum(p.amount for p in pays), "by_method": dict(by_method), "staff": staff, "mine": mine,
                                                "cash": by_method.get("Cash", 0), "voided": FeePayment.objects.filter(paid_on=day, voided=True).count()})


@panel_view(roles.can_manage_money)
def expenses(request):
    """Rent, salaries and other spending for a month, with totals by category."""
    month = fees.parse_month(request.GET.get("month"), fees.first_of(timezone.localdate()))
    qs = Expense.objects.filter(date__gte=month, date__lt=fees.next_month(month)).select_related("recorded_by")
    cat = request.GET.get("category", "")
    if cat in dict(Expense.CATEGORIES):
        qs = qs.filter(category=cat)
    by_cat = dict(Expense.objects.filter(date__gte=month, date__lt=fees.next_month(month)).values_list("category").annotate(s=Sum("amount")))
    form = ExpenseForm(initial={"date": timezone.localdate() if fees.first_of(timezone.localdate()) == month else month})
    return render(request, "panel/expenses.html", {"nav": nav(request), "section": "expenses", "month": month, "rows": qs, "cat": cat, "cats": Expense.CATEGORIES,
                                                   "by_cat": [(label, by_cat.get(k, 0)) for k, label in Expense.CATEGORIES if by_cat.get(k)], "total": sum(by_cat.values()), "form": form})


@panel_view(roles.can_manage_money)
def expense_edit(request, pk=None):
    obj = get_object_or_404(Expense, pk=pk) if pk else None
    if obj and request.method == "POST" and request.POST.get("do") == "delete":
        audit.record(request.user, "expense", "deleted", f"{obj.get_category_display()} ৳{obj.amount}", obj.pk, f"{obj.date}, {obj.payee}")
        month = obj.date
        obj.delete()
        messages.info(request, "Expense deleted.")
        return redirect(reverse("panel_expenses") + f"?month={month:%Y-%m}")
    old = f"{obj.get_category_display()} ৳{obj.amount} on {obj.date}, {obj.payee or 'no payee'}" if obj else ""
    form = ExpenseForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        e = form.save(commit=False)
        if not obj:
            e.recorded_by = request.user
        e.save()
        new = f"{e.get_category_display()} ৳{e.amount} on {e.date}, {e.payee or 'no payee'}"
        audit.record(request.user, "expense", "edited" if obj else "added", f"{e.get_category_display()} ৳{e.amount}", e.pk, f"{old} → {new}" if obj else new)
        messages.success(request, "Expense saved.")
        return redirect(reverse("panel_expenses") + f"?month={e.date:%Y-%m}")
    return render(request, "panel/expense_form.html", {"nav": nav(request), "section": "expenses", "form": form, "obj": obj})


def _pl_month(month):
    """Cash basis: money received in the month (fee payments by the date received, plus approved Premium) against money spent."""
    nxt = fees.next_month(month)
    fee_in = FeePayment.objects.filter(voided=False, paid_on__gte=month, paid_on__lt=nxt).aggregate(s=Sum("amount"))["s"] or 0
    prem = Subscription.objects.filter(status=Subscription.ACTIVE, starts_at__date__gte=month, starts_at__date__lt=nxt).aggregate(s=Sum("amount"))["s"] or 0
    spent = dict(Expense.objects.filter(date__gte=month, date__lt=nxt).values_list("category").annotate(s=Sum("amount")))
    out = sum(spent.values())
    return {"month": month, "fees": fee_in, "premium": prem, "income": fee_in + prem, "spent": spent, "expenses": out, "profit": fee_in + prem - out}


@panel_view(roles.can_manage_money)
def profit_loss(request):
    month = fees.parse_month(request.GET.get("month"), fees.first_of(timezone.localdate()))
    cur = _pl_month(month)
    ms, d = [], month
    for _ in range(12):
        ms.append(d)
        d = d.replace(year=d.year - (d.month == 1), month=(d.month - 2) % 12 + 1)
    trend = [_pl_month(m) for m in reversed(ms)]
    top = max([max(t["income"], t["expenses"]) for t in trend] + [1])
    for t in trend:
        t["h_in"], t["h_out"] = round(100 * t["income"] / top), round(100 * t["expenses"] / top)
    cats = [(label, cur["spent"].get(k, 0)) for k, label in Expense.CATEGORIES if cur["spent"].get(k)]
    if request.GET.get("csv"):
        resp, w = _csv_response(f"profit-loss-{month:%Y-%m}.csv")
        w.writerows([["অন্বেষা Onnesha", ORG["tagline"]], [ORG["address"], " · ".join(ORG["phones"])], []])
        w.writerow(["Profit and loss", f"{month:%B %Y}", "cash basis"])
        w.writerow(["Student fees received", cur["fees"]])
        w.writerow(["Premium subscriptions", cur["premium"]])
        w.writerow(["Total income", cur["income"]])
        for label, v in cats:
            w.writerow([f"Expense: {label}", v])
        w.writerow(["Total expenses", cur["expenses"]])
        w.writerow(["Profit / (loss)", cur["profit"]])
        w.writerow([])
        w.writerow(["Month", "Income", "Expenses", "Profit"])
        for t in trend:
            w.writerow([f"{t['month']:%b %Y}", t["income"], t["expenses"], t["profit"]])
        return resp
    return render(request, "panel/profit_loss.html", {"nav": nav(request), "section": "pl", "month": month, "cur": cur, "cats": cats, "trend": trend})


@panel_view(roles.can_manage_money)
def audit_log(request):
    q, area = request.GET.get("q", "").strip(), request.GET.get("area", "")
    qs = AuditLog.objects.all()
    if area:
        qs = qs.filter(area=area)
    if q:
        from django.db.models import Q
        qs = qs.filter(Q(target__icontains=q) | Q(by_name__icontains=q) | Q(detail__icontains=q) | Q(action__icontains=q))
    areas = AuditLog.objects.order_by().values_list("area", flat=True).distinct()
    return render(request, "panel/audit.html", {"nav": nav(request), "section": "audit", "page": page(request, qs, 50), "q": q, "area": area, "areas": sorted(areas)})

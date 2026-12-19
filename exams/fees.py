"""Monthly fees: what is owed, what was paid and the resulting status. Staff-only data (see FeeAccount).

A month is Paid when the payments for it cover the fee, Partial when some money came in, Due when
nothing did, and Overdue when a month that has already ended is not fully paid. Status is computed
from the fee and the payments, never stored, so it cannot disagree with them.
"""
from datetime import date

from django.db.models import Sum
from django.utils import timezone

PAID, PARTIAL, DUE, OVERDUE = "paid", "partial", "due", "overdue"
LABELS = {PAID: "Paid", PARTIAL: "Partial", DUE: "Due", OVERDUE: "Overdue"}


def first_of(d):
    return d.replace(day=1)


def parse_month(text, default=None):
    """'2026-12' -> date(2026, 12, 1); anything else -> default."""
    try:
        y, m = str(text).split("-")
        return date(int(y), int(m), 1)
    except (ValueError, TypeError):
        return default


def next_month(d):
    return date(d.year + (d.month == 12), d.month % 12 + 1, 1)


def months(start, end):
    """Every month from start to end inclusive."""
    out, d = [], first_of(start)
    while d <= end:
        out.append(d)
        d = next_month(d)
    return out


def status(fee, paid, month, today=None):
    today = today or timezone.localdate()
    if paid >= fee:
        return PAID
    if month < first_of(today):
        return OVERDUE
    return PARTIAL if paid else DUE


def admission_paid(user):
    return user.fee_payments.filter(voided=False, purpose="admission").aggregate(s=Sum("amount"))["s"] or 0


def one_time_status(fee, paid):
    return PAID if paid >= fee else (PARTIAL if paid else DUE)


def paid_by_month(user):
    rows = user.fee_payments.filter(voided=False, purpose="monthly").values("month").annotate(s=Sum("amount"))
    return {r["month"]: r["s"] for r in rows}


def ledger(account, user):
    """Month-by-month rows (newest first) from the first charged month to this month."""
    today = timezone.localdate()
    if account.kind == account.ONE_TIME:
        paid = admission_paid(user)
        return [{"month": account.start_month, "fee": account.one_time_fee, "paid": paid, "left": max(account.one_time_fee - paid, 0),
                 "status": one_time_status(account.one_time_fee, paid), "label": "Admission fee (one-time)"}]
    paid = paid_by_month(user)
    rows = []
    for m in months(account.start_month, first_of(today)):
        p = paid.get(m, 0)
        rows.append({"month": m, "fee": account.monthly_fee, "paid": p, "left": max(account.monthly_fee - p, 0),
                     "status": status(account.monthly_fee, p, m, today)})
    return rows[::-1]


def owed(rows):
    """Total still unpaid across every month of a ledger."""
    return sum(r["left"] for r in rows)


def batch_fee_for(user):
    """The BatchFee of the student's class and batch year, or None."""
    from .models import BatchFee
    p = getattr(user, "profile", None)
    if not p or not p.level or not p.batch_year:
        return None
    return BatchFee.objects.filter(level=p.level, batch_year=p.batch_year).first()


def record_month(batch, month, regular=None, charged=None):
    """Remember what the batch's fee is for a month (the current fee unless given). Safe to repeat."""
    from .models import BatchFeeMonth
    obj, _ = BatchFeeMonth.objects.update_or_create(
        batch=batch, month=first_of(month),
        defaults={"regular": batch.monthly_fee if regular is None else regular,
                  "charged": batch.effective_fee if charged is None else charged})
    return obj


# ---- the payment log ----------------------------------------------------------------------------
_WATCHED = (("amount", "amount", lambda v: f"৳{v}"), ("month", "month", lambda v: f"{v:%b %Y}"), ("paid_on", "date", lambda v: f"{v:%d %b %Y}"),
            ("method", "method", str), ("reference", "receipt no.", lambda v: v or "none"), ("note", "note", lambda v: v or "none"))


def snapshot(pay):
    """The editable fields of a payment, to compare with after it is changed."""
    return {f: getattr(pay, f) for f, _, _ in _WATCHED}


def changes(old, pay):
    """'amount ৳300 → ৳500; method cash → bkash' for whatever changed since `old`."""
    return "; ".join(f"{label} {show(old[f])} → {show(getattr(pay, f))}" for f, label, show in _WATCHED if old[f] != getattr(pay, f))


def log_payment(pay, action, by, detail=""):
    from .models import FeeLog
    u = pay.user
    return FeeLog.objects.create(payment_id=pay.pk, user=u, student_name=u.get_full_name() or u.username, action=action, amount=pay.amount,
                                 month=pay.month, detail=detail[:500], by=by, by_name=by.get_username())

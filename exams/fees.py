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


def paid_by_month(user):
    rows = user.fee_payments.filter(voided=False).values("month").annotate(s=Sum("amount"))
    return {r["month"]: r["s"] for r in rows}


def ledger(account, user):
    """Month-by-month rows (newest first) from the first charged month to this month."""
    today = timezone.localdate()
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

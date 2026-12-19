"""Money across all students: what a month should bring in, what it did, and who still owes.

Built on the same rules as fees.py (a monthly student owes their fee for every month from the first
charged month; a one-time student owes a single admission fee). Everything is computed from FeeAccount
and FeePayment on request, nothing is stored. Staff-only data.
"""
from collections import defaultdict
from urllib.parse import quote

from django.contrib.auth import get_user_model
from django.db.models import Sum

from . import fees
from .models import FeeAccount, FeePayment

User = get_user_model()

BN_MONTHS = ["জানুয়ারি", "ফেব্রুয়ারি", "মার্চ", "এপ্রিল", "মে", "জুন", "জুলাই", "আগস্ট", "সেপ্টেম্বর", "অক্টোবর", "নভেম্বর", "ডিসেম্বর"]


def plain_students():
    return User.objects.filter(is_superuser=False, is_staff=False, groups__isnull=True, guardian_of__isnull=True)


def load():
    """Every student's fee account (with profile) plus all live payments, in three queries."""
    accounts = list(FeeAccount.objects.filter(user__in=plain_students()).select_related("user", "user__profile"))
    monthly = defaultdict(int)
    for uid, m, s in FeePayment.objects.filter(voided=False, purpose="monthly").values_list("user", "month").annotate(s=Sum("amount")):
        monthly[(uid, m)] = s
    admission = dict(FeePayment.objects.filter(voided=False, purpose="admission").values_list("user").annotate(s=Sum("amount")))
    return {"accounts": accounts, "monthly": monthly, "admission": admission, "book": fees.FeeBook()}


def charge(data, a, month):
    """(fee, paid) this account is charged for `month`, or None when nothing is charged then."""
    if a.kind == FeeAccount.ONE_TIME:
        # An admission fee is counted once, in the month the student was admitted.
        return (a.one_time_fee, min(data["admission"].get(a.user_id, 0), a.one_time_fee)) if a.start_month == month and a.one_time_fee else None
    fee = data["book"].fee(a, month)
    if not fee or a.start_month > month or month > fees.last_charged(a.user, month):
        return None
    return fee, min(data["monthly"].get((a.user_id, month), 0), fee)


def month_figures(data, month, batch_of=None):
    """Expected, collected, outstanding and rate for a month; with `batch_of(user)` also the same per batch."""
    tot = {"expected": 0, "collected": 0, "students": 0}
    per = defaultdict(lambda: {"expected": 0, "collected": 0, "students": 0})
    for a in data["accounts"]:
        c = charge(data, a, month)
        if not c:
            continue
        fee, paid = c
        rows = [tot] + ([per[batch_of(a.user) or "No class set"]] if batch_of else [])
        for r in rows:
            r["expected"] += fee
            r["collected"] += paid
            r["students"] += 1
    for r in [tot, *per.values()]:
        r["outstanding"] = r["expected"] - r["collected"]
        r["rate"] = round(100 * r["collected"] / r["expected"]) if r["expected"] else 0
    return tot, dict(sorted(per.items()))


def trend(data, end, n=12):
    """The last n months up to `end`, oldest first, each with its figures."""
    ms, d = [], end
    for _ in range(n):
        ms.append(d)
        d = d.replace(year=d.year - (d.month == 1), month=(d.month - 2) % 12 + 1)
    return [{"month": m, **month_figures(data, m)[0]} for m in reversed(ms)]


def received(month):
    """Money that came in during the calendar month (by the date it was paid), by method, whatever it was for."""
    nxt = fees.next_month(month)
    rows = (FeePayment.objects.filter(voided=False, paid_on__gte=month, paid_on__lt=nxt).values_list("method").annotate(s=Sum("amount")))
    names, out = dict(FeePayment.METHODS), []
    got = dict(rows)
    for key, label in FeePayment.METHODS:
        if got.get(key):
            out.append({"method": label, "amount": got[key]})
    return out, sum(got.values())


def dues(data, today, overdue_only=False, include_left=False):
    """Every student who owes, with the total and the months it is for. Largest debt first.

    A monthly student owes each month from their first charged month to the current one, unless the
    current month is excluded with overdue_only (a month is only overdue once it has ended)."""
    last = fees.first_of(today)
    if overdue_only:
        last = last.replace(year=last.year - (last.month == 1), month=(last.month - 2) % 12 + 1)
    out = []
    for a in data["accounts"]:
        gone = bool(getattr(a.user.profile, "left_on", None))
        if gone and not include_left:
            continue
        if a.kind == FeeAccount.ONE_TIME:
            paid = data["admission"].get(a.user_id, 0)
            left = a.one_time_fee - paid
            if left > 0 and (not overdue_only or a.start_month <= last):
                out.append({"a": a, "u": a.user, "owed": left, "months": [], "admission": True, "left_batch": gone})
            continue
        owed, ms = 0, []
        for m in fees.months(a.start_month, min(last, fees.last_charged(a.user, today))):
            left = data["book"].fee(a, m) - data["monthly"].get((a.user_id, m), 0)
            if left > 0:
                owed += left
                ms.append(m)
        if owed:
            out.append({"a": a, "u": a.user, "owed": owed, "months": ms, "admission": False, "left_batch": gone})
    return sorted(out, key=lambda r: (-r["owed"], r["u"].first_name, r["u"].username))


def whatsapp_number(*phones):
    """The first usable Bangladeshi mobile as an international number for wa.me ('01712345678' -> '8801712345678'), or ''."""
    for p in phones:
        d = "".join(ch for ch in (p or "") if ch.isdigit())
        if d.startswith("880") and len(d) == 13:
            return d
        if d.startswith("0") and len(d) == 11:
            return "88" + d
        if d.startswith("1") and len(d) == 10:
            return "880" + d
    return ""


def month_name(m):
    return f"{BN_MONTHS[m.month - 1]} {m.year}"


def reminder(name, batch, row):
    """The ready-to-send WhatsApp text (Bengali) for one student who owes."""
    what = "ভর্তি ফি" if row["admission"] else (", ".join(month_name(m) for m in row["months"]) + " মাসের বেতন")
    batch_part = f" ({batch})" if batch else ""
    return (f"আসসালামু আলাইকুম। {name}{batch_part} এর {what} বাবদ মোট ৳{row['owed']} বকেয়া আছে। "
            "অনুগ্রহ করে দ্রুত পরিশোধ করার অনুরোধ রইল। — অন্বেষা একাডেমিক এন্ড এডমিশন কেয়ার")


def whatsapp_link(number, text):
    return f"https://wa.me/{number}?text={quote(text)}" if number else ""

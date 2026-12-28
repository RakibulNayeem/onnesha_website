"""Free vs Premium. One place decides who is Premium and what Free is limited to."""
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

DAYS = 365
FREE_EXAMS_PER_WEEK = 2
FREE_QUESTIONS = 100        # per subject and question type (MCQ / CQ / SQ) on the Free plan
MODEL_TEST_SHARE = 0.4      # of every chapter's questions (each type): held back for model tests only


def pricing():
    """(price to pay, struck-through original price or None, offer end time or None), in taka,
    from the admin-edited row. An offer past its end time no longer applies."""
    from .models import PremiumPlan
    plan = PremiumPlan.objects.first() or PremiumPlan()
    expired = plan.offer_ends and plan.offer_ends <= timezone.now()
    if plan.offer_on and plan.price < plan.original_price and not expired:
        return plan.price, plan.original_price, plan.offer_ends
    return plan.original_price, None, None


def active_subscription(user):
    if not user.is_authenticated:
        return None
    return user.subscriptions.filter(status="active", ends_at__gt=timezone.now()).order_by("-ends_at").first()


def is_premium(user):
    """Staff never hit the limits, so they can test every part of the site."""
    return bool(user.is_authenticated and (user.is_staff or active_subscription(user)))


def _left(user, limit, since):
    return max(0, limit - user.exams.filter(created__gte=since).count())


def week_left(user):
    return _left(user, FREE_EXAMS_PER_WEEK, timezone.now() - timedelta(days=7))


def exams_left(user):
    """Timed exams a Free student can still start: 2 per rolling week (None = unlimited)."""
    if is_premium(user):
        return None
    return week_left(user)


def approve(sub, days=DAYS):
    """Start (or extend, when already Premium) Premium for a subscription: a year unless told otherwise."""
    now = timezone.now()
    current = active_subscription(sub.user)
    begin = current.ends_at if current and current.pk != sub.pk else now
    sub.status, sub.starts_at, sub.ends_at = "active", begin, begin + timedelta(days=days)
    sub.save(update_fields=["status", "starts_at", "ends_at"])


def pay_number():
    return getattr(settings, "PAYMENT_NUMBER", "")


def free_question_ids(subject_ids):
    """The questions a Free student may practise: for each subject and question type, the first
    FREE_QUESTIONS taken in turn from every chapter, so the free set covers the whole syllabus.
    The set is fixed (lowest ids first in each chapter), so it does not change between pages."""
    from .models import Question
    rows = Question.objects.filter(subject_id__in=subject_ids, status=Question.APPROVED, reserved=False
                                   ).order_by("id").values_list("id", "subject_id", "qtype", "chapter_id")
    groups = {}
    for pk, subject, qtype, chapter in rows:
        groups.setdefault((subject, qtype), {}).setdefault(chapter, []).append(pk)
    free = set()
    for chapters in groups.values():
        queues = [list(reversed(ids)) for _, ids in sorted(chapters.items(), key=lambda c: min(c[1]))]
        picked = 0
        while picked < FREE_QUESTIONS and queues:
            for q in list(queues):
                free.add(q.pop())
                picked += 1
                if not q:
                    queues.remove(q)
                if picked == FREE_QUESTIONS:
                    break
    return free


def _spread(ids, k):
    """k of `ids`, evenly spaced through the list (the same ones every time)."""
    m = len(ids)
    return [pk for i, pk in enumerate(ids) if (i + 1) * k // m > i * k // m] if k > 0 else []


# Whole papers kept for model tests: every question stays held back, outside the 40% balancing.
MODEL_TEST_ONLY = ["অন্বেষা মডেল টেস্ট ২০২৭ — রসায়ন পূর্ণ সিলেবাস"] + [
    "নিউটন স্পেশাল মডেল টেস্ট ২০২৭ — " + f"{n:02d}".translate(str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")) for n in range(1, 33)]


def reserve_for_model_tests(subject_ids=None, Question=None):
    """Hold back exactly MODEL_TEST_SHARE (40%, rounded) of every chapter's approved questions, for each
    type (MCQ / CQ / SQ; numericals stay open): those appear only in model tests, never in the bank or practice. A chapter
    below the share has open questions held back; one above it has held-back questions released.
    Either way the change is spread evenly through the chapter by id, and questions already on the
    right side stay put, so running it again changes nothing. `Question` may be passed in (a data
    migration's historical model). Returns how many questions changed."""
    if Question is None:
        from .models import Question
    qs = Question.objects.filter(status="approved").exclude(qtype="num")   # numericals are never drawn into model tests
    qs = qs.exclude(source__name__in=MODEL_TEST_ONLY)
    if subject_ids is not None:
        qs = qs.filter(subject_id__in=list(subject_ids))
    groups = {}
    rows = qs.order_by("id").values_list("id", "subject_id", "chapter_id", "qtype", "reserved")
    for pk, subject, chapter, qtype, reserved in rows:
        groups.setdefault((subject, chapter, qtype), ([], []))[0 if reserved else 1].append(pk)
    hold, release = [], []
    for held, open_ in groups.values():
        extra = len(held) - round((len(held) + len(open_)) * MODEL_TEST_SHARE)
        if extra > 0:
            release += _spread(held, extra)
        else:
            hold += _spread(open_, -extra)
    for ids, flag in ((hold, True), (release, False)):
        for i in range(0, len(ids), 500):
            Question.objects.filter(pk__in=ids[i:i + 500]).update(reserved=flag)
    return len(hold) + len(release)


def grant(user, days):
    """Staff gives a student `days` of Premium (after any current period), without a payment."""
    from .models import Subscription
    sub = Subscription.objects.create(user=user, method="admin", amount=0, status=Subscription.PENDING)
    approve(sub, days)
    return sub


def revoke(user):
    """End the student's Premium now."""
    user.subscriptions.filter(status="active", ends_at__gt=timezone.now()).update(ends_at=timezone.now())

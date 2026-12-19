"""A student's published marks, as the student sees them on their own profile."""
from decimal import Decimal

from .models import Mark


def report(user):
    """Rows (newest first) with a percentage each, plus the overall average over the tests taken.
    Marks of assessments the admin has not published yet are never included."""
    rows, pcts = [], []
    marks = Mark.objects.filter(user=user, assessment__published=True).select_related("assessment").order_by("-assessment__date", "-pk")
    for m in marks:
        a = m.assessment
        pct = None if m.absent or m.score is None or not a.total else float(m.score / Decimal(a.total) * 100)
        if pct is not None:
            pcts.append(pct)
        rows.append({"assessment": a, "score": m.score, "absent": m.absent, "remark": m.remark,
                     "pct": None if pct is None else round(pct),
                     "passed": None if pct is None or a.pass_marks is None else m.score >= a.pass_marks})
    return {"rows": rows, "average": round(sum(pcts) / len(pcts)) if pcts else None, "taken": len(pcts)}

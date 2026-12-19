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


# ---- rankings: report cards and merit lists (staff) -------------------------------------------------
def _pct(m):
    a = m.assessment
    return None if m.absent or m.score is None or not a.total else float(m.score / Decimal(a.total) * 100)


def assessment_ranking(a):
    """Everyone with marks in one assessment, best first. Equal scores share a rank; absentees come last, unranked."""
    rows = [{"user": m.user, "score": m.score, "absent": m.absent, "remark": m.remark, "pct": _pct(m)} for m in a.marks.select_related("user", "user__profile")]
    scored = sorted((r for r in rows if r["pct"] is not None), key=lambda r: (-r["score"], r["user"].first_name, r["user"].username))
    for i, r in enumerate(scored):
        r["rank"] = 1 + sum(1 for x in scored if x["score"] > r["score"])
        r["passed"] = None if a.pass_marks is None else r["score"] >= a.pass_marks
    rest = sorted((r for r in rows if r["pct"] is None), key=lambda r: (r["user"].first_name, r["user"].username))
    for r in rest:
        r["rank"], r["passed"] = None, None
    avg = round(sum(r["pct"] for r in scored) / len(scored), 1) if scored else None
    return scored + rest, avg


def overall_ranking(level, year, published_only=False):
    """Students of a batch ranked by their average percentage over every assessment they sat."""
    from django.contrib.auth import get_user_model
    from .models import Mark
    qs = Mark.objects.filter(user__profile__level=level, user__profile__batch_year=year).select_related("assessment", "user", "user__profile")
    if published_only:
        qs = qs.filter(assessment__published=True)
    by = {}
    for m in qs:
        p = _pct(m)
        d = by.setdefault(m.user_id, {"user": m.user, "pcts": [], "sat": 0, "absent": 0})
        if p is None:
            d["absent"] += m.absent
        else:
            d["pcts"].append(p)
    rows = [{"user": d["user"], "avg": round(sum(d["pcts"]) / len(d["pcts"]), 1), "sat": len(d["pcts"]), "absent": d["absent"]} for d in by.values() if d["pcts"]]
    rows.sort(key=lambda r: (-r["avg"], r["user"].first_name, r["user"].username))
    for r in rows:
        r["rank"] = 1 + sum(1 for x in rows if x["avg"] > r["avg"])
    return rows


def report_card(user, published_only=False):
    """One student's results with their position in each assessment, and their average against the class per subject."""
    from .models import Mark
    qs = Mark.objects.filter(user=user).select_related("assessment").order_by("assessment__date", "pk")
    if published_only:
        qs = qs.filter(assessment__published=True)
    rows, subj, pcts = [], {}, []
    for m in qs:
        a = m.assessment
        ranked, class_avg = assessment_ranking(a)
        me = next((r for r in ranked if r["user"].pk == user.pk), None)
        p = _pct(m)
        if p is not None:
            pcts.append(p)
            subj.setdefault(a.subject or "General", {"mine": [], "class": []})["mine"].append(p)
            subj[a.subject or "General"]["class"].append(class_avg)
        rows.append({"assessment": a, "score": m.score, "absent": m.absent, "remark": m.remark, "pct": None if p is None else round(p),
                     "rank": me["rank"] if me else None, "of": sum(1 for r in ranked if r["pct"] is not None), "class_avg": class_avg, "passed": me["passed"] if me else None})
    subjects = [{"name": k, "mine": round(sum(v["mine"]) / len(v["mine"]), 1), "class": round(sum(v["class"]) / len(v["class"]), 1), "n": len(v["mine"])} for k, v in sorted(subj.items())]
    return {"rows": rows, "subjects": subjects, "average": round(sum(pcts) / len(pcts), 1) if pcts else None}

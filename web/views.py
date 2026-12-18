from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from exams.forms import AcademicForm
from exams.models import Profile


def _academic_missing(prof):
    return not prof.level or not prof.batch_year or (prof.uses_division and not prof.division)


def home(request):
    ctx = {"exam_url": settings.EXAM_URL, "courses": course_cards()}
    if request.user.is_authenticated:
        prof, _ = Profile.objects.get_or_create(user=request.user)
        if _academic_missing(prof):
            ctx["academic_form"] = AcademicForm(instance=prof)
    return render(request, "web/home.html", ctx)


@login_required(login_url="account_login")
@require_POST
def academic(request):
    """Save class, department and batch year; the exam site reads the same profile."""
    prof, _ = Profile.objects.get_or_create(user=request.user)
    form = AcademicForm(request.POST, instance=prof)
    if form.is_valid():
        form.save()
    return redirect("web_home")


TEACHERS = {
    "shafayet": {
        "name": "শাফায়েত আজমীর", "img": "shafayet-azmir", "role": "",
        "meta": ["রুয়েট · CSE'16", "৯+ বছরের অভিজ্ঞতা"],
        "bullets": ["প্রাক্তন ক্যাডেট, মির্জাপুর ক্যাডেট কলেজ", "প্রাক্তন ইন্সট্রাক্টর, উদ্ভাস", "একাডেমিক সদস্য, ফিজিক্স অলিম্পিয়াড", "ইঞ্জিনিয়ারিং ও বিশ্ববিদ্যালয় ভর্তি কোর্সে পাঠদানে অভিজ্ঞ", "নবম–দ্বাদশ শ্রেণির পাঠদানে অভিজ্ঞ"],
    },
    "rakibul": {
        "name": "রাকিবুল নাঈম", "img": "rakibul-naeem", "role": "পরিচালক · অন্বেষা",
        "meta": ["রুয়েট · CSE'17", "৮+ বছরের অভিজ্ঞতা"],
        "bullets": ["পরিচালক · অংকভার্স", "ইঞ্জিনিয়ারিং ও বিশ্ববিদ্যালয় ভর্তি কোর্সে পাঠদানে অভিজ্ঞ", "নবম–দ্বাদশ শ্রেণির পাঠদানে অভিজ্ঞ"],
    },
}

PROVIDES = [
    ("bi-layers", "বেসিক থেকে অ্যাডভান্সড লেভেল পর্যন্ত", "গোড়া থেকে শুরু করে ধাপে ধাপে উঁচু স্তর পর্যন্ত।"),
    ("bi-lightbulb", "ধারণাভিত্তিক পাঠদান", "মুখস্থ নয়, বুঝে পড়া।"),
    ("bi-clipboard-check", "সাপ্তাহিক ও মাসিক নিয়মিত পরীক্ষা", "নিয়মিত যাচাইয়ে নিজের অবস্থান জানো।"),
    ("bi-person-heart", "প্রতিটি শিক্ষার্থীর দুর্বলতা অনুযায়ী আলাদা মনোযোগ", "প্রতিটি শিক্ষার্থীর অগ্রগতির দিকে আলাদা নজর।"),
    ("bi-award", "অভিজ্ঞ শিক্ষক", "রুয়েটিয়ান শিক্ষকদের পাঠদান।"),
]

ALL5 = ["পদার্থবিজ্ঞান", "রসায়ন", "সাধারণ গণিত", "উচ্চতর গণিত", "আইসিটি"]
_SSC_SUBJECTS = [("পদার্থবিজ্ঞান", "shafayet"), ("রসায়ন", None), ("সাধারণ গণিত", "rakibul"),
                 ("উচ্চতর গণিত", "rakibul"), ("আইসিটি", "rakibul")]

COURSES = {
    "hsc28": {
        "title": "HSC-28 (একাদশ শ্রেণি)", "cls": "একাদশ", "accent": "#2563d9", "icon": "bi-mortarboard",
        "tagline": "নতুন করে শুরু করার এখনই সময়",
        "summary": "HSC-28 নতুন ব্যাচ · এইচএসসি প্রস্তুতি কোচিং",
        "group": "নতুন HSC ২৮ ব্যাচ", "free": True, "full": True,
        "subjects": [("পদার্থবিজ্ঞান", "shafayet"), ("উচ্চতর গণিত", "rakibul"), ("আইসিটি", "rakibul")],
    },
    "ssc28": {
        "title": "দশম শ্রেণি (SSC-28)", "cls": "দশম", "accent": "#d9742b", "icon": "bi-journal-check",
        "tagline": "বিজ্ঞান বিভাগ · নতুন ব্যাচ",
        "summary": "দশম শ্রেণির বিজ্ঞান বিভাগ · নতুন ব্যাচ · এসএসসি-২৮ প্রস্তুতি",
        "group": "দশম শ্রেণির নতুন ব্যাচ", "free": True, "full": True, "subjects": _SSC_SUBJECTS,
    },
    "ssc29": {
        "title": "নবম শ্রেণি (SSC-29)", "cls": "নবম", "accent": "#1b7f8e", "icon": "bi-journal-bookmark",
        "tagline": "বিজ্ঞান বিভাগ · নতুন ব্যাচ",
        "summary": "নবম শ্রেণির বিজ্ঞান বিভাগ · নতুন ব্যাচ · এসএসসি-২৯ প্রস্তুতি",
        "group": "নবম শ্রেণির নতুন ব্যাচ", "free": True, "full": True, "subjects": _SSC_SUBJECTS,
    },
    "class8": {
        "title": "অষ্টম শ্রেণি", "cls": "অষ্টম", "accent": "#7c5cc4", "icon": "bi-award",
        "tagline": "বৃত্তি পরীক্ষার জন্য নিয়মিত ক্লাস ও মডেল টেস্ট",
        "summary": "বৃত্তি পরীক্ষার জন্য নিয়মিত ক্লাস ও মডেল টেস্ট",
        "group": "", "free": False, "full": False, "subjects": [("বৃত্তি প্রস্তুতি কোচিং", None)],
    },
}


def course_cards():
    return [{"slug": k, **c, "subject_names": [n for n, _ in c["subjects"]]} for k, c in COURSES.items()]


def course(request, slug):
    c = COURSES.get(slug)
    if not c:
        raise Http404
    subjects = [{"name": n, "teacher": TEACHERS.get(t)} for n, t in c["subjects"]]
    keys = list(dict.fromkeys(t for _, t in c["subjects"] if t))
    teachers = []
    for k in keys:
        subs = [n for n, t in c["subjects"] if t == k]
        teachers.append({**TEACHERS[k], "subjects": subs})
    ctx = {"c": c, "slug": slug, "subjects": subjects, "teachers": teachers, "provides": PROVIDES,
           "others": [x for x in course_cards() if x["slug"] != slug], "exam_url": settings.EXAM_URL}
    return render(request, "web/course.html", ctx)

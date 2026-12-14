"""Load questions from a transcribed data file (see exams/data/ssc_physics/*.txt).

    python manage.py import_bank exams/data/ssc_physics/ch01.txt

Safe to run again: a question is matched by subject + chapter + text, so re-runs update instead of duplicating.
Each question goes into a bank named after the first board/year it carries (e.g. "ঢাকা বোর্ড ২০২৩").
Questions without a valid printed answer are skipped, never guessed.
A ninth field, if present, is the explanation (shown after answering). Optional headers: "@bank NAME" puts every question in that bank; "@reserved 1" holds them back for self-test exams;
"@chapter" may be omitted (model tests span several chapters).
"""
import re
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from exams import plans
from exams.models import Chapter, Question, Source, Subject, Track

BOARDS = {"ঢা": "ঢাকা", "রা": "রাজশাহী", "কু": "কুমিল্লা", "য": "যশোর", "চ": "চট্টগ্রাম",
          "ব": "বরিশাল", "সি": "সিলেট", "দি": "দিনাজপুর", "ম": "ময়মনসিংহ", "মাদ্রাসা": "মাদ্রাসা", "মা": "মাদ্রাসা"}
BN = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
GENERAL_BANK = "উদ্ভাস এসএসসি প্রশ্নব্যাংক ২০২৬"
ANS = {"a", "b", "c", "d"}
SEP = " || "


TAG = re.compile(r"^\s*([^\s.\'’‘]+)\.?\s*(?:বো\.?)?\s*(?:[\'’‘]\s*([০-৯0-9]{2}))?\s*$")


def bank_for(refs):
    """First board+year in a reference string -> (bank name, year, 'board'), or None.

    "ঢা. বো.; ব. বো.'২৪; চ. বো.'২২" : a year applies to the boards listed before it, so the
    primary bank here is Dhaka 2024 (the first board named)."""
    pending, pairs = [], []
    for part in re.split(r"[;,]", refs):
        m = TAG.match(part.strip())
        if not m or m.group(1) not in BOARDS:
            continue
        pending.append(m.group(1))
        if m.group(2):
            pairs += [(b, 2000 + int(m.group(2).translate(BN))) for b in pending]
            pending = []
    if not pairs:
        return None
    board, year = pairs[0]
    bn_year = str(year).translate(str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯"))
    return f"{BOARDS[board]} বোর্ড {bn_year}", year, "board"


def source_for(head, refs, track_slug):
    """(name, year, kind) of the bank a question goes into: the file's @bank, else its first board/year,
    else the general bank. HSC board papers are named "ঢাকা বোর্ড (এইচএসসি) ২০২৫" so they never merge
    with the SSC paper of the same board and year."""
    if "bank" in head:
        return head["bank"], 2026, "other"
    found = bank_for(refs)
    if not found:
        return GENERAL_BANK, 2026, "other"
    name, year, kind = found
    if track_slug == "hsc":
        name = name.replace(" বোর্ড ", " বোর্ড (এইচএসসি) ")
    return name, year, kind


class Command(BaseCommand):
    help = "Import transcribed MCQs from a data file."

    def add_arguments(self, parser):
        parser.add_argument("files", nargs="+")
        parser.add_argument("--dry-run", action="store_true")

    @transaction.atomic
    def handle(self, *args, **opts):
        total = skipped = 0
        touched = set()
        for path in opts["files"]:
            head, rows = {}, []
            for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
                if not line.strip() or line.startswith("#"):
                    continue
                if line.startswith("@"):
                    k, _, v = line[1:].partition(" ")
                    head[k] = v.strip()
                else:
                    rows.append((n, line))
            for need in ("track", "subject"):
                if need not in head:
                    raise CommandError(f"{path}: missing @{need} header")
            tslug, tname, tkind = head["track"].split(" ", 2)
            track, _ = Track.objects.get_or_create(slug=tslug, defaults={"name": tname, "kind": tkind})
            subject, _ = Subject.objects.get_or_create(track=track, name=head["subject"])
            touched.add(subject.pk)
            chapter, cname = None, "(no chapter)"
            if "chapter" in head:
                order, cname = head["chapter"].split(" ", 1)
                chapter, _ = Chapter.objects.update_or_create(subject=subject, name=cname, defaults={"order": int(order)})   # the file's number (NCTB order) wins
            reserved = head.get("reserved") == "1"   # @reserved 1 -> held back for self-test exams
            kept = 0
            for n, line in rows:
                f = line.split(SEP)
                if len(f) not in (8, 9):
                    raise CommandError(f"{path}:{n}: expected 8 fields (9 with an explanation) separated by '{SEP}', got {len(f)}")
                no, refs, ans, text, *opts_ = [x.strip() for x in f]
                expl = opts_.pop().replace(" ¶ ", "\n") if len(opts_) == 5 else ""
                if ans not in ANS or not all(opts_) or not text:
                    skipped += 1
                    self.stderr.write(f"skip {path}:{n} (Q{no}) - no valid answer/options")
                    continue
                text = text.replace(" ¶ ", "\n")
                name, year, kind = source_for(head, refs, tslug)
                source, _ = Source.objects.get_or_create(name=name, defaults={"kind": kind, "year": year})
                if not opts["dry_run"]:
                    # The stem alone is not unique ("নিচের কোনটি মৌলিক রাশি?" appears twice with different
                    # options), so a question is identified by its stem and its four options together.
                    Question.objects.update_or_create(
                        subject=subject, chapter=chapter, text=text, qtype=Question.MCQ,
                        option_a=opts_[0], option_b=opts_[1], option_c=opts_[2], option_d=opts_[3],
                        defaults=dict(source=source, refs=refs, correct=ans, explanation=expl, status=Question.APPROVED),
                        create_defaults=dict(source=source, refs=refs, correct=ans, explanation=expl, status=Question.APPROVED, reserved=reserved))   # @reserved only marks new questions; reserve_for_model_tests keeps the 40% after that
                kept += 1
            total += kept
            self.stdout.write(f"{path}: {kept} questions -> {subject.name} / {cname}")
        held = 0 if opts["dry_run"] else plans.reserve_for_model_tests(touched)   # keep every chapter at 40% held back
        self.stdout.write(self.style.SUCCESS(f"done: {total} imported, {skipped} skipped, {held} moved to keep 40% held back for model tests"))

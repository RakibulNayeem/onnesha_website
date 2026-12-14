"""Load short questions (SQ) from a transcribed data file (see exams/data/ssc_math/sq*.txt).

    python manage.py import_sq exams/data/ssc_math/sq02.txt

Same @headers as import_bank (@track, @subject, @chapter, @bank, @reserved). One line per question:
    no || refs (as printed) || question || solution (may be empty)      (¶ = line break)
Safe to re-run: an SQ is matched by subject + chapter + question text.
"""
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from exams.management.commands.import_bank import SEP, source_for
from exams import plans
from exams.models import Chapter, Question, Source, Subject, Track


class Command(BaseCommand):
    help = "Import transcribed short questions from a data file."

    def add_arguments(self, parser):
        parser.add_argument("files", nargs="+")
        parser.add_argument("--type", choices=[Question.SQ, Question.NUM], default=Question.SQ,
                            help="sq (default) or num: numerical problems with worked solutions")

    @transaction.atomic
    def handle(self, *args, **opts):
        total = 0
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
                    f = [x.strip() for x in line.split("||")]
                    if len(f) != 4 or not f[2]:
                        raise CommandError(f"{path}:{n}: expected 'no{SEP}refs{SEP}question{SEP}solution'")
                    rows.append(f)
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
            reserved = head.get("reserved") == "1"
            for _no, refs, text, solution in rows:
                name, year, kind = source_for(head, refs, tslug)
                source, _ = Source.objects.get_or_create(name=name, defaults={"kind": kind, "year": year})
                Question.objects.update_or_create(
                    subject=subject, chapter=chapter, text=text.replace(" ¶ ", "\n"), qtype=opts["type"],
                    defaults=dict(source=source, refs=refs, explanation=solution.replace(" ¶ ", "\n"),
                                  status=Question.APPROVED),
                    create_defaults=dict(source=source, refs=refs, explanation=solution.replace(" ¶ ", "\n"),
                                  status=Question.APPROVED, reserved=reserved))   # @reserved only marks new questions; reserve_for_model_tests keeps the 40% after that
            total += len(rows)
            self.stdout.write(f"{path}: {len(rows)} {opts['type']} questions -> {subject.name} / {cname}")
        held = plans.reserve_for_model_tests(touched)   # keep every chapter at 40% held back
        self.stdout.write(self.style.SUCCESS(f"done: {total} {opts['type']} questions imported, {held} moved to keep 40% held back for model tests"))

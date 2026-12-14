"""Hold back exactly 40% of every chapter's questions (MCQ, CQ and SQ separately) for model tests only.

    python manage.py reserve_model_tests

The importers run this for the subjects they touch, so it is only needed after adding or
approving questions some other way (the panel, the admin). Safe to run any number of times."""
from django.core.management.base import BaseCommand

from exams import plans


class Command(BaseCommand):
    help = "Hold back exactly 40% of each chapter's questions, per type, for model tests."

    def handle(self, *args, **opts):
        n = plans.reserve_for_model_tests()
        self.stdout.write(self.style.SUCCESS(f"{n} questions moved to keep every chapter at 40% held back for model tests"))

"""Parent sign-ins. A guardian has their own account linked to one student and can read that student's profile,
marks and test results (never fees or payments). Students and staff can add one; only an Admin can remove it."""
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction

from .models import GuardianLink, Profile

User = get_user_model()
MAX_GUARDIANS = 2


def is_guardian(user):
    return user.is_authenticated and GuardianLink.objects.filter(guardian=user).exists()


def create(student, name, username, password, relation="", added_by=None):
    """Create the guardian's account and link it. Raises ValidationError with a readable message."""
    username = (username or "").strip()
    if not username:
        raise ValidationError("Enter a username (a phone number works well).")
    if student.guardians.count() >= MAX_GUARDIANS:
        raise ValidationError(f"A student can have at most {MAX_GUARDIANS} guardian accounts.")
    if student.is_staff or GuardianLink.objects.filter(guardian=student).exists():
        raise ValidationError("This account cannot have guardians.")
    User._meta.get_field("username").run_validators(username)
    if User.objects.filter(username__iexact=username).exists():
        raise ValidationError(f"“{username}” is already taken. Choose another username.")
    validate_password(password)
    with transaction.atomic():
        g = User.objects.create_user(username, "", password, first_name=(name or "").strip()[:150])
        Profile.objects.get_or_create(user=g)
        GuardianLink.objects.create(student=student, guardian=g, relation=(relation or "").strip()[:30], added_by=added_by)
    return g

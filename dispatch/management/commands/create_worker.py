import os

from django.contrib.auth import get_user_model, password_validation
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from dispatch.permissions import ROLE_GROUPS


class Command(BaseCommand):
    help = "Provision a dispatcher or technician from REPAIR_USER_* environment variables."

    @transaction.atomic
    def handle(self, *args, **options):
        role = os.getenv("REPAIR_USER_ROLE", "")
        username = os.getenv("REPAIR_USER_USERNAME", "").strip().lower()
        full_name = os.getenv("REPAIR_USER_NAME", "").strip()
        password = os.getenv("REPAIR_USER_PASSWORD", "")
        if role not in ROLE_GROUPS or not username or not full_name:
            raise CommandError("Set REPAIR_USER_ROLE, REPAIR_USER_USERNAME, and REPAIR_USER_NAME.")
        first_name, _, last_name = full_name.partition(" ")
        user = get_user_model()(username=username, first_name=first_name, last_name=last_name)
        try:
            user.full_clean(exclude=["password"])
            password_validation.validate_password(password, user)
        except ValidationError as error:
            raise CommandError(" ".join(error.messages)) from error
        user.set_password(password)
        user.save()
        group, _ = Group.objects.get_or_create(name=ROLE_GROUPS[role])
        user.groups.add(group)
        self.stdout.write(self.style.SUCCESS(f"Created {role} account {username}."))

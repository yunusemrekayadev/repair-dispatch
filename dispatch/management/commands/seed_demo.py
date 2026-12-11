import os
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from dispatch.models import Appliance, EventKind, JobEvent, PartRequest, Priority, ServiceJob, Stage
from dispatch.permissions import DISPATCHER, ROLE_GROUPS, TECHNICIAN, role_for
from dispatch.workflow import log_change

FIXTURES = [
    {
        "demo_key": "washer-drain",
        "title": "Washer won’t drain",
        "title_tr": "Çamaşır makinesi su boşaltmıyor",
        "description": "Water remains in the drum at the end of the cycle. The customer paused the machine.",
        "description_tr": "Program sonunda tamburda su kalıyor. Müşteri makineyi durdurdu.",
        "customer": "Alex Sample",
        "district": "Kadıköy",
        "appliance": Appliance.WASHER,
        "priority": Priority.URGENT,
        "stage": Stage.INTAKE,
    },
    {
        "demo_key": "fridge-warm",
        "title": "Refrigerator running warm",
        "title_tr": "Buzdolabı soğutmuyor",
        "description": "The refrigerator compartment is warm while the freezer still operates.",
        "description_tr": "Dondurucu çalışırken soğutucu bölmesi yeterince soğutmuyor.",
        "customer": "Deniz Sample",
        "district": "Beşiktaş",
        "appliance": Appliance.FRIDGE,
        "priority": Priority.URGENT,
        "stage": Stage.SCHEDULED,
        "worker": 1,
        "hours": 3,
    },
    {
        "demo_key": "dishwasher-leak",
        "title": "Dishwasher door leak",
        "title_tr": "Bulaşık makinesi kapağı su sızdırıyor",
        "description": "Water pools below the dishwasher door during the main wash.",
        "description_tr": "Ana yıkama sırasında bulaşık makinesinin önünde su birikiyor.",
        "customer": "Ece Sample",
        "district": "Üsküdar",
        "appliance": Appliance.DISHWASHER,
        "stage": Stage.PARTS,
        "worker": 2,
        "hours": -28,
    },
    {
        "demo_key": "oven-fan",
        "title": "Oven fan stops mid-cycle",
        "title_tr": "Fırın fanı program sırasında duruyor",
        "description": "The convection fan stops after the appliance has heated for a short time.",
        "description_tr": "Cihaz bir süre ısındıktan sonra konveksiyon fanı duruyor.",
        "customer": "Morgan Sample",
        "district": "Şişli",
        "appliance": Appliance.OVEN,
        "stage": Stage.DIAGNOSING,
        "worker": 1,
        "hours": -25,
    },
    {
        "demo_key": "dryer-drum",
        "title": "Dryer drum not turning",
        "title_tr": "Kurutma makinesi tamburu dönmüyor",
        "description": "The dryer starts, but the drum stops rotating during the cycle.",
        "description_tr": "Kurutma makinesi çalışıyor ancak program sırasında tambur dönmüyor.",
        "customer": "Lina Sample",
        "district": "Ataşehir",
        "appliance": Appliance.DRYER,
        "stage": Stage.REPAIRING,
        "worker": 2,
        "hours": -23,
    },
    {
        "demo_key": "washer-noise",
        "title": "Washer shaking on spin",
        "title_tr": "Makine sıkmada sarsılıyor",
        "description": "Strong vibration was reported during the final spin.",
        "description_tr": "Son sıkma sırasında yoğun titreşim bildirildi.",
        "customer": "Jamie Sample",
        "district": "Maltepe",
        "appliance": Appliance.WASHER,
        "stage": Stage.COMPLETED,
        "worker": 1,
        "hours": -51,
    },
    {
        "demo_key": "oven-display",
        "title": "Oven display intermittently blank",
        "title_tr": "Fırın ekranı zaman zaman kararıyor",
        "description": "The display intermittently goes dark while the appliance is idle.",
        "description_tr": "Cihaz boşta beklerken ekran zaman zaman kararıyor.",
        "customer": "Işıl Sample",
        "district": "Sarıyer",
        "appliance": Appliance.OVEN,
        "stage": Stage.SCHEDULED,
        "worker": 2,
        "hours": 28,
    },
]


class Command(BaseCommand):
    help = "Create isolated fictional repair records and role-based demo accounts."

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEMO:
            raise CommandError("Set REPAIR_DEMO=true on a demo instance before seeding fixtures.")
        password = os.getenv("REPAIR_DEMO_PASSWORD", "")
        if len(password) < 12:
            raise CommandError("Set REPAIR_DEMO_PASSWORD to at least 12 characters.")
        users = []
        for username, name, role in [
            ("demo-dispatcher", ("Selin", "Arslan"), DISPATCHER),
            ("demo-technician", ("Emre", "Kaya"), TECHNICIAN),
            ("demo-technician-2", ("Nora", "Kaya"), TECHNICIAN),
        ]:
            group, _ = Group.objects.get_or_create(name=ROLE_GROUPS[role])
            user, created = get_user_model().objects.get_or_create(
                username=username,
                defaults={"first_name": name[0], "last_name": name[1]},
            )
            if created:
                user.set_password(password)
                user.save(update_fields=["password"])
                user.groups.add(group)
            elif not user.is_active or role_for(user) != role:
                raise CommandError(
                    f"Existing account {username} does not have the expected demo role."
                )
            users.append(user)

        now = timezone.localtime().replace(second=0, microsecond=0, minute=0)
        created_count = 0
        for fixture in FIXTURES:
            fields = fixture.copy()
            worker = fields.pop("worker", None)
            hours = fields.pop("hours", 0)
            key = fields.pop("demo_key")
            fields["address"] = f"Demo service address · {fields['district']}"
            if worker is not None:
                fields["technician"] = users[worker]
                fields["starts_at"] = now + timedelta(hours=hours)
                fields["ends_at"] = fields["starts_at"] + timedelta(minutes=60)
            if fields["stage"] == Stage.COMPLETED:
                fields["completed_at"] = fields["ends_at"]
            job, created = ServiceJob.objects.get_or_create(demo_key=key, defaults=fields)
            if created:
                created_count += 1
                self.seed_events(job, users[0])
        self.stdout.write(self.style.SUCCESS(f"Demo ready. Added {created_count} work orders."))

    def seed_events(self, job, dispatcher):
        JobEvent.objects.create(
            job=job, actor=dispatcher, kind=EventKind.CREATED, to_stage=Stage.INTAKE
        )
        if not job.technician:
            return
        JobEvent.objects.create(
            job=job,
            actor=dispatcher,
            kind=EventKind.ASSIGNED,
            from_stage=Stage.INTAKE,
            to_stage=Stage.SCHEDULED,
        )
        if job.stage == Stage.SCHEDULED:
            return
        JobEvent.objects.create(
            job=job,
            actor=job.technician,
            kind=EventKind.DIAGNOSE,
            from_stage=Stage.SCHEDULED,
            to_stage=Stage.DIAGNOSING,
        )
        if job.stage == Stage.PARTS:
            PartRequest.objects.create(
                job=job,
                name="Door seal",
                name_tr="Kapak contası",
                quantity=1,
                requested_by=job.technician,
            )
            log_change(
                job,
                job.technician,
                EventKind.REQUEST_PARTS,
                Stage.DIAGNOSING,
                "The existing door seal is split.",
                "Mevcut kapak contası yırtılmış.",
            )
        if job.stage == Stage.REPAIRING:
            log_change(
                job,
                job.technician,
                EventKind.START_REPAIR,
                Stage.DIAGNOSING,
                "Replacement belt is available.",
                "Yedek kayış hazır.",
            )
        if job.stage == Stage.COMPLETED:
            JobEvent.objects.create(
                job=job,
                actor=job.technician,
                kind=EventKind.START_REPAIR,
                from_stage=Stage.DIAGNOSING,
                to_stage=Stage.REPAIRING,
            )
            log_change(
                job,
                job.technician,
                EventKind.COMPLETE,
                Stage.REPAIRING,
                "Leveled the appliance and verified a test cycle.",
                "Cihaz dengelendi ve test programı doğrulandı.",
            )

from django.conf import settings
from django.db import models
from django.db.models import F, Q


class Stage(models.TextChoices):
    INTAKE = "intake", "Intake"
    SCHEDULED = "scheduled", "Scheduled"
    DIAGNOSING = "diagnosing", "Diagnosing"
    PARTS = "parts", "Awaiting parts approval"
    REPAIRING = "repairing", "Repairing"
    COMPLETED = "completed", "Completed"


class Priority(models.TextChoices):
    ROUTINE = "routine", "Routine"
    URGENT = "urgent", "Urgent"


class Appliance(models.TextChoices):
    WASHER = "washer", "Washing machine"
    FRIDGE = "fridge", "Refrigerator"
    DISHWASHER = "dishwasher", "Dishwasher"
    OVEN = "oven", "Oven"
    DRYER = "dryer", "Dryer"
    OTHER = "other", "Other appliance"


class EventKind(models.TextChoices):
    CREATED = "created", "Request recorded"
    ASSIGNED = "assigned", "Visit scheduled"
    RESCHEDULED = "rescheduled", "Visit updated"
    DIAGNOSE = "diagnose", "Diagnosis started"
    REQUEST_PARTS = "request_parts", "Parts requested"
    APPROVE_PARTS = "approve_parts", "Parts approved"
    START_REPAIR = "start_repair", "Repair started"
    COMPLETE = "complete", "Job completed"


class ServiceJob(models.Model):
    title = models.CharField(max_length=120)
    title_tr = models.CharField(max_length=120, blank=True)
    description = models.TextField(max_length=1600)
    description_tr = models.TextField(max_length=1600, blank=True)
    customer = models.CharField(max_length=100)
    contact = models.CharField(max_length=60, blank=True)
    district = models.CharField(max_length=90)
    address = models.CharField(max_length=240)
    appliance = models.CharField(max_length=18, choices=Appliance)
    priority = models.CharField(max_length=12, choices=Priority, default=Priority.ROUTINE)
    stage = models.CharField(max_length=16, choices=Stage, default=Stage.INTAKE)
    technician = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="service_jobs",
    )
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    revision = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    demo_key = models.CharField(max_length=40, null=True, blank=True, unique=True, editable=False)

    @property
    def reference(self):
        return f"RD-{self.pk:04}"

    class Meta:
        indexes = [
            models.Index(fields=["stage", "-updated_at"], name="repair_stage_recent"),
            models.Index(fields=["technician", "starts_at"], name="repair_tech_visit"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(stage__in=Stage.values), name="repair_known_stage"),
            models.CheckConstraint(
                condition=(
                    Q(
                        stage=Stage.INTAKE,
                        technician__isnull=True,
                        starts_at__isnull=True,
                        ends_at__isnull=True,
                    )
                    | (
                        ~Q(stage=Stage.INTAKE)
                        & Q(
                            technician__isnull=False,
                            starts_at__isnull=False,
                            ends_at__isnull=False,
                            ends_at__gt=F("starts_at"),
                        )
                    )
                ),
                name="repair_valid_visit",
            ),
            models.CheckConstraint(
                condition=Q(stage=Stage.COMPLETED, completed_at__isnull=False)
                | (~Q(stage=Stage.COMPLETED) & Q(completed_at__isnull=True)),
                name="repair_valid_completion",
            ),
        ]


class JobEvent(models.Model):
    job = models.ForeignKey(ServiceJob, on_delete=models.PROTECT, related_name="events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    kind = models.CharField(max_length=20, choices=EventKind)
    from_stage = models.CharField(max_length=16, choices=Stage, blank=True)
    to_stage = models.CharField(max_length=16, choices=Stage)
    note = models.CharField(max_length=600, blank=True)
    note_tr = models.CharField(max_length=600, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        indexes = [models.Index(fields=["job", "-id"], name="repair_job_events")]


class PartRequest(models.Model):
    job = models.OneToOneField(ServiceJob, on_delete=models.PROTECT, related_name="parts_request")
    name = models.CharField(max_length=120)
    name_tr = models.CharField(max_length=120, blank=True)
    quantity = models.PositiveSmallIntegerField()
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="repair_part_requests",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="repair_part_approvals",
    )
    requested_at = models.DateTimeField(auto_now_add=True)
    approved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gte=1, quantity__lte=20),
                name="repair_part_quantity",
            ),
            models.CheckConstraint(
                condition=Q(approved_by__isnull=True, approved_at__isnull=True)
                | Q(approved_by__isnull=False, approved_at__isnull=False),
                name="repair_part_approval",
            ),
        ]


class SignInWindow(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    window = models.DateTimeField(db_index=True)
    attempts = models.PositiveIntegerField(default=0)

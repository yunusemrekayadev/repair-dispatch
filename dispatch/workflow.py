from dataclasses import dataclass
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.http import Http404
from django.utils import timezone

from .models import EventKind, JobEvent, PartRequest, ServiceJob, Stage
from .permissions import DISPATCHER, TECHNICIAN, role_for


class WorkflowError(Exception):
    def __init__(self, key, status=409):
        super().__init__(key)
        self.key = key
        self.status = status


@dataclass(frozen=True)
class Transition:
    role: str
    before: str
    after: str
    note_required: bool = True


RULES = {
    EventKind.DIAGNOSE: Transition(TECHNICIAN, Stage.SCHEDULED, Stage.DIAGNOSING, False),
    EventKind.REQUEST_PARTS: Transition(TECHNICIAN, Stage.DIAGNOSING, Stage.PARTS),
    EventKind.APPROVE_PARTS: Transition(DISPATCHER, Stage.PARTS, Stage.REPAIRING),
    EventKind.START_REPAIR: Transition(TECHNICIAN, Stage.DIAGNOSING, Stage.REPAIRING),
    EventKind.COMPLETE: Transition(TECHNICIAN, Stage.REPAIRING, Stage.COMPLETED),
}
DURATIONS = (60, 90, 120)


def visible_jobs(actor, role):
    jobs = ServiceJob.objects.all()
    if role == DISPATCHER:
        return jobs
    if role == TECHNICIAN:
        return jobs.filter(technician=actor)
    return jobs.none()


def allowed_moves(job, role):
    return [
        (kind, spec)
        for kind, spec in RULES.items()
        if spec.role == role and spec.before == job.stage
    ]


def log_change(job, actor, kind, before, note="", note_tr=""):
    return JobEvent.objects.create(
        job=job,
        actor=actor,
        kind=kind,
        from_stage=before,
        to_stage=job.stage,
        note=note,
        note_tr=note_tr,
    )


def _locked_job(job_id, actor, role):
    try:
        return visible_jobs(actor, role).select_for_update().get(pk=job_id)
    except ServiceJob.DoesNotExist as error:
        raise Http404 from error


def _check_revision(job, revision):
    if job.revision != revision:
        raise WorkflowError("stale")


@transaction.atomic
def create_job(*, actor, values):
    if role_for(actor) != DISPATCHER:
        raise WorkflowError("access_denied", 403)
    job = ServiceJob.objects.create(**values)
    log_change(job, actor, EventKind.CREATED, "")
    return job


@transaction.atomic
def assign_visit(*, job_id, actor, technician, starts_at, duration, revision, note=""):
    if role_for(actor) != DISPATCHER:
        raise WorkflowError("access_denied", 403)
    job = _locked_job(job_id, actor, DISPATCHER)
    _check_revision(job, revision)
    if job.stage not in (Stage.INTAKE, Stage.SCHEDULED):
        raise WorkflowError("invalid_stage")
    if timezone.is_naive(starts_at) or starts_at <= timezone.now() or duration not in DURATIONS:
        raise WorkflowError("invalid_visit", 422)
    user_model = get_user_model()
    try:
        technician = user_model.objects.select_for_update().get(pk=technician.pk, is_active=True)
    except user_model.DoesNotExist as error:
        raise WorkflowError("invalid_technician", 422) from error
    if role_for(technician) != TECHNICIAN:
        raise WorkflowError("invalid_technician", 422)
    ends_at = starts_at + timedelta(minutes=duration)
    # Every scheduler locks this technician row before testing for overlapping visits.
    busy = (
        ServiceJob.objects.filter(
            technician=technician,
            starts_at__lt=ends_at,
            ends_at__gt=starts_at,
        )
        .exclude(pk=job.pk)
        .exclude(stage=Stage.COMPLETED)
    )
    if busy.exists():
        raise WorkflowError("overlap")
    before = job.stage
    job.stage = Stage.SCHEDULED
    job.technician = technician
    job.starts_at = starts_at
    job.ends_at = ends_at
    job.revision += 1
    job.save(
        update_fields=["stage", "technician", "starts_at", "ends_at", "revision", "updated_at"]
    )
    kind = EventKind.ASSIGNED if before == Stage.INTAKE else EventKind.RESCHEDULED
    log_change(job, actor, kind, before, note)
    return job


@transaction.atomic
def advance_job(*, job_id, actor, action, revision, note="", part_name="", quantity=None):
    role = role_for(actor)
    job = _locked_job(job_id, actor, role)
    rule = RULES.get(action)
    if not rule:
        raise WorkflowError("invalid_stage", 422)
    if rule.role != role:
        raise WorkflowError("access_denied", 403)
    _check_revision(job, revision)
    if job.stage != rule.before:
        raise WorkflowError("invalid_stage")
    note = note.strip()
    if len(note) > 600 or (rule.note_required and len(note) < 6):
        raise WorkflowError("invalid_note", 422)
    if action == EventKind.REQUEST_PARTS:
        part_name = part_name.strip()
        if (
            not 2 <= len(part_name) <= 120
            or not isinstance(quantity, int)
            or not 1 <= quantity <= 20
        ):
            raise WorkflowError("invalid_part", 422)
        PartRequest.objects.create(job=job, name=part_name, quantity=quantity, requested_by=actor)
    elif action == EventKind.APPROVE_PARTS:
        updated = PartRequest.objects.filter(job=job, approved_at__isnull=True).update(
            approved_at=timezone.now(),
            approved_by=actor,
        )
        if updated != 1:
            raise WorkflowError("invalid_stage")

    job.stage = rule.after
    job.revision += 1
    if action == EventKind.COMPLETE:
        job.completed_at = timezone.now()
    job.save(update_fields=["stage", "revision", "completed_at", "updated_at"])
    log_change(job, actor, action, rule.before, note)
    return job

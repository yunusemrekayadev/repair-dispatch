from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import DatabaseError, connection, transaction
from django.db.models import Case, Count, Q, Value, When
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .copy import for_language
from .forms import IntakeForm, MoveForm, ScheduleForm
from .models import Priority, SignInWindow, Stage
from .permissions import DISPATCHER, TECHNICIAN, role_for, workspace
from .workflow import (
    RULES,
    WorkflowError,
    advance_job,
    allowed_moves,
    assign_visit,
    create_job,
    visible_jobs,
)

DEMO_USERS = {DISPATCHER: "demo-dispatcher", TECHNICIAN: "demo-technician"}


@never_cache
@require_GET
def health(_request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT EXISTS (SELECT 1 FROM dispatch_servicejob)")
    except DatabaseError:
        return JsonResponse({"status": "unavailable"}, status=503)
    return JsonResponse({"status": "ok"})


def _attempt(request):
    now = timezone.now()
    window = now.replace(second=0, microsecond=0)
    key = salted_hmac("repair_dispatch.sign_in", request.META.get("REMOTE_ADDR", "")).hexdigest()
    with transaction.atomic():
        entry, _ = SignInWindow.objects.select_for_update().get_or_create(
            key=key,
            defaults={"window": window},
        )
        if entry.window != window:
            entry.window = window
            entry.attempts = 0
        if entry.attempts >= 24:
            return False
        entry.attempts += 1
        entry.save(update_fields=["window", "attempts"])
    return True


def _destination(request):
    target = request.POST.get("next", request.GET.get("next", ""))
    if target and url_has_allowed_host_and_scheme(
        target,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return target
    return reverse("dispatch:board")


def _login_context(request, problem=None):
    return {"demo": settings.DEMO, "problem": problem, "next_url": _destination(request)}


def _start_session(request, user):
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    SignInWindow.objects.filter(window__lt=timezone.now() - timedelta(days=1)).delete()
    return redirect(_destination(request))


@never_cache
@require_http_methods(["GET", "POST"])
def sign_in(request):
    if request.user.is_authenticated and role_for(request.user):
        return redirect("dispatch:board")
    if request.method == "POST":
        if not _attempt(request):
            return render(
                request, "dispatch/login.html", _login_context(request, "login_limited"), status=429
            )
        user = authenticate(
            request,
            username=request.POST.get("username", "").strip().lower()[:150],
            password=request.POST.get("password", ""),
        )
        if user is not None and role_for(user):
            return _start_session(request, user)
        return render(
            request, "dispatch/login.html", _login_context(request, "bad_login"), status=401
        )
    return render(request, "dispatch/login.html", _login_context(request))


@never_cache
@require_POST
def demo_sign_in(request):
    if not settings.DEMO:
        raise Http404
    demo_user = DEMO_USERS.get(request.POST.get("role"))
    if not demo_user:
        raise Http404
    if not _attempt(request):
        return render(
            request, "dispatch/login.html", _login_context(request, "login_limited"), status=429
        )
    user = get_object_or_404(get_user_model(), username=demo_user, is_active=True)
    if role_for(user) != request.POST.get("role"):
        raise PermissionDenied
    return _start_session(request, user)


@never_cache
@require_POST
def sign_out(request):
    logout(request)
    return redirect("dispatch:login")


def _ordered(query):
    return query.select_related("technician").order_by(
        Case(When(priority=Priority.URGENT, then=Value(0)), default=Value(1)),
        "-updated_at",
        "-pk",
    )


def _upcoming(jobs):
    return (
        jobs.select_related("technician")
        .filter(
            starts_at__gte=timezone.now(),
        )
        .exclude(stage=Stage.COMPLETED)
        .order_by("starts_at", "pk")
    )


@workspace()
@require_GET
def board(request):
    jobs = visible_jobs(request.user, request.repair_role)
    counts = dict(jobs.values_list("stage").annotate(total=Count("pk")))
    metrics = [
        ("inbox", "pending_intake", counts.get(Stage.INTAKE, 0), "intake"),
        (
            "calendar",
            "active_visits",
            sum(
                counts.get(stage, 0)
                for stage in (
                    Stage.SCHEDULED,
                    Stage.DIAGNOSING,
                    Stage.REPAIRING,
                )
            ),
            "scheduled",
        ),
        ("box", "awaiting_parts", counts.get(Stage.PARTS, 0), "parts"),
        ("check", "resolved", counts.get(Stage.COMPLETED, 0), "completed"),
    ]
    if request.repair_role == TECHNICIAN:
        metrics = metrics[1:]
    return render(
        request,
        "dispatch/board.html",
        {
            "jobs": _ordered(jobs)[:7],
            "metrics": metrics,
            "visits": _upcoming(jobs)[:4],
        },
    )


@workspace()
@require_GET
def jobs(request):
    query = visible_jobs(request.user, request.repair_role)
    search = request.GET.get("q", "").strip()[:100]
    stage = request.GET.get("stage", "")
    if search:
        match = (
            Q(title__icontains=search)
            | Q(title_tr__icontains=search)
            | Q(district__icontains=search)
        )
        reference = search.upper().removeprefix("RD-")
        if reference.isascii() and reference.isdecimal() and len(reference) <= 18:
            match |= Q(pk=int(reference))
        query = query.filter(match)
    if stage in Stage.values:
        query = query.filter(stage=stage)
    page = Paginator(_ordered(query), 12).get_page(request.GET.get("page"))
    querystring = request.GET.copy()
    querystring.pop("page", None)
    return render(
        request,
        "dispatch/jobs.html",
        {
            "jobs": page,
            "page": page,
            "stage": stage,
            "stages": Stage.values,
            "search": search,
            "querystring": querystring.urlencode(),
        },
    )


@workspace()
@require_GET
def visits(request):
    visits_page = Paginator(_upcoming(visible_jobs(request.user, request.repair_role)), 20)
    page = visits_page.get_page(request.GET.get("page"))
    return render(request, "dispatch/visits.html", {"visits": page, "page": page})


@workspace(DISPATCHER)
@require_http_methods(["GET", "POST"])
def new_job(request):
    form = IntakeForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        job = create_job(actor=request.user, values=form.cleaned_data)
        messages.success(request, for_language()["created_message"])
        return redirect("dispatch:detail", pk=job.pk)
    return render(
        request,
        "dispatch/new_job.html",
        {"form": form},
        status=422 if request.method == "POST" else 200,
    )


def _visible_job(request, pk):
    return get_object_or_404(
        visible_jobs(request.user, request.repair_role).select_related(
            "technician",
            "parts_request__requested_by",
            "parts_request__approved_by",
        ),
        pk=pk,
    )


def _detail(request, job, *, problem=None, supplied=None, status=200):
    moves = []
    for action, _ in allowed_moves(job, request.repair_role):
        form = (
            supplied[1]
            if supplied and supplied[0] == action
            else MoveForm(
                action=action,
                prefix=action,
                initial={"revision": job.revision},
            )
        )
        moves.append((action, form))
    schedule_form = None
    if request.repair_role == DISPATCHER and job.stage in (Stage.INTAKE, Stage.SCHEDULED):
        schedule_form = (
            supplied[1]
            if supplied and supplied[0] == "schedule"
            else ScheduleForm(job=job, prefix="schedule")
        )
    return render(
        request,
        "dispatch/detail.html",
        {
            "job": job,
            "problem": problem,
            "moves": moves,
            "schedule_form": schedule_form,
            "events": job.events.select_related("actor"),
            "part": getattr(job, "parts_request", None),
        },
        status=status,
    )


@workspace()
@require_GET
def detail(request, pk):
    return _detail(request, _visible_job(request, pk))


@workspace(DISPATCHER)
@require_POST
def schedule(request, pk):
    job = _visible_job(request, pk)
    form = ScheduleForm(request.POST, job=job, prefix="schedule")
    if not form.is_valid():
        return _detail(request, job, problem="form_error", supplied=("schedule", form), status=422)
    try:
        assign_visit(job_id=pk, actor=request.user, **form.cleaned_data)
    except WorkflowError as error:
        fresh = _visible_job(request, pk)
        provided = None if error.key in {"stale", "invalid_stage"} else ("schedule", form)
        return _detail(request, fresh, problem=error.key, supplied=provided, status=error.status)
    messages.success(request, for_language()["scheduled_message"])
    return redirect("dispatch:detail", pk=pk)


@workspace()
@require_POST
def move(request, pk, action):
    job = _visible_job(request, pk)
    rule = RULES.get(action)
    if not rule:
        raise Http404
    if rule.role != request.repair_role:
        raise PermissionDenied
    form = MoveForm(request.POST, action=action, prefix=action)
    if not form.is_valid():
        return _detail(request, job, problem="form_error", supplied=(action, form), status=422)
    try:
        advance_job(job_id=pk, actor=request.user, action=action, **form.cleaned_data)
    except WorkflowError as error:
        fresh = _visible_job(request, pk)
        provided = None if error.key in {"stale", "invalid_stage"} else (action, form)
        return _detail(request, fresh, problem=error.key, supplied=provided, status=error.status)
    messages.success(request, for_language()["updated_message"])
    return redirect("dispatch:detail", pk=pk)

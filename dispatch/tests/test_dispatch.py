from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connections
from django.http import Http404
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from dispatch.models import Appliance, EventKind, Priority, ServiceJob, Stage
from dispatch.permissions import DISPATCHER, ROLE_GROUPS, TECHNICIAN
from dispatch.workflow import WorkflowError, advance_job, assign_visit, create_job


def worker(name, role, password=None):
    user = get_user_model().objects.create_user(name, password=password)
    group, _ = Group.objects.get_or_create(name=ROLE_GROUPS[role])
    user.groups.add(group)
    return user


def order_data(title="Washer loses power"):
    return {
        "title": title,
        "title_tr": "Çamaşır makinesi kapanıyor",
        "appliance": Appliance.WASHER,
        "priority": Priority.ROUTINE,
        "customer": "Test Customer",
        "district": "Kadıköy",
        "address": "Sample Avenue 10",
        "description": "The appliance turns off during the spin cycle.",
    }


class WorkflowTests(TestCase):
    def setUp(self):
        self.dispatcher = worker("dispatcher", DISPATCHER)
        self.technician = worker("tech", TECHNICIAN)
        self.colleague = worker("other", TECHNICIAN)
        self.job = create_job(actor=self.dispatcher, values=order_data())
        self.visit = timezone.now() + timedelta(days=1)

    def schedule(self, job=None, *, starts_at=None, revision=None, actor=None, technician=None):
        job = job or self.job
        return assign_visit(
            job_id=job.pk,
            actor=actor or self.dispatcher,
            technician=technician or self.technician,
            starts_at=starts_at or self.visit,
            duration=60,
            revision=job.revision if revision is None else revision,
        )

    def move(self, job, action, *, actor=None, note="", **values):
        return advance_job(
            job_id=job.pk,
            actor=actor or self.technician,
            action=action,
            revision=job.revision,
            note=note,
            **values,
        )

    def test_parts_path_records_actors_and_history(self):
        job = self.schedule()
        job = self.move(job, EventKind.DIAGNOSE)
        job = self.move(
            job,
            EventKind.REQUEST_PARTS,
            note="The drain pump failed.",
            part_name="Drain pump",
            quantity=2,
        )
        self.assertEqual(job.stage, Stage.PARTS)
        self.assertEqual(job.parts_request.requested_by_id, self.technician.pk)
        self.assertEqual(job.parts_request.quantity, 2)
        with self.assertRaisesMessage(WorkflowError, "access_denied"):
            self.move(job, EventKind.APPROVE_PARTS)
        job = self.move(
            job, EventKind.APPROVE_PARTS, actor=self.dispatcher, note="Approved two units."
        )
        self.assertEqual(job.parts_request.approved_by_id, self.dispatcher.pk)
        self.assertIsNotNone(job.parts_request.approved_at)
        job = self.move(job, EventKind.COMPLETE, note="Replaced pump and tested a full cycle.")
        self.assertEqual(job.stage, Stage.COMPLETED)
        self.assertIsNotNone(job.completed_at)
        self.assertEqual(job.revision, 5)
        self.assertEqual(
            list(job.events.order_by("id").values_list("kind", flat=True)),
            [
                EventKind.CREATED,
                EventKind.ASSIGNED,
                EventKind.DIAGNOSE,
                EventKind.REQUEST_PARTS,
                EventKind.APPROVE_PARTS,
                EventKind.COMPLETE,
            ],
        )

    def test_no_parts_path_rejects_wrong_stage_and_short_note(self):
        job = self.schedule()
        with self.assertRaisesMessage(WorkflowError, "invalid_stage"):
            self.move(job, EventKind.COMPLETE)
        job = self.move(job, EventKind.DIAGNOSE)
        with self.assertRaisesMessage(WorkflowError, "invalid_note"):
            self.move(job, EventKind.START_REPAIR, note="ok")
        with self.assertRaisesMessage(WorkflowError, "invalid_part"):
            self.move(
                job, EventKind.REQUEST_PARTS, note="Housing damaged.", part_name="Cap", quantity=0
            )
        job = self.move(job, EventKind.START_REPAIR, note="Reset the circuit breaker.")
        self.assertEqual(
            self.move(job, EventKind.COMPLETE, note="Test cycle passed.").stage, Stage.COMPLETED
        )
        self.assertEqual(job.events.count(), 5)

    def test_overlap_rejected_and_back_to_back_allowed(self):
        self.schedule()
        second_job = create_job(actor=self.dispatcher, values=order_data("Dryer stops"))
        with self.assertRaisesMessage(WorkflowError, "overlap"):
            self.schedule(second_job, starts_at=self.visit + timedelta(minutes=30))
        adjacent = self.schedule(second_job, starts_at=self.visit + timedelta(hours=1))
        self.assertEqual(adjacent.starts_at, self.visit + timedelta(hours=1))

    def test_stale_revision_preserves_saved_visit(self):
        scheduled = self.schedule()
        with self.assertRaisesMessage(WorkflowError, "stale"):
            self.schedule(scheduled, revision=0, starts_at=self.visit + timedelta(days=1))
        scheduled.refresh_from_db()
        self.assertEqual(scheduled.starts_at, self.visit)
        self.assertEqual(scheduled.events.count(), 2)

    def test_dispatch_and_assigned_technician_roles_are_enforced(self):
        with self.assertRaisesMessage(WorkflowError, "access_denied"):
            create_job(actor=self.technician, values=order_data())
        with self.assertRaisesMessage(WorkflowError, "invalid_visit"):
            self.schedule(starts_at=timezone.now() - timedelta(days=1))
        with self.assertRaisesMessage(WorkflowError, "invalid_technician"):
            self.schedule(technician=self.dispatcher)
        with self.assertRaisesMessage(WorkflowError, "access_denied"):
            self.schedule(actor=self.technician)
        job = self.schedule()
        with self.assertRaises(Http404):
            self.move(job, EventKind.DIAGNOSE, actor=self.colleague)


class ConcurrentSchedulingTests(TransactionTestCase):
    def test_two_dispatchers_cannot_book_same_technician_for_same_window(self):
        actors = (worker("first", DISPATCHER), worker("second", DISPATCHER))
        technician = worker("tech", TECHNICIAN)
        jobs = [create_job(actor=actor, values=order_data()) for actor in actors]
        starts_at = timezone.now() + timedelta(days=2)
        ready = Barrier(2, timeout=10)

        def attempt_booking(pair):
            actor, job = pair
            try:
                ready.wait()
                assign_visit(
                    job_id=job.pk,
                    actor=actor,
                    technician=technician,
                    duration=60,
                    starts_at=starts_at,
                    revision=0,
                )
                return "saved"
            except WorkflowError as error:
                return error.key
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attempt_booking, zip(actors, jobs, strict=True)))
        self.assertCountEqual(results, ["saved", "overlap"])
        self.assertEqual(ServiceJob.objects.filter(stage=Stage.SCHEDULED).count(), 1)


@override_settings(DEMO=False, ALLOWED_HOSTS=["testserver"], SESSION_COOKIE_SECURE=False)
class ViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.dispatcher = worker("dispatcher", DISPATCHER, "Sample-dispatcher-29")
        cls.technician = worker("demo-technician", TECHNICIAN)
        cls.job = create_job(actor=cls.dispatcher, values=order_data())

    def test_localized_pages_and_switch_keep_queue_filters(self):
        self.client.force_login(self.dispatcher)
        self.assertContains(self.client.get("/en/"), "Dispatch overview")
        self.assertContains(self.client.get("/tr/"), "Servis operasyonları")
        filtered = self.client.get("/en/work-orders/", {"q": "KD-404", "stage": Stage.INTAKE})
        self.assertContains(filtered, "/tr/work-orders/?q=KD-404&amp;stage=intake")
        self.assertNotContains(filtered, self.job.title)
        self.assertContains(
            self.client.get("/en/work-orders/", {"q": self.job.reference}),
            self.job.title,
        )
        self.assertContains(self.client.get("/en/visits/"), "There are no upcoming visits.")

    def test_intake_and_schedule_validate_fields_and_revision(self):
        self.client.force_login(self.dispatcher)
        self.assertEqual(self.client.post("/en/work-orders/new/", {}).status_code, 422)
        result = self.client.post("/en/work-orders/new/", order_data("Smoke from oven"))
        job = ServiceJob.objects.get(title="Smoke from oven")
        detail = f"/en/work-orders/{job.pk}/"
        self.assertRedirects(result, detail)
        starts_at = timezone.localtime(timezone.now()) + timedelta(days=2)
        schedule = {
            "schedule-technician": self.technician.pk,
            "schedule-starts_at": starts_at.strftime("%Y-%m-%dT%H:%M"),
            "schedule-duration": 60,
            "schedule-revision": 0,
        }
        url = detail + "schedule/"
        self.assertEqual(
            self.client.post(url, {**schedule, "schedule-duration": 42}).status_code, 422
        )
        self.assertRedirects(self.client.post(url, schedule), detail)
        stale = self.client.post(url, schedule)
        self.assertContains(stale, "Someone updated this work order", status_code=409)
        self.assertContains(stale, f"/tr/work-orders/{job.pk}/", status_code=409)

    def test_technician_cannot_view_unassigned_order_or_create_one(self):
        self.client.force_login(self.technician)
        self.assertContains(self.client.get("/en/"), "My service board")
        self.assertNotContains(self.client.get("/en/work-orders/"), self.job.title)
        prefix = f"/en/work-orders/{self.job.pk}/"
        self.assertEqual(self.client.get(prefix).status_code, 404)
        self.assertEqual(self.client.post(prefix + "schedule/").status_code, 403)
        self.assertEqual(self.client.get("/en/work-orders/new/").status_code, 403)

    def test_login_rejects_external_redirect_and_logout_requires_post(self):
        self.assertRedirects(self.client.get("/en/"), "/en/sign-in/?next=/en/")
        self.assertEqual(
            self.client.post("/en/sign-in/", {"username": "dispatcher"}).status_code, 401
        )
        login = self.client.post(
            "/en/sign-in/",
            {
                "username": "dispatcher",
                "password": "Sample-dispatcher-29",
                "next": "https://example.org/outside",
            },
        )
        self.assertRedirects(login, "/en/")
        self.assertEqual(self.client.get("/en/sign-out/").status_code, 405)
        self.assertRedirects(self.client.post("/en/sign-out/"), "/en/sign-in/")

    def test_csrf_and_disabled_demo_are_enforced(self):
        self.assertEqual(
            self.client.post("/en/sign-in/demo/", {"role": TECHNICIAN}).status_code, 404
        )
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.dispatcher)
        self.assertEqual(strict.post("/en/work-orders/new/", order_data()).status_code, 403)

    @override_settings(DEMO=True)
    def test_demo_uses_a_fixed_role_account(self):
        login = self.client.post("/en/sign-in/demo/", {"role": TECHNICIAN})
        self.assertRedirects(login, "/en/")
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.technician.pk)
        self.assertContains(self.client.get("/en/"), "Demo workspace")

    def test_health_checks_database_schema(self):
        self.assertJSONEqual(self.client.get("/healthz/").content, {"status": "ok"})

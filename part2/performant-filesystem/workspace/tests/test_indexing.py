from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import Client, SimpleTestCase, TestCase
from django.utils import timezone

from workspace.indexing import index_pool
from workspace.management.commands.run_indexers import automatic_target
from workspace.models import Item
from workspace.search_models import IndexJob


class ScalingTests(SimpleTestCase):
    def test_automatic_capacity_accounts_for_work_in_flight_and_bounds(self):
        self.assertEqual(automatic_target(0, 0, 1, 4), 1)
        self.assertEqual(automatic_target(5, 1, 1, 4), 3)
        self.assertEqual(automatic_target(200, 3, 1, 4), 4)
        self.assertEqual(automatic_target(0, 0, 2, 4), 2)


class IndexingDashboardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create(username="admin", is_superuser=True)
        cls.member = get_user_model().objects.create(username="member")
        root = Item.objects.create(name="Workspace", kind="folder")
        cls.file = Item.objects.create(name="report.pdf", parent=root, kind="file", revision=uuid4(), blob="test-blob")

    def setUp(self):
        self.client.force_login(self.admin)

    def test_worker_state_and_metrics_are_visible_only_to_admins(self):
        now = timezone.now()
        worker_id = uuid4()
        pool = index_pool()
        pool.heartbeat_at = now
        pool.workers = [{"id": str(worker_id), "pid": 100, "draining": False}]
        pool.save()
        IndexJob.objects.create(item=self.file, revision=self.file.revision, document_format="pdf",
                                state="leased", lease_worker=worker_id, lease_until=now + timedelta(seconds=5))
        IndexJob.objects.create(item=self.file, revision=uuid4(), document_format="pdf",
                                enqueued_at=now - timedelta(seconds=5))
        IndexJob.objects.create(item=self.file, revision=uuid4(), document_format="pdf", state="ready",
                                enqueued_at=now - timedelta(seconds=4), finished_at=now)
        response = self.client.get("/api/indexing/").json()
        self.assertEqual(response["workers"][0]["state"], "Indexing")
        self.assertEqual(response["waiting"], 1)
        self.assertGreaterEqual(response["oldest_wait_seconds"], 5)
        self.assertEqual(response["recent_p95_seconds"], 4)
        self.assertContains(self.client.get("/indexing/"), "Automatic scaling")
        self.assertContains(self.client.get("/indexing/?status=1"), "PID 100")

        self.client.force_login(self.member)
        anonymous = Client()
        for url in ("/api/indexing/", "/indexing/"):
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(anonymous.get(url).status_code, 302)
        self.assertEqual(self.client.post("/indexing/capacity/", {"workers": "3"}).status_code, 403)

        self.client.force_login(self.admin)
        pool.heartbeat_at = now - timedelta(seconds=20)
        pool.save(update_fields=["heartbeat_at"])
        response = self.client.get("/api/indexing/").json()
        self.assertFalse(response["online"])
        self.assertEqual(response["workers"], [])

    def test_admin_can_set_a_live_target_and_switch_back_to_auto(self):
        endpoint = "/indexing/capacity/"
        self.assertRedirects(self.client.post(endpoint, {"workers": "3"}), "/indexing/")
        self.assertEqual(index_pool().requested_workers, 3)
        self.assertEqual(self.client.post(endpoint, {"workers": "5"}).status_code, 400)
        self.assertEqual(index_pool().requested_workers, 3)
        self.assertRedirects(self.client.post(endpoint, {"workers": "auto"}), "/indexing/")
        self.assertIsNone(index_pool().requested_workers)

    def test_only_a_failed_current_revision_is_requeued_even_on_repeat_requests(self):
        failed = IndexJob.objects.create(
            item=self.file, revision=self.file.revision, document_format="pdf", state="failed",
            finished_at=timezone.now(), failure_reason="The document text could not be extracted.",
        )
        older = IndexJob.objects.create(item=self.file, revision=uuid4(), document_format="pdf", state="failed")
        self.assertContains(self.client.get("/indexing/"), failed.failure_reason)
        for _ in range(2):
            self.assertRedirects(self.client.post(f"/indexing/jobs/{failed.pk}/retry/"), "/indexing/")
        self.assertRedirects(self.client.post(f"/indexing/jobs/{older.pk}/retry/"), "/indexing/")
        failed.refresh_from_db()
        older.refresh_from_db()
        self.assertEqual(failed.state, IndexJob.State.PENDING)
        self.assertIsNone(failed.finished_at)
        self.assertEqual(failed.failure_reason, "")
        self.assertEqual(older.state, IndexJob.State.FAILED)

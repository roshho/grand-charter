from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection, connections
from django.test import TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.utils import timezone

from workspace import archives, object_storage
from workspace.blob_cache import hot_files
from workspace.indexing import reserve_replica_slot
from workspace.models import AccessRule, ArchiveJob, Item
from workspace.search_models import IndexJob, IndexReplica


@override_settings(BACKGROUND_ARCHIVES=True)
class CloudWorkspaceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.reader = users.create_user(username="reader")
        cls.other = users.create_user(username="other")
        cls.admin = users.create_user(username="admin", is_superuser=True)
        cls.root = Item.objects.create(name="Workspace", kind="folder")
        cls.folder = Item.objects.create(name="Reports", kind="folder", parent=cls.root)
        cls.nested = Item.objects.create(name="Nested", kind="folder", parent=cls.folder)
        cls.private = Item.objects.create(name="Private", kind="folder", parent=cls.root)
        AccessRule.objects.create(member=cls.reader, item=cls.folder, access="read")

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name)
        self.enterContext(self.settings(DATA_ROOT=self.path))
        self.client.force_login(self.reader)

    def file(self, directory, name, data=b"example"):
        blob = uuid4().hex
        location = self.path / "blobs"
        location.mkdir(exist_ok=True)
        (location / blob).write_bytes(data)
        return Item.objects.create(parent=directory, name=name, kind="file",
                                   blob=blob, revision=uuid4(), size=len(data))

    def enqueue(self):
        response = self.client.post("/api/downloads/archives/", [str(self.folder.pk)],
                                    content_type="application/json")
        self.assertEqual(response.status_code, 202)
        return response.json()["status_url"]

    def test_folder_prefix_search_respects_scope_and_file_denials(self):
        visible = self.file(self.nested, "INVOICE.pdf")
        denied = self.file(self.nested, "Invoice denied.pdf")
        self.file(self.folder, "Client invoice.pdf")
        self.file(self.private, "Invoice secret.pdf")
        AccessRule.objects.create(member=self.reader, item=denied, access="deny")
        args = {"folder": self.folder.pk, "q": "invoice", "mode": "name", "cursor": ""}
        response = self.client.get("/api/search/", args)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([result["id"] for result in response.json()["results"]], [str(visible.pk)])
        self.assertEqual(self.client.get("/api/search/", {**args, "folder": self.private.pk}).status_code, 404)
        self.assertContains(self.client.get("/search/", args), "In Reports and its subfolders")
        substring = self.client.get("/api/search/", {**args, "q": "voice", "mode": "name_contains"}).json()
        self.assertEqual({result["name"] for result in substring["results"]}, {"INVOICE.pdf", "Client invoice.pdf"})
        self.assertEqual(self.client.get("/api/search/", {**args, "mode": ""}).json()["results"][0]["name"],
                         "Client invoice.pdf")

    def test_background_archive_is_downloadable_and_revocation_invalidates_it(self):
        self.file(self.nested, "one.txt", b"archive payload")
        denied = self.file(self.folder, "private.txt")
        AccessRule.objects.create(member=self.reader, item=denied, access="deny")
        with patch("workspace.downloads.ARCHIVE_BYTES", 1):
            plan = self.client.get("/api/downloads/plan/", {"id": self.folder.pk})
        self.assertEqual(plan.json()["background_url"], "/api/downloads/archives/")
        url = self.enqueue()
        self.assertEqual(self.enqueue(), url)
        call_command("build_archives", "--once")
        result = self.client.get(url).json()
        self.assertEqual(result["state"], ArchiveJob.State.READY)
        response = self.client.get(result["file_url"])
        with ZipFile(BytesIO(b"".join(response.streaming_content))) as archive:
            self.assertEqual(archive.namelist(), ["Reports/Nested/one.txt"])
            self.assertEqual(archive.read(archive.namelist()[0]), b"archive payload")
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(result["file_url"]).status_code, 404)
        self.client.force_login(self.reader)
        AccessRule.objects.filter(item=self.folder, member=self.reader).update(access="deny")
        self.assertEqual(self.client.get(result["file_url"]).status_code, 404)
        job = ArchiveJob.objects.get()
        expired = self.path / "blobs" / job.blob
        job.expires_at = timezone.now() - timedelta(seconds=1)
        job.save(update_fields=["expires_at"])
        call_command("build_archives", "--once")
        self.assertFalse(expired.exists())
        self.assertFalse(ArchiveJob.objects.exists())

    @override_settings(S3_BUCKET="archive-fixture")
    def test_remote_archive_is_signed_after_revision_recheck(self):
        file = self.file(self.folder, "report.txt")
        url = self.enqueue()
        with patch.object(object_storage, "store_file") as put:
            call_command("build_archives", "--once")
            put.assert_called_once()
        endpoint = self.client.get(url).json()["file_url"]
        with patch.object(object_storage, "presign", return_value="https://objects.example/export") as sign:
            self.assertEqual(self.client.get(endpoint).status_code, 302)
            Item.objects.filter(pk=file.pk).update(revision=uuid4())
            self.assertEqual(self.client.get(endpoint).status_code, 409)
            sign.assert_called_once()

    def test_abandoned_archive_claim_can_be_recovered(self):
        self.file(self.folder, "report.txt")
        self.enqueue()
        first = archives.claim_archive()
        self.assertIsNone(archives.claim_archive())
        ArchiveJob.objects.filter(pk=first.pk).update(lease_until=timezone.now() - timedelta(seconds=1))
        second = archives.claim_archive()
        self.assertEqual(first.pk, second.pk)
        self.assertNotEqual(first.lease_token, second.lease_token)

    def test_transfer_metrics_distinguish_cache_reads_and_are_private(self):
        file = self.file(self.folder, "hot.txt")
        endpoint = "/api/storage/metrics/"
        self.assertEqual(self.client.get(endpoint).status_code, 403)
        self.client.force_login(self.admin)
        before = self.client.get(endpoint).json()["counts"]
        for _ in range(3):
            response = self.client.get(f"/items/{file.pk}/download/")
            self.assertEqual(b"".join(response.streaming_content), b"example")
        after = self.client.get(endpoint).json()["counts"]
        if hot_files.max_file_bytes:
            self.assertEqual(after["hot_cache_hits"] - before.get("hot_cache_hits", 0), 1)
            self.assertEqual(after["hot_cache_misses"] - before.get("hot_cache_misses", 0), 2)
        self.assertEqual(after["web_file_response_bytes"] - before.get("web_file_response_bytes", 0), 21)

    def test_dashboard_reports_independent_replica(self):
        IndexReplica.objects.create(id=uuid4(), host="indexer-b", pid=42, heartbeat_at=timezone.now())
        self.client.force_login(self.admin)
        state = self.client.get("/api/indexing/").json()
        self.assertTrue(state["distributed"])
        self.assertEqual(state["workers"][0]["host"], "indexer-b")


@skipUnlessDBFeature("has_select_for_update_skip_locked")
class ReplicaCapacityTests(TransactionTestCase):
    def test_postgresql_caps_replicas_across_connections_and_reuses_slot_on_disconnect(self):
        def reserve_in_worker():
            try:
                return reserve_replica_slot(1)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as workers:
            self.assertTrue(reserve_replica_slot(1))
            self.assertFalse(workers.submit(reserve_in_worker).result(timeout=3))
            connection.close()
            self.assertTrue(workers.submit(reserve_in_worker).result(timeout=3))

    def test_scaler_metric_increases_for_old_waiting_jobs_and_counts_busy_workers(self):
        now = timezone.now()
        item = Item.objects.create(kind="file", name="report.txt", blob=uuid4().hex, revision=uuid4())
        jobs = IndexJob.objects.bulk_create([
            IndexJob(item=item, revision=uuid4(), document_format="text", enqueued_at=now)
            for _ in range(5)
        ])

        def replicas():
            with connection.cursor() as cursor:
                cursor.execute("SELECT replicas FROM workspace_indexer_scale")
                return cursor.fetchone()[0]

        self.assertEqual(replicas(), 2)
        IndexJob.objects.filter(pk=jobs[0].pk).update(state="leased", lease_until=now + timedelta(seconds=30))
        IndexJob.objects.filter(pk=jobs[1].pk).update(enqueued_at=now - timedelta(seconds=20))
        self.assertEqual(replicas(), 5)

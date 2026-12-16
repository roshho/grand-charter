from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import BadRequest
from django.core.management import call_command
from django.db import connection, connections, transaction
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext

from workspace import catalog, uploads
from workspace.models import AccessRule, Item, UploadBatch


class CursorTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo")
        cls.reader = get_user_model().objects.get(username="reader")
        cls.writer = get_user_model().objects.get(username="writer")
        cls.folder = Item.objects.get(name="Drafts")
        cls.signed = Item.objects.get(name="Signed")
        cls.folders = Item.objects.bulk_create([
            Item(parent=cls.folder, kind="folder", name=f"Batch {number:03}")
            for number in range(105)
        ])
        cls.files = Item.objects.bulk_create([
            Item(parent=folder, kind="file", name="invoice", blob="a" * 64, revision=uuid4())
            for folder in cls.folders[:55]
        ])
        Item.objects.create(parent=cls.signed, kind="file", name="invoice draft", blob="b" * 64, revision=uuid4())
        Item.objects.create(parent=Item.objects.get(name="Private"), kind="file", name="invoice",
                            blob="c" * 64, revision=uuid4())

    def setUp(self):
        self.client.force_login(self.reader)

    def assert_no_count(self, queries):
        self.assertFalse(any("COUNT(" in query["sql"].upper() for query in queries))

    def test_folder_cursor_bounds_pages_and_rechecks_membership(self):
        url = f"/api/folders/{self.folder.pk}/"
        self.assertEqual(len(self.client.get(url).json()["items"]), 105)
        with CaptureQueriesContext(connection) as queries:
            first = self.client.get(url, {"cursor": ""}).json()
        self.assert_no_count(queries)
        self.assertEqual(len(first["items"]), 100)
        self.assertIsNone(first["previous_cursor"])
        token = first["next_cursor"]
        response = self.client.get("/", {"folder": self.folder.pk})
        self.assertContains(response, "Next")
        self.assertNotContains(response, "Batch 100")
        AccessRule.objects.create(member=self.reader, item=self.folders[100], access="deny")

        with CaptureQueriesContext(connection) as queries:
            second = self.client.get(url, {"cursor": token}).json()
        self.assert_no_count(queries)
        self.assertEqual([item["name"] for item in second["items"]], [f"Batch {n}" for n in range(101, 105)])
        self.assertIsNone(second["next_cursor"])
        previous = self.client.get(url, {"cursor": second["previous_cursor"]}).json()
        self.assertEqual(previous["items"], first["items"])
        self.assertEqual(self.client.get(f"/api/folders/{self.signed.pk}/", {"cursor": token}).status_code, 400)
        self.client.force_login(self.writer)
        self.assertEqual(self.client.get(url, {"cursor": token}).status_code, 400)

    def test_search_cursor_keeps_rank_and_tie_order_with_no_total_count(self):
        params = {"q": "invoice", "cursor": ""}
        with CaptureQueriesContext(connection) as queries:
            first = self.client.get("/api/search/", params).json()
            response = self.client.get("/search/", {"q": "invoice"})
        self.assert_no_count(queries)
        self.assertContains(response, "Next")
        self.assertEqual(len(first["results"]), 50)
        self.assertTrue(all(item["name"] == "invoice" for item in first["results"]))
        first_ids = [item["id"] for item in first["results"]]
        later = sorted(str(file.pk) for file in self.files if str(file.pk) not in first_ids)
        AccessRule.objects.create(member=self.reader, item_id=later[0], access="deny")
        params["cursor"] = first["next_cursor"]
        second = self.client.get("/api/search/", params).json()
        self.assertEqual([item["id"] for item in second["results"][:-1]], later[1:])
        self.assertEqual(second["results"][-1]["name"], "invoice draft")
        previous = self.client.get("/api/search/", {**params, "cursor": second["previous_cursor"]}).json()
        self.assertEqual(previous["results"], first["results"])
        self.assertEqual(self.client.get("/api/search/", {**params, "q": "draft"}).status_code, 400)
        self.assertEqual(self.client.get("/api/search/", {**params, "cursor": params["cursor"] + "x"}).status_code, 400)
        self.assertEqual(self.client.get("/api/search/", {"q": "invoice"}).json()["total"], 55)

    def test_workspace_search_opens_folders_and_reveals_a_file_beyond_the_first_page(self):
        Item.objects.bulk_create([
            Item(parent=self.folder, kind="file", name=f"before {number:03}", blob="e" * 64, revision=uuid4())
            for number in range(105)
        ])
        target = Item.objects.create(parent=self.folder, kind="file", name="closing memo.txt",
                                     blob="e" * 64, revision=uuid4())
        found = self.client.get("/", {"q": "Batch 104", "folder": self.folder.pk})
        self.assertContains(found, f'href="/?folder={self.folders[104].pk}"')
        self.assertNotContains(found, "Batch 103")

        found = self.client.get("/", {"q": "closing memo", "folder": self.folder.pk})
        self.assertContains(found, f"?folder={self.folder.pk}&amp;focus={target.pk}#selected-file")
        folder = self.client.get("/", {"folder": self.folder.pk, "focus": target.pk})
        self.assertContains(folder, 'id="selected-file"')
        self.assertContains(folder, target.name)
        self.assertContains(folder, "Previous")
        AccessRule.objects.create(member=self.reader, item=target, access="deny")
        self.assertNotContains(self.client.get("/", {"folder": self.folder.pk, "focus": target.pk}), target.name)


@skipUnlessDBFeature("has_select_for_no_key_update")
class WorkspaceLockTests(TransactionTestCase):
    def setUp(self):
        call_command("seed_demo")
        self.admin = get_user_model().objects.get(username="admin")
        self.first = Item.objects.get(name="Drafts")
        self.second = Item.objects.get(name="Signed")

    def run_in_connection(self, operation, *args, started=None):
        try:
            # A regression should fail in seconds even if PostgreSQL detects no deadlock.
            with connection.cursor() as cursor:
                cursor.execute("SET lock_timeout = '5s'")
            if started:
                started.set()
            return operation(*args)
        finally:
            connections.close_all()

    def test_independent_folder_writes_overlap_and_mutations_wait(self):
        same_started, wide_started = Event(), Event()
        with ThreadPoolExecutor(max_workers=3) as pool:
            with transaction.atomic():
                catalog.lock_item_for_write(self.first.pk, "folder")
                other = pool.submit(self.run_in_connection, catalog.create_folder,
                                    self.admin, self.second.pk, "Independent write")
                self.assertEqual(other.result(timeout=3).parent_id, self.second.pk)
                same = pool.submit(self.run_in_connection, catalog.create_folder,
                                   self.admin, self.first.pk, "Same folder", started=same_started)
                self.assertTrue(same_started.wait(timeout=2))
                with self.assertRaises(TimeoutError):
                    same.result(timeout=0.15)
                wide = pool.submit(self.run_in_connection, catalog.rename, self.admin, self.second.pk,
                                   "Renamed folder", None, started=wide_started)
                self.assertTrue(wide_started.wait(timeout=2))
                with self.assertRaises(TimeoutError):
                    wide.result(timeout=0.15)
            self.assertEqual(same.result(timeout=3).parent_id, self.first.pk)
            self.assertEqual(wide.result(timeout=3).name, "Renamed folder")

    def test_upload_batch_key_keeps_one_selection_across_parallel_destinations(self):
        batch_key = uuid4()
        entries = [{"path": "new.txt", "kind": "file", "size": 3}]
        with ThreadPoolExecutor(max_workers=1) as pool:
            started = Event()
            with transaction.atomic():
                first_plan = uploads.prepare(self.admin, self.first.pk, batch_key, entries, {})
                competing = pool.submit(self.run_in_connection, uploads.prepare, self.admin, self.second.pk,
                                        batch_key, entries, {}, started=started)
                self.assertTrue(started.wait(timeout=2))
                with self.assertRaises(TimeoutError):
                    competing.result(timeout=0.15)
            with self.assertRaisesMessage(BadRequest, "different selection"):
                competing.result(timeout=3)
        self.assertEqual(UploadBatch.objects.filter(key=batch_key).count(), 1)
        self.assertEqual(uploads.prepare(self.admin, self.first.pk, batch_key, entries, {}), first_plan)

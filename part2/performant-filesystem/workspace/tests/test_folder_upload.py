from errno import ENOSPC
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.core.management import call_command
from django.test import Client, TestCase, override_settings


class FolderUploadTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo")

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.enterContext(self.settings(DATA_ROOT=Path(temporary.name)))
        self.client.post("/login/", {"username": "writer", "password": "demo-password"})
        self.drafts = self.named(self.contents(), "Drafts")["id"]

    def contents(self, folder=None):
        response = self.client.get(f"/api/folders/{folder}/" if folder else "/api/folders/")
        self.assertEqual(response.status_code, 200)
        return response.json()["items"]

    def named(self, items, name):
        return next(item for item in items if item["name"] == name)

    def create(self, parent, name):
        response = self.client.post("/api/folders/", {"parent": parent, "name": name}, content_type="application/json")
        self.assertEqual(response.status_code, 201)
        return response.json()["id"]

    def plan(self, payload):
        return self.client.post("/api/uploads/", payload, content_type="application/json")

    def transfer(self, upload_id, data, choice=None):
        url = f"/api/uploads/{upload_id}/"
        if choice:
            url += f"?choice={choice}"
        return self.client.put(url, data, content_type="application/octet-stream")

    def test_file_size_limit_rejects_large_plans_and_applies_to_existing_transfers(self):
        pending = self.plan({"folder": self.drafts, "batch_key": str(uuid4()), "entries": [
            {"kind": "file", "path": "old-plan.bin", "size": 5},
        ]}).json()["uploads"][0]["id"]
        with self.settings(MAX_UPLOAD_BYTES=4):
            for size in (3, 4, 5):
                with self.subTest(size=size):
                    response = self.plan({"folder": self.drafts, "batch_key": str(uuid4()), "entries": [
                        {"kind": "file", "path": f"file-{size}.bin", "size": size},
                    ]})
                    if size == 5:
                        self.assertEqual(response.status_code, 413)
                        self.assertIn("file-5.bin", response.json()["error"])
                    else:
                        upload = response.json()["uploads"][0]["id"]
                        saved = self.transfer(upload, b"x" * size)
                        self.assertEqual(saved.status_code, 201)
                        with self.settings(MAX_UPLOAD_BYTES=1):
                            self.assertEqual(self.transfer(upload, b"x" * size).json(), saved.json())
            self.assertEqual(self.transfer(pending, b"12345").status_code, 413)
        self.assertEqual([item["name"] for item in self.contents(self.drafts)], ["file-3.bin", "file-4.bin"])

    @override_settings(STAGING_BUDGET_BYTES=5)
    def test_overlapping_uploads_share_staging_space_and_can_retry(self):
        plan = self.plan({"folder": self.drafts, "batch_key": str(uuid4()), "entries": [
            {"kind": "file", "path": "one.bin", "size": 3},
            {"kind": "file", "path": "two.bin", "size": 3},
        ]}).json()["uploads"]
        first, second = [item["id"] for item in plan]
        transfer = self.transfer
        blocked = []

        class OverlappingBody(BytesIO):
            def read(self, size=-1):
                blocked.append(transfer(second, b"two"))
                return super().read(size)

        completed = self.client.request(REQUEST_METHOD="PUT", PATH_INFO=f"/api/uploads/{first}/",
                                        CONTENT_LENGTH="3", CONTENT_TYPE="application/octet-stream",
                                        **{"wsgi.input": OverlappingBody(b"one")})
        self.assertEqual(completed.status_code, 201)
        self.assertEqual(blocked[0].status_code, 503)
        self.assertIn("staging", blocked[0].json()["error"].lower())
        self.assertEqual(self.transfer(second, b"two").status_code, 201)
        self.assertEqual(self.transfer(first, b"one").json()["id"], completed.json()["id"])

    @override_settings(STAGING_BUDGET_BYTES=3)
    def test_disk_full_leaves_no_partial_item_and_upload_can_retry(self):
        plan = self.plan({"folder": self.drafts, "batch_key": str(uuid4()), "entries": [
            {"kind": "file", "path": "complete.bin", "size": 3},
            {"kind": "file", "path": "retry.bin", "size": 3},
        ]}).json()["uploads"]
        self.assertEqual(self.transfer(plan[0]["id"], b"old").status_code, 201)
        upload = plan[1]["id"]

        with patch("os.fsync", side_effect=OSError(ENOSPC, "No space left on device")):
            failure = self.transfer(upload, b"new")

        self.assertEqual(failure.status_code, 507)
        self.assertIn("disk", failure.json()["error"].lower())
        self.assertEqual([item["name"] for item in self.contents(self.drafts)], ["complete.bin"])
        self.assertEqual(self.transfer(upload, b"new").status_code, 201)
        self.assertEqual([item["name"] for item in self.contents(self.drafts)], ["complete.bin", "retry.bin"])

    def test_keep_both_preserves_a_folder_with_nested_files_and_empty_directories(self):
        self.create(self.drafts, "Atlas")
        payload = {"folder": self.drafts, "batch_key": str(uuid4()), "entries": [
            {"kind": "folder", "path": "Atlas"},
            {"kind": "folder", "path": "Atlas/empty"},
            {"kind": "file", "path": "Atlas/maps/route.txt", "size": 5},
            {"kind": "file", "path": "Atlas (1)", "size": 1},
        ]}
        conflict = self.plan(payload)
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()["conflicts"], ["Atlas"])
        self.assertEqual([item["name"] for item in self.contents(self.drafts)], ["Atlas"])

        payload["choices"] = {"Atlas": "keep"}
        response = self.plan(payload)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.plan(payload).json(), response.json())
        folder = self.named(self.contents(self.drafts), "Atlas (2)")["id"]
        self.assertEqual(self.contents(self.named(self.contents(folder), "empty")["id"]), [])
        maps = self.named(self.contents(folder), "maps")["id"]
        upload = next(entry["id"] for entry in response.json()["uploads"] if entry["path"].endswith("route.txt"))
        self.assertEqual(self.transfer(upload, b"north").status_code, 201)
        self.assertEqual(self.contents(maps)[0]["name"], "route.txt")

    def test_a_skipped_folder_does_not_recreate_its_children_on_retry(self):
        original = self.create(self.drafts, "Atlas")
        payload = {
            "folder": self.drafts, "batch_key": str(uuid4()), "choices": {"Atlas": "skip"},
            "entries": [
                {"kind": "folder", "path": "Atlas/empty"},
                {"kind": "file", "path": "Atlas/map.txt", "size": 1},
            ],
        }
        for _ in range(2):
            response = self.plan(payload)
            self.assertEqual(response.status_code, 201)
            self.assertEqual(response.json(), {"uploads": [], "skipped": ["Atlas"]})
        self.assertEqual(self.named(self.contents(self.drafts), "Atlas")["id"], original)
        self.assertEqual(self.contents(original), [])

    def test_late_conflict_can_be_retried_without_replacing_completed_siblings(self):
        response = self.plan({"folder": self.drafts, "batch_key": str(uuid4()), "entries": [
            {"kind": "file", "path": "Atlas/route.txt", "size": 5},
            {"kind": "file", "path": "Atlas/map.txt", "size": 3},
        ]})
        self.assertEqual(response.status_code, 201)
        entries = {entry["path"]: entry["id"] for entry in response.json()["uploads"]}
        folder = self.named(self.contents(self.drafts), "Atlas")["id"]
        occupied = self.create(folder, "map.txt")
        self.assertEqual(self.transfer(entries["Atlas/route.txt"], b"north").status_code, 201)
        conflict = self.transfer(entries["Atlas/map.txt"], b"map")
        self.assertEqual(conflict.status_code, 409)
        completed = self.transfer(entries["Atlas/map.txt"], b"map", choice="keep")
        self.assertEqual(completed.status_code, 201)
        self.assertEqual(completed.json()["name"], "map (1).txt")
        self.assertEqual(self.named(self.contents(folder), "map.txt")["id"], occupied)
        self.assertIn("route.txt", [item["name"] for item in self.contents(folder)])

    def test_permission_loss_prevents_a_planned_file_from_being_committed(self):
        response = self.plan({"folder": self.drafts, "batch_key": str(uuid4()), "entries": [
            {"kind": "file", "path": "Atlas/route.txt", "size": 5},
        ]})
        self.assertEqual(response.status_code, 201)
        upload_id = response.json()["uploads"][0]["id"]
        destination = self.named(self.contents(self.drafts), "Atlas")["id"]
        admin = Client()
        admin.post("/login/", {"username": "admin", "password": "demo-password"})
        change = admin.post(f"/api/items/{destination}/permissions/", {
            "member": "writer", "access": "read",
        }, content_type="application/json")
        self.assertEqual(change.status_code, 200)
        self.assertEqual(self.transfer(upload_id, b"north").status_code, 403)
        self.assertEqual(self.contents(destination), [])

    def test_an_invalid_tree_is_rejected_without_creating_any_folders(self):
        for paths in (("Atlas", "Atlas/../route.txt"), ("Atlas", "Atlas/route.txt")):
            response = self.plan({"folder": self.drafts, "batch_key": str(uuid4()), "entries": [
                {"kind": "file", "path": paths[0], "size": 5},
                {"kind": "file", "path": paths[1], "size": 5},
            ]})
            self.assertEqual(response.status_code, 400)
            self.assertEqual(self.contents(self.drafts), [])

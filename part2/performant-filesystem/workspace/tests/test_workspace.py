import json
import tempfile
from io import StringIO
from pathlib import Path
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase

from workspace.models import AccessRule, Item


class WorkspaceTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo")

    def test_writer_can_create_folder_but_reader_can_only_browse(self):
        writer = Client()
        self.assertEqual(writer.post("/login/", {"username": "writer", "password": "demo-password"}).status_code, 302)
        folders = writer.get("/api/folders/").json()
        drafts = next(item["id"] for item in folders["items"] if item["name"] == "Drafts")
        response = writer.post("/api/folders/", {"parent": drafts, "name": "New folder"}, content_type="application/json")
        self.assertEqual(response.status_code, 201)

        reader = Client()
        reader.post("/login/", {"username": "reader", "password": "demo-password"})
        folder = reader.get(f"/api/folders/{drafts}/").json()
        self.assertIn("New folder", [item["name"] for item in folder["items"]])
        self.assertEqual(reader.post("/api/folders/", {"parent": drafts, "name": "Denied"}, content_type="application/json").status_code, 403)
        self.assertNotIn("Private", [item["name"] for item in reader.get("/api/folders/").json()["items"]])

    def test_retry_after_upload_commit_returns_the_same_downloadable_file(self):
        with tempfile.TemporaryDirectory() as directory, self.settings(DATA_ROOT=Path(directory)):
            self.client.post("/login/", {"username": "writer", "password": "demo-password"})
            drafts = next(item["id"] for item in self.client.get("/api/folders/").json()["items"] if item["name"] == "Drafts")
            payload = b"One file in the workspace.\n"
            plan = self.client.post("/api/uploads/", {
                "folder": drafts,
                "batch_key": str(uuid4()),
                "entries": [{"path": "letter.txt", "kind": "file", "size": len(payload)}],
            }, content_type="application/json")
            self.assertEqual(plan.status_code, 201)
            url = f"/api/uploads/{plan.json()['uploads'][0]['id']}/"
            self.assertEqual(self.client.put(url, payload[:6], content_type="application/octet-stream").status_code, 400)
            self.assertEqual(self.client.get(f"/api/folders/{drafts}/").json()["items"], [])
            first = self.client.put(url, payload, content_type="application/octet-stream")
            self.assertEqual(first.status_code, 201)
            retry = self.client.put(url, payload, content_type="application/octet-stream")
            self.assertEqual(retry.json()["id"], first.json()["id"])
            self.assertEqual(len(self.client.get(f"/api/folders/{drafts}/").json()["items"]), 1)
            response = self.client.get(f"/items/{first.json()['id']}/download/")
            self.assertEqual(b"".join(response.streaming_content), payload)

    def test_direct_share_is_visible_without_its_private_parent(self):
        admin = Client()
        admin.post("/login/", {"username": "admin", "password": "demo-password"})
        private = next(item["id"] for item in admin.get("/api/folders/").json()["items"] if item["name"] == "Private")
        direct = admin.post("/api/folders/", {"parent": private, "name": "Client files"}, content_type="application/json").json()["id"]
        rules = f"/api/items/{direct}/permissions/"
        self.assertEqual(admin.post(rules, {"member": "reader", "access": "read"}, content_type="application/json").status_code, 200)

        self.client.post("/login/", {"username": "reader", "password": "demo-password"})
        self.assertContains(self.client.get("/?shared=1"), "Client files")
        self.assertNotContains(self.client.get(f"/?folder={direct}"), "Private")
        self.assertEqual(self.client.get(f"/api/folders/{private}/").status_code, 404)
        self.assertEqual(self.client.post(rules, {"member": "writer", "access": "read"}, content_type="application/json").status_code, 403)

        self.assertEqual(admin.post(rules, {"member": "reader", "access": "inherit"}, content_type="application/json").status_code, 200)
        self.assertEqual(self.client.get(f"/api/folders/{direct}/").status_code, 404)

    def test_move_changes_inherited_access_and_preserves_direct_share(self):
        admin = Client()
        admin.post("/login/", {"username": "admin", "password": "demo-password"})
        dirs = {item["name"]: item["id"] for item in admin.get("/api/folders/").json()["items"]}
        source = admin.post("/api/folders/", {"parent": dirs["Drafts"], "name": "Client work"}, content_type="application/json").json()["id"]
        shared = admin.post("/api/folders/", {"parent": source, "name": "Deliverables"}, content_type="application/json").json()["id"]
        for item, level in ((dirs["Signed"], "deny"), (shared, "read")):
            admin.post(f"/api/items/{item}/permissions/", {"member": "reader", "access": level}, content_type="application/json")
        writer = Client()
        writer.post("/login/", {"username": "writer", "password": "demo-password"})
        result = writer.post(f"/api/items/{source}/move/", {"folder": dirs["Signed"]}, content_type="application/json")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["id"], source)

        self.client.post("/login/", {"username": "reader", "password": "demo-password"})
        self.assertEqual(self.client.get(f"/api/folders/{source}/").status_code, 404)
        self.assertEqual(self.client.get(f"/api/folders/{shared}/").status_code, 200)
        self.assertNotContains(self.client.get(f"/?folder={shared}"), "Signed")

    def test_drag_move_controls_follow_item_and_folder_permissions(self):
        writer = get_user_model().objects.get(username="writer")
        drafts = Item.objects.get(name="Drafts")
        signed = Item.objects.get(name="Signed")
        target = Item.objects.create(parent=drafts, kind="folder", name="Target")
        restricted = Item.objects.create(parent=drafts, kind="folder", name="Read only")
        direct = Item.objects.create(parent=restricted, kind="folder", name="Direct write")
        Item.objects.create(parent=target, kind="folder", name="Child")
        AccessRule.objects.create(member=writer, item=restricted, access="read")
        AccessRule.objects.create(member=writer, item=direct, access="write")
        self.client.force_login(writer)

        response = self.client.get(f"/?folder={drafts.pk}")
        self.assertContains(response, f'data-move-item="{target.pk}"')
        self.assertContains(response, f'data-move-destination="{target.pk}"')
        self.assertContains(response, f'data-move-destination="{signed.pk}"')
        self.assertNotContains(response, f'data-move-item="{restricted.pk}"')
        self.assertNotContains(response, f'data-move-destination="{restricted.pk}"')
        self.assertNotContains(response, f'data-move-destination="{drafts.parent_id}"')
        self.assertNotContains(self.client.get(f"/?folder={restricted.pk}"), "data-move-item=")
        self.assertContains(self.client.get(f"/?folder={target.pk}"), f'data-move-destination="{drafts.pk}"')

        AccessRule.objects.filter(member=writer, item=signed).update(access="read")
        for item, destination in ((restricted, target), (direct, target), (target, signed)):
            with self.subTest(item=item.name, destination=destination.name):
                response = self.client.post(f"/api/items/{item.pk}/move/", {"folder": destination.pk},
                                            content_type="application/json")
                self.assertEqual(response.status_code, 403)

        self.client.force_login(get_user_model().objects.get(username="reader"))
        response = self.client.get(f"/?folder={drafts.pk}")
        self.assertNotContains(response, "data-move-item=")
        self.assertNotContains(response, "data-move-destination=")

    def test_writer_cannot_move_a_folder_inside_itself_or_a_nested_descendant(self):
        self.client.post("/login/", {"username": "writer", "password": "demo-password"})
        dirs = {item["name"]: item["id"] for item in self.client.get("/api/folders/").json()["items"]}
        source = dirs["Drafts"]
        for name in ("Nested", "Deeper"):
            result = self.client.post("/api/folders/", {"parent": source, "name": name},
                                      content_type="application/json")
            self.assertEqual(result.status_code, 201)
            source = result.json()["id"]
        endpoint = f"/api/items/{dirs['Drafts']}/move/"
        admin = Client()
        admin.post("/login/", {"username": "admin", "password": "demo-password"})
        for destination in (dirs["Drafts"], source):
            with self.subTest(destination=destination):
                response = admin.post(endpoint, {"folder": destination}, content_type="application/json")
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.get(f"/api/folders/{source}/").status_code, 200)

    def test_operator_can_audit_only_completed_moves(self):
        self.client.post("/login/", {"username": "writer", "password": "demo-password"})
        dirs = {item["name"]: item["id"] for item in self.client.get("/api/folders/").json()["items"]}
        created = self.client.post("/api/folders/", {"parent": dirs["Drafts"], "name": "Records"},
                                   content_type="application/json")
        item_id = created.json()["id"]
        endpoint = f"/api/items/{item_id}/move/"
        for data, status in (({"folder": dirs["Drafts"]}, 200), ({"folder": item_id}, 400),
                             ({"folder": dirs["Signed"], "choice": "skip"}, 200), ({"folder": dirs["Signed"]}, 200)):
            self.assertEqual(self.client.post(endpoint, data, content_type="application/json").status_code, status)

        output = StringIO()
        call_command("list_moves", stdout=output)
        [event] = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual((event["actor"], event["item_id"], event["source_id"], event["destination_id"]),
                         ("writer", item_id, dirs["Drafts"], dirs["Signed"]))
        self.assertIsNotNone(event["moved_at"])

    def test_folder_delete_requires_confirmation_and_write_on_its_contents(self):
        admin = Client()
        admin.post("/login/", {"username": "admin", "password": "demo-password"})
        drafts = next(item["id"] for item in admin.get("/api/folders/").json()["items"] if item["name"] == "Drafts")
        folder = admin.post("/api/folders/", {"parent": drafts, "name": "Records"}, content_type="application/json").json()["id"]
        child = admin.post("/api/folders/", {"parent": folder, "name": "Restricted"}, content_type="application/json").json()["id"]
        rule = f"/api/items/{child}/permissions/"
        admin.post(rule, {"member": "writer", "access": "deny"}, content_type="application/json")

        self.client.post("/login/", {"username": "writer", "password": "demo-password"})
        endpoint = f"/api/items/{folder}/delete/"
        self.assertEqual(self.client.post(endpoint, {}, content_type="application/json").status_code, 400)
        denied = self.client.post(endpoint, {"confirm": True}, content_type="application/json")
        self.assertEqual(denied.status_code, 403)
        self.assertNotIn("Restricted", denied.content.decode())
        self.assertEqual(admin.get(f"/api/folders/{child}/").status_code, 200)

        admin.post(rule, {"member": "writer", "access": "inherit"}, content_type="application/json")
        self.assertEqual(self.client.post(endpoint, {"confirm": True}, content_type="application/json").status_code, 200)
        self.assertEqual(admin.get(f"/api/folders/{child}/").status_code, 404)

    def test_offline_cleanup_keeps_current_and_historical_revisions(self):
        with tempfile.TemporaryDirectory() as directory, self.settings(DATA_ROOT=Path(directory)):
            self.client.post("/login/", {"username": "writer", "password": "demo-password"})
            drafts = next(item["id"] for item in self.client.get("/api/folders/").json()["items"] if item["name"] == "Drafts")
            plan = self.client.post("/api/uploads/", {
                "folder": drafts,
                "batch_key": str(uuid4()),
                "entries": [{"path": "draft.txt", "kind": "file", "size": 5}],
            }, content_type="application/json").json()
            item = self.client.put(f"/api/uploads/{plan['uploads'][0]['id']}/", b"draft", content_type="application/octet-stream").json()
            url = f"/items/{item['id']}/"
            self.assertEqual(self.client.post(url + "edit-text/", {"revision": item["revision"], "text": "final"}).status_code, 302)
            (Path(directory) / "blobs" / "orphan").write_bytes(b"orphan")

            output = StringIO()
            call_command("prune_storage", "--apply", stdout=output)
            self.assertIn("Removed 1 unreferenced file.", output.getvalue())
            response = self.client.get(url + "download/")
            self.assertEqual(b"".join(response.streaming_content), b"final")
            previous = self.client.get(f"{url}versions/{item['revision']}/download/")
            self.assertEqual(b"".join(previous.streaming_content), b"draft")

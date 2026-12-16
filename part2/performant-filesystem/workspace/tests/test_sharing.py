from io import BytesIO
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile

from django.core.management import call_command
from django.test import Client, TestCase

from workspace.models import Item


class SharingTestCase(TestCase):
    def setUp(self):
        super().setUp()
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.enterContext(self.settings(DATA_ROOT=Path(directory.name)))


class DownloadTests(SharingTestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)
        cls.root = Item.objects.get(parent__isnull=True)

    def make_file(self, name, size=1, parent=None):
        return Item.objects.create(
            parent=parent or self.root,
            kind="file",
            name=name,
            blob=uuid4().hex,
            revision=uuid4(),
            size=size,
            media_type="application/octet-stream",
        )

    def test_six_selected_files_use_zip(self):
        self.client.post("/login/", {"username": "admin", "password": "demo-password"})
        files = [self.make_file(f"page-{number}.txt") for number in range(6)]

        response = self.client.get("/api/downloads/plan/", {"id": [file.id for file in files]})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["kind"], "zip")

    def test_at_most_five_files_and_hundred_mebibytes_are_individual(self):
        self.client.post("/login/", {"username": "admin", "password": "demo-password"})
        files = [self.make_file(f"chunk-{number}.txt", 20 * 1024 * 1024) for number in range(5)]
        selection = {"id": [file.pk for file in files]}

        response = self.client.get("/api/downloads/plan/", selection)

        self.assertEqual(response.json()["kind"], "individual")
        self.assertEqual([file["id"] for file in response.json()["files"]], [str(file.pk) for file in files])

    def test_size_over_hundred_mebibytes_uses_zip_for_several_files(self):
        self.client.post("/login/", {"username": "admin", "password": "demo-password"})
        first = self.make_file("video.mp4", 100 * 1024 * 1024)
        second = self.make_file("notes.txt", 1)

        response = self.client.get("/api/downloads/plan/", {"id": [first.pk, second.pk]})

        self.assertEqual(response.json()["kind"], "zip")

    def test_zip_transfer_replans_if_its_output_kind_changed(self):
        self.client.post("/login/", {"username": "admin", "password": "demo-password"})
        file = self.make_file("large-doc.doc", 101 * 1024 * 1024)

        response = self.client.get("/api/downloads/zip/", {"id": [file.pk]})

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["kind"], "single")

    def test_folder_archive_preserves_paths_and_skips_duplicate_selection(self):
        self.client.post("/login/", {"username": "admin", "password": "demo-password"})
        folder = Item.objects.create(parent=self.root, kind="folder", name="Notes")
        nested = Item.objects.create(parent=folder, kind="folder", name="Nested")
        payload = b"Notes for Monday"
        planned = self.client.post("/api/uploads/", {
            "folder": str(nested.pk),
            "batch_key": str(uuid4()),
            "entries": [{"path": "notes.txt", "kind": "file", "size": len(payload)}],
        }, content_type="application/json")
        upload_id = planned.json()["uploads"][0]["id"]
        uploaded = self.client.put(
            f"/api/uploads/{upload_id}/", payload, content_type="application/octet-stream"
        )

        response = self.client.get(
            "/api/downloads/zip/", {"id": [folder.pk, uploaded.json()["id"]]}
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("Notes.zip", response.headers["Content-Disposition"])
        with ZipFile(BytesIO(b"".join(response.streaming_content))) as archive:
            self.assertEqual(archive.namelist(), ["Notes/Nested/notes.txt"])
            self.assertEqual(archive.read("Notes/Nested/notes.txt"), payload)


class GuestTests(SharingTestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", verbosity=0)
        cls.root = Item.objects.get(parent__isnull=True)

    def upload(self, folder, name, payload):
        planned = self.client.post("/api/uploads/", {
            "folder": str(folder.pk),
            "batch_key": str(uuid4()),
            "entries": [{"path": name, "kind": "file", "size": len(payload)}],
        }, content_type="application/json")
        self.assertEqual(planned.status_code, 201)
        upload_id = planned.json()["uploads"][0]["id"]
        uploaded = self.client.put(
            f"/api/uploads/{upload_id}/", payload, content_type="application/octet-stream"
        )
        self.assertEqual(uploaded.status_code, 201)
        return uploaded.json()["id"]

    def share(self, item_id):
        response = self.client.post(f"/sharing/{item_id}/", {"action": "create"})
        self.assertEqual(response.status_code, 200)
        page = response.content.decode()
        return (
            re.search(r"/g/[a-zA-Z0-9_-]{43}/", page)[0],
            re.search(r'name="link" value="([0-9a-f-]+)"', page)[1],
        )

    def test_guest_link_admin_page_preserves_origin_for_native_form_submissions(self):
        self.client.post("/login/", {"username": "admin", "password": "demo-password"})
        item = self.root.children.get(name="Drafts")

        page = self.client.get(f"/sharing/{item.pk}/")

        self.assertEqual(page.headers["Referrer-Policy"], "same-origin")
        self.assertIn("no-store", page.headers["Cache-Control"])

    def test_anonymous_file_link_hides_its_parent_and_revokes_downloads(self):
        self.client.post("/login/", {"username": "admin", "password": "demo-password"})
        folder = Item.objects.create(parent=self.root, kind="folder", name="Private client matter")
        item_id = self.upload(folder, "agreement.txt", b"Signed on Monday")
        url, link_id = self.share(item_id)
        guest = Client()

        page = guest.get(url)
        self.assertContains(page, "agreement.txt")
        self.assertNotContains(page, "Private client matter")
        self.assertEqual(guest.get(f"{url}items/{folder.pk}/").status_code, 404)
        download_url = f"{url}files/{item_id}/download/"
        download = guest.get(download_url)
        self.assertEqual(download.status_code, 200)
        self.assertEqual(b"".join(download.streaming_content), b"Signed on Monday")
        partial = guest.get(download_url, headers={"Range": "bytes=10-"})
        self.assertEqual(partial.status_code, 206)
        self.assertEqual(b"".join(partial.streaming_content), b"Monday")
        self.assertEqual(page.headers["Referrer-Policy"], "no-referrer")

        response = self.client.post(f"/sharing/{item_id}/", {"action": "revoke", "link": link_id})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(guest.get(download_url, headers={"Range": "bytes=0-1"}).status_code, 404)
        self.assertEqual(guest.get(url).status_code, 404)

    def test_folder_link_includes_new_files_but_prunes_excluded_subtrees(self):
        self.client.post("/login/", {"username": "admin", "password": "demo-password"})
        folder = Item.objects.create(parent=self.root, kind="folder", name="Client files")
        excluded = Item.objects.create(parent=folder, kind="folder", name="Internal notes")
        hidden_id = self.upload(excluded, "private.txt", b"Never share this")
        url, link_id = self.share(folder.pk)
        response = self.client.post(f"/sharing/{folder.pk}/", {
            "action": "exclude", "link": link_id, "exclusion": str(excluded.pk),
        })
        self.assertEqual(response.status_code, 302)
        public_id = self.upload(folder, "new-letter.txt", b"A new letter")

        guest = Client()
        page = guest.get(url)
        self.assertContains(page, "new-letter.txt")
        self.assertNotContains(page, "Internal notes")
        self.assertEqual(guest.get(f"{url}items/{excluded.pk}/").status_code, 404)
        self.assertEqual(guest.get(f"{url}files/{hidden_id}/download/").status_code, 404)
        self.assertEqual(guest.get(f"{url}files/{public_id}/preview/").status_code, 200)
        self.assertNotContains(guest.get(url, {"q": "private.txt"}), "Never share this")
        self.assertContains(guest.get(url, {"q": "private.txt"}), "No matching shared files or folders.")
        self.assertContains(guest.get(url, {"q": "new-letter"}), f"focus={public_id}#selected-file")
        preview = guest.get(f"{url}items/{public_id}/", {"embedded": "1"})
        self.assertContains(preview, "A new letter")
        self.assertEqual(preview.headers["X-Frame-Options"], "SAMEORIGIN")
        self.assertEqual(preview.headers["Referrer-Policy"], "no-referrer")
        archive = guest.get(f"{url}downloads/zip/", {"id": [folder.pk, hidden_id]})
        self.assertEqual(archive.status_code, 200)
        with ZipFile(BytesIO(b"".join(archive.streaming_content))) as contents:
            self.assertEqual(contents.namelist(), ["Client files/new-letter.txt"])

    def test_writer_confirms_move_into_guest_scope_and_direct_link_survives(self):
        self.client.post("/login/", {"username": "admin", "password": "demo-password"})
        drafts = self.root.children.get(name="Drafts")
        signed = self.root.children.get(name="Signed")
        item_id = self.upload(drafts, "approval.txt", b"Approval granted")
        direct, _ = self.share(item_id)
        shared, _ = self.share(signed.pk)
        writer = Client()
        writer.post("/login/", {"username": "writer", "password": "demo-password"})
        guest = Client()
        destination = {"folder": str(signed.pk)}
        move = f"/api/items/{item_id}/move/"

        warning = writer.post(move, destination, content_type="application/json")

        self.assertEqual(warning.status_code, 409)
        self.assertTrue(warning.json()["guest_exposure"])
        self.assertNotContains(guest.get(shared), "approval.txt")
        moved = writer.post(move, {
            **destination, "guest_exposure_accepted": True,
        }, content_type="application/json")
        self.assertEqual(moved.status_code, 200)
        self.assertContains(guest.get(shared), "approval.txt")
        self.assertContains(guest.get(direct), "Approval granted")

import json
import re
from base64 import b64decode
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import uuid4

from docx import Document
from django.core.management import call_command
from django.test import Client, SimpleTestCase, TestCase, override_settings
from pypdf import PdfWriter

from workspace import storage
from workspace.blob_cache import HotFileCache
from workspace.models import Item


class FileEditingTests(TestCase):
    def setUp(self):
        storage_root = self.enterContext(TemporaryDirectory())
        self.enterContext(override_settings(DATA_ROOT=Path(storage_root)))
        call_command("seed_demo", stdout=StringIO())
        self.login("writer")

    def login(self, name):
        response = self.client.post("/login/", {"username": name, "password": "demo-password"})
        self.assertEqual(response.status_code, 302)

    def change_access(self, item, member, level):
        admin = Client()
        admin.post("/login/", {"username": "admin", "password": "demo-password"})
        response = admin.post(
            f"/api/items/{item['id']}/permissions/",
            {"member": member, "access": level},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200, response.content)

    def upload(self, name, content):
        folders = self.client.get("/api/folders/").json()["items"]
        drafts = next(item for item in folders if item["name"] == "Drafts")
        plan = self.client.post(
            "/api/uploads/",
            data=json.dumps({
                "folder": drafts["id"],
                "batch_key": str(uuid4()),
                "entries": [{"path": name, "kind": "file", "size": len(content)}],
            }),
            content_type="application/json",
        )
        self.assertEqual(plan.status_code, 201, plan.content)
        upload_id = plan.json()["uploads"][0]["id"]
        result = self.client.put(f"/api/uploads/{upload_id}/", content, "application/octet-stream")
        self.assertEqual(result.status_code, 201, result.content)
        return result.json()

    def test_writer_can_preview_plain_text_without_interpreting_markup(self):
        item = self.upload("agreement.txt", b"<b>Charter agreement</b>\nFirst draft")

        response = self.client.get(f"/items/{item['id']}/preview/")

        self.assertContains(response, "&lt;b&gt;Charter agreement&lt;/b&gt;")
        self.assertContains(response, "First draft")
        self.assertNotContains(response, "<b>Charter agreement</b>")

    def test_readers_can_open_inline_image_and_pdf_previews(self):
        png = b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg=="
        )
        pdf = BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(100, 100)
        writer.write(pdf)
        for name, content, mime, element in [
            ("seal.png", png, "image/png", "<img"),
            ("charter.pdf", pdf.getvalue(), "application/pdf", "<iframe"),
        ]:
            with self.subTest(name=name):
                self.login("writer")
                item = self.upload(name, content)
                self.login("reader")
                page = self.client.get(f"/items/{item['id']}/preview/")
                self.assertContains(page, element)
                preview = self.client.get(f"/items/{item['id']}/preview/content/")
                self.assertEqual(preview["Content-Type"], mime)
                self.assertEqual(b"".join(preview.streaming_content), content)
                download = self.client.get(f"/items/{item['id']}/download/")
                self.assertTrue(download["Content-Disposition"].startswith("attachment"))
                self.assertEqual(b"".join(download.streaming_content), content)

    def test_preview_content_follows_revoked_read_access(self):
        item = self.upload("agreement.txt", b"Private draft")
        content = f"/items/{item['id']}/preview/content/"
        self.login("reader")
        before = self.client.get(content)
        self.assertEqual(b"".join(before.streaming_content), b"Private draft")

        self.change_access(item, "reader", "deny")

        self.assertEqual(self.client.get(content).status_code, 404)
        self.assertEqual(self.client.get(content, headers={"Range": "bytes=0-3"}).status_code, 404)
        self.assertEqual(self.client.get(f"/items/{item['id']}/preview/").status_code, 404)

    def test_pdf_preview_supports_open_and_closed_byte_ranges(self):
        content = b"%PDF-1.7\n" + bytes(range(256)) * 2048
        item = self.upload("charter.pdf", content)
        self.login("reader")
        url = f"/items/{item['id']}/preview/content/"
        for header, start, stop in [("bytes=4096-4111", 4096, 4112), ("bytes=524288-", 524288, len(content))]:
            with self.subTest(header=header):
                response = self.client.get(url, headers={"Range": header})
                self.assertEqual(response.status_code, 206)
                self.assertEqual(response["Content-Type"], "application/pdf")
                self.assertEqual(response["Accept-Ranges"], "bytes")
                self.assertEqual(response["Content-Range"], f"bytes {start}-{stop - 1}/{len(content)}")
                self.assertEqual(response["Content-Length"], str(stop - start))
                self.assertEqual(b"".join(response.streaming_content), content[start:stop])

    def test_download_range_uses_current_revision(self):
        item = self.upload("agreement.txt", b"Old file")
        url = f"/items/{item['id']}/download/"
        old = self.client.head(url, headers={"Range": "bytes=0-1"})
        self.assertEqual(old.status_code, 200)
        self.assertEqual(old["Content-Length"], "8")
        self.assertEqual(old["Accept-Ranges"], "bytes")
        saved = self.client.post(f"/items/{item['id']}/edit-text/", {
            "revision": item["revision"], "text": "New contents",
        })
        self.assertEqual(saved.status_code, 302)
        range_header = {"Range": "bytes=-4"}
        full = self.client.get(url, headers={**range_header, "If-Range": old["ETag"]})
        self.assertEqual(full.status_code, 200)
        self.assertEqual(b"".join(full.streaming_content), b"New contents")
        partial = self.client.get(url, headers={**range_header, "If-Range": full["ETag"]})
        self.assertEqual(partial.status_code, 206)
        self.assertEqual(b"".join(partial.streaming_content), b"ents")
        self.assertTrue(partial["Content-Disposition"].startswith("attachment"))
        self.assertEqual(self.client.get(url, headers={**range_header, "If-None-Match": full["ETag"]}).status_code, 304)

        unsatisfiable = self.client.get(url, headers={"Range": "bytes=20-"})
        self.assertEqual(unsatisfiable.status_code, 416)
        self.assertEqual(unsatisfiable["Content-Range"], "bytes */12")
        for header in ["bytes=0-1,4-5", "bytes=5-2", "items=0-1"]:
            with self.subTest(header=header):
                fallback = self.client.get(url, headers={"Range": header})
                self.assertEqual(fallback.status_code, 200)
                self.assertEqual(b"".join(fallback.streaming_content), b"New contents")

    def test_warm_file_reads_preserve_range_and_authorization(self):
        payload = b"Cached document"
        item = self.upload("agreement.txt", payload)
        self.login("reader")
        url = f"/items/{item['id']}/download/"
        with (
            patch("workspace.file_bytes.hot_files", HotFileCache(128, 64)),
            patch("workspace.blob_cache.open_blob", wraps=storage.open_blob) as backing,
        ):
            for _ in range(2):
                response = self.client.get(url)
                self.assertEqual(b"".join(response.streaming_content), payload)
            response = self.client.get(url, headers={"Range": "bytes=0-5"})
            self.assertEqual(response.status_code, 206)
            self.assertEqual(b"".join(response.streaming_content), b"Cached")
            self.assertEqual(backing.call_count, 2)
            self.change_access(item, "reader", "deny")
            self.assertEqual(self.client.get(url).status_code, 404)
            self.assertEqual(backing.call_count, 2)

    def test_file_version_restore_preserves_history_and_reindexes(self):
        original = self.upload("agreement.txt", b"Original willow")
        file_id = original["id"]
        base = f"/items/{file_id}/"
        history = base + "versions/"
        previous = f"{history}{original['revision']}/"
        self.assertContains(self.client.get(base + "preview/"), "Version history")
        edited = self.client.post(base + "edit-text/", {"revision": original["revision"], "text": "Revised spruce"})
        self.assertEqual(edited.status_code, 302)
        latest = Item.objects.get(pk=file_id)
        self.assertContains(self.client.get(history), "Restore")
        download = self.client.get(previous + "download/")
        self.assertEqual(b"".join(download.streaming_content), b"Original willow")

        self.login("reader")
        self.assertEqual(self.client.get(history).status_code, 403)
        self.assertEqual(self.client.get(previous + "download/").status_code, 403)
        self.assertEqual(self.client.post(previous + "restore/", {"current_revision": latest.revision}).status_code, 403)
        self.login("writer")

        restored = self.client.post(previous + "restore/", {"current_revision": latest.revision})
        self.assertRedirects(restored, history)
        item = Item.objects.get(pk=file_id)
        self.assertNotIn(str(item.revision), [original["revision"], str(latest.revision)])
        self.assertEqual(item.versions.count(), 3)
        self.assertEqual(item.versions.get(revision=item.revision).editor.username, "writer")
        self.assertEqual(item.blob, item.versions.get(revision=original["revision"]).blob)
        self.assertEqual(b"".join(self.client.get(base + "download/").streaming_content), b"Original willow")
        self.assertEqual(self.client.post(previous + "restore/", {"current_revision": latest.revision}).status_code, 409)
        self.assertEqual(item.versions.count(), 3)
        call_command("index_files", "--once", verbosity=0)
        self.assertEqual(self.client.get("/api/search/", {"q": "willow"}).json()["total"], 1)
        self.assertEqual(self.client.get("/api/search/", {"q": "spruce"}).json()["total"], 0)

    def test_directly_shared_preview_returns_to_shares_without_showing_the_private_parent(self):
        drafts = next(item for item in self.client.get("/api/folders/").json()["items"] if item["name"] == "Drafts")
        item = self.upload("agreement.txt", b"Just this file")
        self.change_access(drafts, "reader", "deny")
        self.change_access(item, "reader", "read")
        self.login("reader")

        response = self.client.get(f"/items/{item['id']}/preview/")

        self.assertContains(response, '<a href="/?shared=1">Back</a>', html=True)
        self.assertNotContains(response, drafts["id"])

    def test_writer_saves_text_in_place_under_the_same_file_name(self):
        item = self.upload("agreement.md", b"First draft")

        response = self.client.post(
            f"/items/{item['id']}/edit-text/",
            {"revision": item["revision"], "text": "Signed draft\n"},
        )

        self.assertRedirects(response, f"/items/{item['id']}/preview/")
        download = self.client.get(f"/items/{item['id']}/download/")
        self.assertEqual(download.status_code, 200)
        self.assertIn("agreement.md", download["Content-Disposition"])
        self.assertEqual(b"".join(download.streaming_content), b"Signed draft\n")

    def test_stale_text_save_retains_the_draft_without_replacing_current_text(self):
        item = self.upload("agreement.txt", b"First version")
        editor = f"/items/{item['id']}/edit-text/"
        saved = self.client.post(editor, {"revision": item["revision"], "text": "Current text"})
        self.assertEqual(saved.status_code, 302)

        stale = self.client.post(editor, {"revision": item["revision"], "text": "Unsaved draft"})

        self.assertContains(stale, "Unsaved draft", status_code=409)
        current = self.client.get(f"/items/{item['id']}/download/")
        self.assertEqual(b"".join(current.streaming_content), b"Current text")

    def test_collabora_replaces_word_bytes_and_rejects_a_stale_save(self):
        document = Document()
        document.add_heading("Stage one")
        first = BytesIO()
        document.save(first)
        document.add_paragraph("Stage two")
        second = BytesIO()
        document.save(second)
        document.add_paragraph("Stage three")
        third = BytesIO()
        document.save(third)
        legacy = (Path(__file__).parent / "fixtures" / "legacy.doc").read_bytes()
        legacy_second = legacy.replace(
            "before signing".encode("utf-16-le"), "after signing ".encode("utf-16-le"),
        )
        legacy_third = legacy_second.replace(
            "after signing ".encode("utf-16-le"), "use signatures".encode("utf-16-le"),
        )
        for name, original, edited, final in [
            ("agreement.docx", first.getvalue(), second.getvalue(), third.getvalue()),
            ("agreement.doc", legacy, legacy_second, legacy_third),
        ]:
            with self.subTest(name=name):
                item = self.upload(name, original)
                extension = name.rsplit(".", 1)[1]
                discovery = f"""<wopi-discovery><net-zone><app>
                    <action ext="{extension}" name="edit"
                            urlsrc="http://collabora:9980/browser/demo/cool.html?"/>
                    </app></net-zone></wopi-discovery>""".encode()
                with patch("urllib.request.urlopen", return_value=BytesIO(discovery)):
                    launch = self.client.get(f"/items/{item['id']}/edit-word/")
                self.assertContains(launch, "http://localhost:9980/browser/demo/cool.html")
                token = re.search(rb'name="access_token" value="([^"]+)"', launch.content).group(1).decode()
                query = urlencode({"access_token": token})
                source = f"/wopi/files/{item['id']}"
                callbacks = Client()
                details = callbacks.get(f"{source}?{query}")
                self.assertEqual(details.json()["BaseFileName"], name)
                self.assertEqual(details.json()["PostMessageOrigin"], "http://testserver")
                initial_timestamp = details.json()["LastModifiedTime"]
                self.assertRegex(initial_timestamp, r"\.\d{7}Z$")
                content = callbacks.get(f"{source}/contents?{query}")
                self.assertEqual(b"".join(content.streaming_content), original)
                timestamp = initial_timestamp
                for content in [edited, final]:
                    saved = callbacks.post(
                        f"{source}/contents?{query}",
                        content,
                        "application/octet-stream",
                        HTTP_X_WOPI_OVERRIDE="PUT",
                        HTTP_X_COOL_WOPI_TIMESTAMP=timestamp,
                    )
                    self.assertEqual(saved.status_code, 200, saved.content)
                    timestamp = saved.json()["LastModifiedTime"]
                    self.assertRegex(timestamp, r"\.\d{7}Z$")
                stale = callbacks.post(
                    f"{source}/contents?{query}",
                    original,
                    "application/octet-stream",
                    HTTP_X_WOPI_OVERRIDE="PUT",
                    HTTP_X_COOL_WOPI_TIMESTAMP=initial_timestamp,
                )
                self.assertEqual(stale.status_code, 409)
                self.change_access(item, "writer", "read")
                revoked = callbacks.post(
                    f"{source}/contents?{query}",
                    original,
                    "application/octet-stream",
                    HTTP_X_WOPI_OVERRIDE="PUT",
                    HTTP_X_COOL_WOPI_TIMESTAMP=timestamp,
                )
                self.assertEqual(revoked.status_code, 403)
                downloaded = self.client.get(f"/items/{item['id']}/download/")
                self.assertIn(name, downloaded["Content-Disposition"])
                self.assertEqual(b"".join(downloaded.streaming_content), final)


class PreviewAuthenticationTests(SimpleTestCase):
    def test_signed_out_viewer_is_redirected_before_opening_preview(self):
        preview_url = f"/items/{uuid4()}/preview/"

        response = self.client.get(preview_url)

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith("/login/?next="))

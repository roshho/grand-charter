from datetime import timedelta
from io import BytesIO, StringIO
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import Mock, call, patch
from uuid import uuid4

from docx import Document
from django.core.management import call_command
from django.db import OperationalError
from django.test import Client, SimpleTestCase, TestCase
from django.utils import timezone

from workspace.management.commands import index_files
from workspace.storage import open_blob


class IndexWorkerTests(SimpleTestCase):
    def test_worker_reuses_active_connection_and_recovers_from_disconnect(self):
        worker = Mock()
        worker.index_one.side_effect = [True, OperationalError("Test disconnect"), False]
        with (
            patch.object(index_files, "index_one", worker.index_one),
            patch.object(index_files, "connection", worker.connection),
            patch.object(index_files, "sleep", side_effect=[None, KeyboardInterrupt]),
            self.assertRaises(KeyboardInterrupt),
        ):
            call_command("index_files", stderr=StringIO())
        self.assertEqual(worker.mock_calls, [
            call.index_one(), call.index_one(), call.connection.close(), call.index_one(), call.connection.close(),
        ])


class SearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo")

    def test_search_requires_a_signed_in_member(self):
        self.assertRedirects(
            self.client.get("/api/search/"),
            "/login/?next=/api/search/",
            fetch_redirect_response=False,
        )

    def test_filename_search_combines_type_and_size_without_counting_private_files(self):
        with TemporaryDirectory() as directory, self.settings(DATA_ROOT=Path(directory)):
            admin = self.sign_in("admin")
            self.upload(admin, "Drafts", "Report.txt", b"four")
            self.upload(admin, "Drafts", "Report.md", b"four")
            self.upload(admin, "Drafts", "Report note.txt", b"longer")
            self.upload(admin, "Private", "Report private.txt", b"four")

            reader = self.sign_in("reader")
            response = reader.get("/api/search/", {"q": "REPORT", "type": ".txt", "min_size": 4, "max_size": 4})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["total"], 1)
            self.assertEqual([item["name"] for item in response.json()["results"]], ["Report.txt"])
            self.assertContains(reader.get("/search/", {"q": "report"}), "Report note.txt")
            self.assertNotContains(reader.get("/search/", {"q": "report"}), "Report private.txt")

    def test_uploaded_document_keywords_appear_after_the_worker_finishes(self):
        with TemporaryDirectory() as directory, self.settings(DATA_ROOT=Path(directory)):
            admin = self.sign_in("admin")
            self.upload(admin, "Drafts", "notes.md", b"The spruces need watering this week.")
            self.upload(admin, "Private", "secret.txt", b"The spruces copy is private.")
            reader = self.sign_in("reader")

            response = reader.get("/api/search/", {"q": "spruces"})
            self.assertEqual(response.json()["total"], 0)
            call_command("index_files", "--once", verbosity=0)
            call_command("index_files", "--once", verbosity=0)

            response = reader.get("/api/search/", {"q": "spruces"})
            self.assertEqual(response.json()["total"], 1)
            result = response.json()["results"][0]
            self.assertEqual(result["name"], "notes.md")
            self.assertIn("spruces", result["snippet"])
            self.assertNotContains(reader.get("/search/", {"q": "spruces"}), "The spruces copy is private.")

    def test_reader_search_paths_follow_each_share_and_hide_its_private_parent(self):
        with TemporaryDirectory() as directory, self.settings(DATA_ROOT=Path(directory)):
            admin = self.sign_in("admin")
            shared = self.upload(admin, "Private", "Shared archive.txt", b"first")
            self.upload(admin, "Private", "Hidden archive.txt", b"private")
            self.upload(admin, "Drafts", "Draft archive.txt", b"second")
            permissions = f"/api/items/{shared['id']}/permissions/"
            self.assertEqual(admin.post(permissions, {"member": "reader", "access": "read"},
                                        content_type="application/json").status_code, 200)

            reader = self.sign_in("reader")
            results = reader.get("/api/search/", {"q": "ARCHIVE"}).json()
            self.assertEqual(results["total"], 2)
            self.assertEqual({item["name"]: [parent["name"] for parent in item["path"]]
                              for item in results["results"]},
                             {"Draft archive.txt": ["Drafts"], "Shared archive.txt": []})

            self.assertEqual(admin.post(permissions, {"member": "reader", "access": "inherit"},
                                        content_type="application/json").status_code, 200)
            self.assertEqual(reader.get("/api/search/", {"q": "archive"}).json()["total"], 1)

    def test_worker_searches_word_tables_and_selectable_pdf_text(self):
        word = Document()
        word.add_table(rows=1, cols=1).cell(0, 0).text = "Ivory notebook"
        word_bytes = BytesIO()
        word.save(word_bytes)
        with TemporaryDirectory() as directory, self.settings(DATA_ROOT=Path(directory)):
            writer = self.sign_in("writer")
            self.upload(writer, "Drafts", "document.docx", word_bytes.getvalue())
            self.upload(writer, "Drafts", "report.pdf", sample_pdf(b"The ivory notebook"))
            self.upload(writer, "Drafts", "scan.pdf", sample_pdf())
            for _ in range(3):
                call_command("index_files", "--once", verbosity=0)

            results = writer.get("/api/search/", {"q": "ivory"}).json()["results"]
            self.assertEqual([(item["name"], "ivory" in item["snippet"].lower()) for item in results],
                             [("document.docx", True), ("report.pdf", True)])
            scan = writer.get("/api/search/", {"q": "scan.pdf"}).json()["results"]
            self.assertEqual([item["name"] for item in scan], ["scan.pdf"])

    @skipUnless(which("antiword") or which("catdoc"), "Binary DOC extraction is available in the Compose image.")
    def test_worker_indexes_the_text_of_a_legacy_word_file(self):
        fixture = (Path(__file__).parent / "fixtures" / "legacy.doc").read_bytes()
        with TemporaryDirectory() as directory, self.settings(DATA_ROOT=Path(directory)):
            writer = self.sign_in("writer")
            self.upload(writer, "Drafts", "document.doc", fixture)
            call_command("index_files", "--once", verbosity=0)
            results = writer.get("/api/search/", {"q": "agreement"}).json()["results"]
            self.assertEqual([item["name"] for item in results], ["document.doc"])

    @skipUnless(which("antiword") or which("catdoc"), "Binary DOC extraction is available in the Compose image.")
    def test_worker_indexes_words_added_by_a_collabora_doc_edit(self):
        fixture = (Path(__file__).parent / "fixtures" / "roundtrip.doc").read_bytes()
        with TemporaryDirectory() as directory, self.settings(DATA_ROOT=Path(directory)):
            writer = self.sign_in("writer")
            self.upload(writer, "Drafts", "agreement.doc", fixture)
            call_command("index_files", "--once", verbosity=0)
            results = writer.get("/api/search/", {"q": "second browser save"}).json()["results"]
            self.assertEqual([item["name"] for item in results], ["agreement.doc"])
            self.assertIn("Second browser save", results[0]["snippet"])

    def test_a_new_worker_finishes_an_expired_claim(self):
        with TemporaryDirectory() as directory, self.settings(DATA_ROOT=Path(directory)):
            writer = self.sign_in("writer")
            self.upload(writer, "Drafts", "recovery.txt", b"Content awaiting the larch inventory.")
            with patch("workspace.search.storage.open_blob", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    call_command("index_files", "--once", verbosity=0)

            self.assertEqual(writer.get("/api/search/", {"q": "larch"}).json()["total"], 0)
            after_expiry = timezone.now() + timedelta(minutes=1)
            with patch("workspace.search.timezone.now", return_value=after_expiry):
                call_command("index_files", "--once", verbosity=0)
            self.assertEqual(writer.get("/api/search/", {"q": "larch"}).json()["total"], 1)

    def test_a_successful_edit_immediately_replaces_searchable_content(self):
        with TemporaryDirectory() as directory, self.settings(DATA_ROOT=Path(directory)):
            writer = self.sign_in("writer")
            item = self.upload(writer, "Drafts", "tree.txt", b"Monarch grove")
            call_command("index_files", "--once", verbosity=0)
            self.assertEqual(writer.get("/api/search/", {"q": "Monarch"}).json()["total"], 1)

            response = writer.post(f"/items/{item['id']}/edit-text/", {
                "revision": item["revision"], "text": "Blackthorn grove",
            })
            self.assertEqual(response.status_code, 302)
            self.assertEqual(writer.get("/api/search/", {"q": "Monarch"}).json()["total"], 0)
            self.assertEqual(writer.get("/api/search/", {"q": "Blackthorn"}).json()["total"], 0)
            call_command("index_files", "--once", verbosity=0)
            self.assertEqual(writer.get("/api/search/", {"q": "Blackthorn"}).json()["total"], 1)

    def test_an_in_flight_extraction_cannot_publish_an_obsolete_revision(self):
        with TemporaryDirectory() as directory, self.settings(DATA_ROOT=Path(directory)):
            writer = self.sign_in("writer")
            item = self.upload(writer, "Drafts", "landscape.txt", b"Juniper grove")

            def edit_during_extraction(key):
                response = writer.post(f"/items/{item['id']}/edit-text/", {
                    "revision": item["revision"], "text": "Hawthorn grove",
                })
                self.assertEqual(response.status_code, 302)
                return open_blob(key)

            with patch("workspace.search.storage.open_blob", side_effect=edit_during_extraction):
                call_command("index_files", "--once", verbosity=0)
            self.assertEqual(writer.get("/api/search/", {"q": "Juniper"}).json()["total"], 0)
            call_command("index_files", "--once", verbosity=0)
            self.assertEqual(writer.get("/api/search/", {"q": "Hawthorn"}).json()["total"], 1)

    def test_failed_extraction_keeps_a_file_available_by_name(self):
        with TemporaryDirectory() as directory, self.settings(DATA_ROOT=Path(directory)):
            writer = self.sign_in("writer")
            for name in ("damaged.pdf", "damaged.doc"):
                with self.subTest(name=name):
                    item = self.upload(writer, "Drafts", name, b"invalid document")
                    call_command("index_files", "--once", verbosity=0)
                    result = writer.get("/api/search/", {"q": name}).json()["results"][0]
                    self.assertEqual(result["index_status"], "failed")
                    download = writer.get(f"/items/{item['id']}/download/")
                    self.assertEqual(b"".join(download.streaming_content), b"invalid document")

    def sign_in(self, username):
        client = Client()
        self.assertEqual(client.post("/login/", {"username": username, "password": "demo-password"}).status_code, 302)
        return client

    def upload(self, client, folder, name, data):
        folders = client.get("/api/folders/").json()["items"]
        destination = next(item["id"] for item in folders if item["name"] == folder)
        plan = client.post("/api/uploads/", {
            "folder": destination,
            "batch_key": str(uuid4()),
            "entries": [{"kind": "file", "path": name, "size": len(data)}],
        }, content_type="application/json")
        self.assertEqual(plan.status_code, 201)
        upload_id = plan.json()["uploads"][0]["id"]
        response = client.put(f"/api/uploads/{upload_id}/", data, content_type="application/octet-stream")
        self.assertEqual(response.status_code, 201)
        return response.json()


def sample_pdf(text=None):
    def stream(body, attributes=b""):
        return b"<< " + attributes + b" /Length " + str(len(body)).encode() + b" >>\nstream\n" + body + b"\nendstream"

    displayed = b"BT /F1 12 Tf 10 30 Td (" + text + b") Tj ET" if text else b"q 10 0 0 10 0 0 cm /Im0 Do Q"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 100] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> /XObject << /Im0 6 0 R >> >> >>",
        stream(displayed),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        stream(b"\x00", b"/Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray /BitsPerComponent 8"),
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{number} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())
    pdf.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(pdf)

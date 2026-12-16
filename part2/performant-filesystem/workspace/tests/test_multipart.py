import json
from base64 import b64encode
from hashlib import sha256
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from workspace import object_storage
from workspace.models import AccessRule, Item, Upload


@override_settings(S3_BUCKET="private-fixture", S3_MULTIPART_MIN_BYTES=1, STAGING_BUDGET_BYTES=1)
class MultipartUploadTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.member = get_user_model().objects.create(username="writer")
        cls.outsider = get_user_model().objects.create(username="other")
        root = Item.objects.create(name="Workspace", kind="folder")
        cls.folder = Item.objects.create(name="Intake", kind="folder", parent=root)
        cls.rule = AccessRule.objects.create(member=cls.member, item=cls.folder, access="write")
        AccessRule.objects.create(member=cls.outsider, item=cls.folder, access="write")

    def setUp(self):
        self.client.force_login(self.member)
        self.payload = b"Multipart upload fixture"
        self.checksum = b64encode(sha256(self.payload).digest()).decode()
        response = self.client.post("/api/uploads/", {
            "folder": str(self.folder.pk), "batch_key": str(uuid4()),
            "entries": [{"kind": "file", "path": "fixture.txt", "size": len(self.payload)}],
        }, content_type="application/json")
        self.assertEqual(response.status_code, 201, response.content)
        entry, = response.json()["uploads"]
        self.assertTrue(entry["multipart"])
        self.entry_id = entry["id"]
        self.endpoint = f"/api/uploads/{self.entry_id}/multipart/"

    def command(self, action, **fields):
        return self.client.post(self.endpoint, json.dumps({"action": action, **fields}),
                                content_type="application/json")

    def test_resumes_from_provider_parts_and_only_signs_the_planned_length(self):
        with patch.object(object_storage, "begin_multipart", return_value="multipart-fixture") as start:
            self.assertEqual(self.command("begin").status_code, 200)
            start.assert_called_once()
        parts = [{"PartNumber": 1, "Size": len(self.payload), "ETag": '"object-etag"',
                  "ChecksumSHA256": self.checksum}]
        with patch.object(object_storage, "parts_for", return_value=parts):
            self.assertEqual(self.command("begin").json()["completed"],
                             {"1": {"etag": '"object-etag"', "checksum": self.checksum}})
        with patch.object(object_storage, "presign", return_value="https://storage.invalid/part") as sign:
            self.assertEqual(self.command("part", number=2, checksum=self.checksum).status_code, 400)
            self.assertEqual(self.command("part", number=1, checksum="invalid").status_code, 400)
            self.assertEqual(self.command("part", number=1, checksum=self.checksum).status_code, 200)
            self.assertEqual(sign.call_args.kwargs["ContentLength"], len(self.payload))
            self.assertEqual(sign.call_args.kwargs["ChecksumSHA256"], self.checksum)
            self.client.force_login(self.outsider)
            self.assertEqual(self.command("part", number=1, checksum=self.checksum).status_code, 404)
            self.assertEqual(sign.call_count, 1)

    def test_rechecks_permissions_before_publication_and_recovers_completed_objects(self):
        with patch.object(object_storage, "begin_multipart", return_value="multipart-fixture"):
            self.assertEqual(self.command("begin").status_code, 200)
        entry = Upload.objects.get(pk=self.entry_id)
        # The provider committed the object, but the previous attempt lost its completion response.
        with (
            patch.object(object_storage, "parts_for", side_effect=object_storage.MultipartExpired),
            patch.object(object_storage, "size_if_present", return_value=len(self.payload)),
        ):
            AccessRule.objects.filter(pk=self.rule.id).update(access="deny")
            self.assertEqual(self.command("finish").status_code, 403)
            self.assertFalse(self.folder.children.exists())
            AccessRule.objects.filter(pk=self.rule.id).update(access="write")
            first = self.command("finish")
            self.assertEqual(first.status_code, 201, first.content)
            repeated = self.command("finish")
            self.assertEqual(repeated.json(), first.json())
            item = self.folder.children.get()
            self.assertEqual(item.blob, entry.object_blob)
            self.assertEqual(item.versions.count(), 1)
            self.assertEqual(item.index_jobs.count(), 1)

    def test_missing_part_never_publishes_a_file(self):
        with patch.object(object_storage, "begin_multipart", return_value="multipart-fixture"):
            self.command("begin")
        with patch.object(object_storage, "parts_for", return_value=[]):
            self.assertEqual(self.command("finish").status_code, 400)
        self.assertFalse(self.folder.children.exists())

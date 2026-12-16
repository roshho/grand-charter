import io
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch
from urllib.error import HTTPError

from backend.catalog.cache import CatalogCache
from backend.catalog.review import review_schema
from backend.catalog.shapes import infer_shape
from backend.common import CapacityError, InputError, json_bytes
from backend.gateway import GATEWAY, explain_schema, generate_sql, propose_table_cleanup
from backend.query.execute import RESULT_BYTES, query_preview
from backend.read_limit import ReadLimit


class CatalogTests(unittest.TestCase):
    def test_pending_reads_coalesce_then_expire_by_credentials(self):
        calls, clock = 0, 0
        gate, started = Event(), Event()
        fail = False

        def load(_connection):
            nonlocal calls
            calls += 1
            started.set()
            if not gate.wait(2):
                raise RuntimeError("test did not release load")
            if fail:
                raise RuntimeError("unavailable")
            return {"capture": calls}

        cache = CatalogCache(load, ttl=10, max_entries=2, clock=lambda: clock)
        with ThreadPoolExecutor(max_workers=20) as pool:
            initial = pool.submit(cache.capture, "user:old-password")
            self.assertTrue(started.wait(2))
            pending = [pool.submit(cache.capture, "user:old-password") for _ in range(19)]
            gate.set()
            self.assertEqual([job.result() for job in [initial, *pending]], [{"capture": 1}] * 20)
        self.assertEqual(cache.capture("user:new-password"), {"capture": 2})
        clock = 10
        self.assertEqual(cache.capture("user:old-password"), {"capture": 3})
        self.assertEqual(cache.capture("user:old-password", refresh=True), {"capture": 4})
        cache.capture("other-user")
        self.assertEqual(cache.capture("user:new-password"), {"capture": 6})
        fail = True
        with self.assertRaisesRegex(RuntimeError, "unavailable"):
            cache.capture("user:new-password", refresh=True)
        fail = False
        self.assertEqual(cache.capture("user:new-password"), {"capture": 8})

    def test_cache_evicts_by_bytes_and_skips_oversized_captures(self):
        calls = 0

        def load(key):
            nonlocal calls
            calls += 1
            return dict(key=key, call=calls)

        cache = CatalogCache(load, max_bytes=30)
        cache.capture("first")
        cache.capture("second")
        self.assertEqual(cache.capture("first")["call"], 3)
        large = "😀" * 25
        self.assertEqual(cache.capture(large)["call"], 4)
        self.assertEqual(cache.capture(large)["call"], 5)

    def test_schema_review_skips_extension_enum_and_flags_invalid_index(self):
        snapshot = {
            "types": [dict(schema="public", name="extension_enum", kind="enum", labels=["a"],
                           enumDependents=0, extension="test_extension")],
            "relations": [dict(schema="public", name="projects", indexes=[
                dict(name="incomplete_index", definition="CREATE INDEX incomplete_index ON public.projects (id)", valid=False),
                dict(name="valid_index", valid=True),
            ])],
        }
        findings = review_schema(snapshot, [])
        self.assertEqual([(item["code"], item["objects"][0]["name"]) for item in findings],
                         [("invalid-index", "incomplete_index")])

    def test_inference_uses_types_and_optionality_without_values(self):
        values = [
            {"__proto__": True, "status": "private value", "flags": [1, None]},
            {"status": 2, "flags": ["hidden value"]},
        ]
        actual = infer_shape(values)
        self.assertEqual(actual, [dict(type="object", properties=[
            dict(name="__proto__", optional=True, variants=[dict(type="boolean")]),
            dict(name="flags", optional=False, variants=[dict(
                type="array", items=[dict(type="null"), dict(type="number"), dict(type="string")])]),
            dict(name="status", optional=False, variants=[dict(type="number"), dict(type="string")]),
        ])])
        self.assertNotIn(b"private value", json_bytes(actual))


class ReadTests(unittest.TestCase):
    def test_read_queue_has_limits_and_allows_an_available_server(self):
        limit = ReadLimit(total=2, per_server=1, max_waiting=0)
        with limit.acquire("a"):
            with self.assertRaises(CapacityError), limit.acquire("a"):
                pass
            with limit.acquire("b"):
                with self.assertRaises(CapacityError), limit.acquire("c"):
                    pass
        with limit.acquire("c"):
            pass

    def test_query_preview_caps_utf8_size_at_complete_rows(self):
        result = query_preview(["name", "value"], [[str(i), "😀" * 5000] for i in range(100)])
        self.assertEqual(result["limitReason"], "bytes")
        self.assertTrue(result["limited"])
        self.assertTrue(0 < len(result["rows"]) < 100)
        self.assertTrue(all(name == str(i) and value.endswith("…")
                            for i, (name, value) in enumerate(result["rows"])))
        self.assertLessEqual(len(json_bytes(result)), RESULT_BYTES)
        self.assertGreater(len(json_bytes(result)), RESULT_BYTES - 17_000)


class GatewayTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"AI_GATEWAY_API_KEY": "test-key", "AI_GATEWAY_MODEL": "openai/gpt-4.1-mini"})
        env.start()
        self.addCleanup(env.stop)
        fetch = patch("backend.gateway.urlopen")
        self.fetch = fetch.start()
        self.addCleanup(fetch.stop)

    def response(self, value):
        self.fetch.return_value = io.BytesIO(json_bytes(dict(choices=[
            dict(finish_reason="stop", message=dict(content=json.dumps(value)))
        ])))

    def request(self, expected):
        request = self.fetch.call_args.args[0]
        self.assertEqual(request.full_url, GATEWAY)
        self.assertEqual(request.get_header("Authorization"), "Bearer test-key")
        body = json.loads(request.data)
        self.assertEqual(body["model"], os.environ["AI_GATEWAY_MODEL"])
        self.assertFalse(body["store"])
        self.assertEqual(json.loads(body["messages"][1]["content"]), expected)
        return body["response_format"]["json_schema"]["schema"]

    def test_sql_drafts_validate_schema_citations_and_errors(self):
        metadata = {"relations": ["public.accounts (id integer)"]}
        question = "Count accounts."
        draft = dict(sql="SELECT count(*) FROM public.accounts", note="Counts accounts.")
        self.response(draft)
        self.assertEqual(generate_sql(question, metadata), draft)
        self.assertEqual(self.request(dict(question=question, schema=metadata))["required"], ["sql", "note"])
        metadata["approvedJoins"] = [dict(id="join-1", equality="public.notes.account_id = public.accounts.id")]
        cited = dict(draft, approvedJoinIds=["join-1"])
        self.response(cited)
        self.assertEqual(generate_sql(question, metadata), cited)
        schema = self.request(dict(question=question, schema=metadata))
        self.assertEqual(schema["properties"]["approvedJoinIds"]["items"]["enum"], ["join-1"])
        self.response(dict(draft, approvedJoinIds=["join-9"]))
        with self.assertRaisesRegex(InputError, "valid SQL draft"):
            generate_sql(question, metadata)

        for code, message in [(401, "rejected authentication"), (429, "returned HTTP 429")]:
            self.fetch.side_effect = HTTPError(GATEWAY, code, "", {}, None)
            with self.assertRaisesRegex(InputError, message):
                generate_sql(question, metadata)

    def test_explanations_keep_only_known_relation_ids(self):
        metadata = dict(scope="public.accounts", relations=[dict(id=0, schema="public", name="accounts")])
        expected = dict(overview="Account records", relations=[dict(id=0, purpose="Stores accounts.")],
                        relationships=[], questions=["What defines an active account?"])
        self.response(dict(expected, relations=[*expected["relations"], dict(id=1, purpose="Unknown table.")]))
        self.assertEqual(explain_schema(metadata), expected)
        self.assertEqual(self.request(metadata)["required"], ["overview", "relations", "relationships", "questions"])

    def test_cleanup_proposal_sends_only_candidate_metadata(self):
        objects = [dict(schema="public", name=name) for name in ("notes", "old_notes")]
        columns = [dict(name="id", type="integer", nullable=False), dict(name="note", type="text", nullable=True)]
        metadata = dict(objects=objects, columns=columns, columnCount=2, tableCount=2)
        expected = dict(summary="Consider consolidating the tables if they serve the same purpose.",
                        checks=["Check application queries.", "Compare primary keys and overlapping rows."])
        self.response(expected)
        candidate = dict(metadata, rows=["unused data"])
        self.assertEqual(propose_table_cleanup("merge", candidate), expected)
        self.assertEqual(self.request(dict(kind="merge", candidate=metadata))["required"], ["summary", "checks"])
        self.response(dict(expected, checks=[{}]))
        with self.assertRaisesRegex(InputError, "valid cleanup proposal"):
            propose_table_cleanup("merge", candidate)

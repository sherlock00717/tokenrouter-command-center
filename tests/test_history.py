"""History querying, facets, exports, and proof that prompts are never stored."""
from __future__ import annotations

import csv
import io
import json
import logging
import time
from datetime import datetime, timezone

import pytest

from conftest import (
    GATEWAY_MODEL,
    SECOND_UPSTREAM_BASE,
    SECOND_UPSTREAM_KEY,
    UPSTREAM_KEY,
    UPSTREAM_MODEL,
    insert_request,
    ok_chat_response,
)

HISTORY_ITEM_KEYS = {
    "id",
    "timestamp",
    "timestamp_iso",
    "kind",
    "model",
    "upstream_model",
    "provider",
    "account_id",
    "account_identifier",
    "account_name",
    "duration_ms",
    "status",
    "success",
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "attempts",
    "error",
    "error_code",
    "client_disconnected",
}

CSV_COLUMNS = [
    "timestamp",
    "timestamp_iso",
    "kind",
    "model",
    "upstream_model",
    "provider",
    "account_id",
    "account_name",
    "duration_ms",
    "status",
    "success",
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "attempts",
    "error",
    "error_code",
]


def _get_history(env, **params):
    resp = env.client.get(
        "/api/history", params=params, headers=env.gateway_headers
    )
    assert resp.status_code == 200, f"{params}: {resp.text}"
    return resp.json()


def _seed_history(env):
    """Seed 7 completed requests (plus one pending) and return ids/times."""
    a = env.add_active_account(
        "Alpha", provider="TokenRouter", api_key=UPSTREAM_KEY
    )
    b = env.add_account(
        "Beta",
        provider="OtherProvider",
        base_url=SECOND_UPSTREAM_BASE,
        model="vendor/beta-model",
        api_key=SECOND_UPSTREAM_KEY,
    )
    base = time.time()
    ids = {}
    ids["old"] = insert_request(
        env.db,
        ts=base - 3600,
        duration_ms=70.0,
        status=200,
        input_tokens=1,
        output_tokens=1,
        kind="gateway",
        model=GATEWAY_MODEL,
        upstream_model=UPSTREAM_MODEL,
        provider="TokenRouter",
        account_id=None,
        account_name="Deleted Old",
    )
    ids["r1"] = insert_request(
        env.db,
        ts=base - 100,
        duration_ms=120.0,
        status=200,
        input_tokens=10,
        output_tokens=5,
        provider="TokenRouter",
        account_id=a["id"],
        account_name="Alpha",
    )
    ids["r2"] = insert_request(
        env.db,
        ts=base - 80,
        duration_ms=300.0,
        status=429,
        ok=0,
        input_tokens=0,
        output_tokens=0,
        attempts=3,
        error="rate limited after 3 attempts",
        error_code="rate_limit_after_retries",
        provider="TokenRouter",
        account_id=a["id"],
        account_name="Alpha",
    )
    ids["r3"] = insert_request(
        env.db,
        ts=base - 60,
        duration_ms=250.0,
        status=502,
        ok=0,
        input_tokens=0,
        output_tokens=0,
        error="upstream exploded",
        error_code="upstream_error",
        provider="OtherProvider",
        account_id=b["id"],
        account_name="Beta",
        upstream_model="vendor/beta-model",
    )
    ids["r4"] = insert_request(
        env.db,
        ts=base - 40,
        duration_ms=90.0,
        status=200,
        input_tokens=6,
        output_tokens=3,
        kind="hermes_test",
        provider="TokenRouter",
        account_id=a["id"],
        account_name="Alpha",
    )
    ids["r5"] = insert_request(
        env.db,
        ts=base - 20,
        duration_ms=80.0,
        status=200,
        input_tokens=4,
        output_tokens=2,
        kind="test",
        model="custom-model",
        upstream_model="vendor/beta-model",
        provider="OtherProvider",
        account_id=b["id"],
        account_name="Beta",
    )
    ids["r6"] = insert_request(
        env.db,
        ts=base - 2,
        duration_ms=50.0,
        status=200,
        input_tokens=1,
        output_tokens=1,
        kind="health",
        provider="TokenRouter",
        account_id=a["id"],
        account_name="Alpha",
    )
    insert_request(
        env.db,
        ts=base - 1,
        duration_ms=0.0,
        status=0,
        ok=0,
        input_tokens=0,
        output_tokens=0,
        kind="gateway",
        model="pending-model",
        finished_at=None,
        attempts=0,
        provider="TokenRouter",
        account_id=a["id"],
        account_name="Alpha",
    )
    return a, b, base, ids


def test_history_filters_pagination_order_and_shape(env):
    a, b, base, ids = _seed_history(env)

    data = _get_history(env)
    assert set(data.keys()) >= {"items", "total", "limit", "offset", "filters"}
    assert data["total"] == 7, "pending (status=0) rows must be excluded"
    assert data["limit"] == 50
    assert data["offset"] == 0
    assert len(data["items"]) == 7
    assert "pending-model" not in json.dumps(data)

    ordered_ids = [item["id"] for item in data["items"]]
    assert ordered_ids == [
        ids["r6"],
        ids["r5"],
        ids["r4"],
        ids["r3"],
        ids["r2"],
        ids["r1"],
        ids["old"],
    ], "items must be ordered ts DESC, id DESC"

    for item in data["items"]:
        assert HISTORY_ITEM_KEYS <= set(item.keys()), HISTORY_ITEM_KEYS - set(item.keys())
        assert isinstance(item["success"], bool)
        assert item["total_tokens"] == item["input_tokens"] + item["output_tokens"]
        assert item["timestamp_iso"]
        dt = datetime.fromisoformat(item["timestamp_iso"].replace("Z", "+00:00"))
        assert abs(dt.timestamp() - item["timestamp"]) < 1.5
        assert item["account_identifier"] in {"deleted", f"acct-{a['id']}", f"acct-{b['id']}"}

    newest = data["items"][0]
    assert newest["id"] == ids["r6"]
    assert newest["kind"] == "health"
    assert newest["model"] == GATEWAY_MODEL
    assert newest["upstream_model"] == UPSTREAM_MODEL
    assert newest["provider"] == "TokenRouter"
    assert newest["account_id"] == a["id"]
    assert newest["account_identifier"] == f"acct-{a['id']}"
    assert newest["account_name"] == "Alpha"
    assert newest["duration_ms"] == pytest.approx(50.0)
    assert newest["status"] == 200
    assert newest["success"] is True
    assert newest["input_tokens"] == 1 and newest["output_tokens"] == 1
    assert newest["total_tokens"] == 2
    assert newest["attempts"] == 1
    assert newest["error"] is None and newest["error_code"] is None
    assert not newest["client_disconnected"]

    old = data["items"][-1]
    assert old["id"] == ids["old"]
    assert old["account_id"] is None
    assert old["account_identifier"] == "deleted"
    assert old["account_name"] == "Deleted Old"

    failed_item = next(i for i in data["items"] if i["id"] == ids["r2"])
    assert failed_item["status"] == 429
    assert failed_item["success"] is False
    assert failed_item["attempts"] == 3
    assert failed_item["error_code"] == "rate_limit_after_retries"
    assert failed_item["error"]

    # --- Filters ---------------------------------------------------------
    by_provider = _get_history(env, provider="OtherProvider")
    assert by_provider["total"] == 2
    assert {i["id"] for i in by_provider["items"]} == {ids["r3"], ids["r5"]}
    assert all(i["provider"] == "OtherProvider" for i in by_provider["items"])

    by_model = _get_history(env, model="custom-model")
    assert by_model["total"] == 1
    assert by_model["items"][0]["id"] == ids["r5"]

    by_alias = _get_history(env, model=GATEWAY_MODEL)
    assert by_alias["total"] == 6
    assert all(i["model"] == GATEWAY_MODEL for i in by_alias["items"])

    by_status = _get_history(env, status=429)
    assert by_status["total"] == 1
    assert by_status["items"][0]["id"] == ids["r2"]

    failed_true = _get_history(env, failed="true")
    assert failed_true["total"] == 2
    assert {i["id"] for i in failed_true["items"]} == {ids["r2"], ids["r3"]}
    assert all(i["success"] is False for i in failed_true["items"])

    # `failed=false` is the default: it means "do not apply the failed-only
    # filter", not "successes only". Failed-only is requested via failed=true.
    failed_false = _get_history(env, failed="false")
    assert failed_false["total"] == 7
    assert {i["id"] for i in failed_false["items"]} == set(ids.values())

    for kind, expected_ids in [
        ("gateway", {ids["old"], ids["r1"], ids["r2"], ids["r3"]}),
        ("hermes_test", {ids["r4"]}),
        ("test", {ids["r5"]}),
        ("health", {ids["r6"]}),
    ]:
        res = _get_history(env, kind=kind)
        assert {i["id"] for i in res["items"]} == expected_ids, kind
        assert res["total"] == len(expected_ids)

    # Combined filters.
    combo = _get_history(env, provider="TokenRouter", kind="gateway")
    assert {i["id"] for i in combo["items"]} == {ids["old"], ids["r1"], ids["r2"]}
    combo_ok = _get_history(env, provider="OtherProvider", kind="gateway")
    assert {i["id"] for i in combo_ok["items"]} == {ids["r3"]}
    combo2 = _get_history(env, provider="TokenRouter", failed="true")
    assert {i["id"] for i in combo2["items"]} == {ids["r2"]}
    combo3 = _get_history(env, kind="gateway", status=200, model=GATEWAY_MODEL)
    assert {i["id"] for i in combo3["items"]} == {ids["old"], ids["r1"]}

    # Epoch time filters.
    epoch_range = _get_history(env, start=str(base - 70), end=str(base - 10))
    assert {i["id"] for i in epoch_range["items"]} == {ids["r3"], ids["r4"], ids["r5"]}
    assert epoch_range["total"] == 3
    start_only = _get_history(env, start=str(base - 70))
    assert {i["id"] for i in start_only["items"]} == {ids["r3"], ids["r4"], ids["r5"], ids["r6"]}
    end_only = _get_history(env, end=str(base - 70))
    assert {i["id"] for i in end_only["items"]} == {ids["old"], ids["r1"], ids["r2"]}

    # ISO-8601 (Z) time filters.
    start_iso = datetime.fromtimestamp(base - 70, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    end_iso = datetime.fromtimestamp(base - 10, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    iso_range = _get_history(env, start=start_iso, end=end_iso)
    assert {i["id"] for i in iso_range["items"]} == {ids["r3"], ids["r4"], ids["r5"]}
    combined_time = _get_history(
        env,
        provider="TokenRouter",
        start=str(base - 70),
        end=str(base - 10),
        kind="hermes_test",
    )
    assert {i["id"] for i in combined_time["items"]} == {ids["r4"]}
    combined_time2 = _get_history(
        env, start=str(base - 70), end=str(base - 10), kind="gateway"
    )
    assert {i["id"] for i in combined_time2["items"]} == {ids["r3"]}

    # Invalid query parameters are client errors, not 500s.
    bad_time = env.client.get(
        "/api/history", params={"start": "not-a-time"}, headers=env.gateway_headers
    )
    assert bad_time.status_code == 400, bad_time.text
    bad_end = env.client.get(
        "/api/history", params={"end": "13-99-2026"}, headers=env.gateway_headers
    )
    assert bad_end.status_code == 400, bad_end.text
    for params in (
        {"status": "abc"},
        {"failed": "maybe"},
        {"limit": 0},
        {"limit": 501},
        {"offset": -1},
    ):
        resp = env.client.get(
            "/api/history", params=params, headers=env.gateway_headers
        )
        assert resp.status_code in (400, 422), f"{params}: {resp.status_code} {resp.text}"

    # --- Pagination ------------------------------------------------------
    seen_ids = []
    for offset in range(0, 7, 2):
        page = _get_history(env, limit=2, offset=offset)
        assert page["limit"] == 2
        assert page["offset"] == offset
        assert page["total"] == 7
        expected_len = 1 if offset == 6 else 2
        assert len(page["items"]) == expected_len
        seen_ids.extend(item["id"] for item in page["items"])
    assert seen_ids == ordered_ids

    beyond = _get_history(env, limit=2, offset=10)
    assert beyond["items"] == []
    assert beyond["total"] == 7

    big_page = _get_history(env, limit=500, offset=0)
    assert len(big_page["items"]) == 7
    assert big_page["limit"] == 500

    # Filtered pagination keeps the filtered total.
    filtered_page = _get_history(
        env, provider="TokenRouter", limit=2, offset=0
    )
    assert filtered_page["total"] == 5
    assert len(filtered_page["items"]) == 2
    assert all(i["provider"] == "TokenRouter" for i in filtered_page["items"])
    filtered_page2 = _get_history(
        env, provider="TokenRouter", limit=2, offset=4
    )
    assert len(filtered_page2["items"]) == 1
    assert filtered_page2["total"] == 5


def test_history_facets(env):
    _seed_history(env)
    resp = env.client.get("/api/history/facets", headers=env.gateway_headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert set(data.keys()) >= {"providers", "models", "kinds", "statuses"}
    assert set(data["providers"]) == {"TokenRouter", "OtherProvider"}
    assert len(data["providers"]) == len(set(data["providers"]))
    assert set(data["models"]) == {GATEWAY_MODEL, "custom-model"}
    assert "pending-model" not in data["models"]
    assert set(data["kinds"]) == {"gateway", "hermes_test", "test", "health"}
    assert set(data["statuses"]) == {200, 429, 502}
    assert 0 not in data["statuses"], "pending status must not be a facet"
    assert all(isinstance(p, str) for p in data["providers"])
    assert all(isinstance(m, str) for m in data["models"])
    assert all(isinstance(k, str) for k in data["kinds"])
    assert all(isinstance(s, int) for s in data["statuses"])


def test_history_json_and_csv_exports_contain_all_rows_and_no_secrets(env):
    a, b, base, ids = _seed_history(env)
    secrets = [UPSTREAM_KEY, SECOND_UPSTREAM_KEY, env.gateway_key]

    # --- JSON export -----------------------------------------------------
    resp = env.client.get(
        "/api/history", params={"format": "json"}, headers=env.gateway_headers
    )
    assert resp.status_code == 200, resp.text
    assert "application/json" in resp.headers.get("content-type", "")
    disposition = resp.headers.get("content-disposition", "")
    assert "attachment" in disposition.lower()
    assert ".json" in disposition.lower()
    assert "no-store" in resp.headers.get("cache-control", "").lower()
    for secret in secrets:
        assert secret not in resp.text
    assert "api_key" not in resp.text
    assert "Authorization" not in resp.text

    exported = resp.json()
    assert isinstance(exported, list)
    assert len(exported) == 7, "export returns all matching rows, ignoring pagination"
    assert [item["id"] for item in exported] == [
        ids["r6"],
        ids["r5"],
        ids["r4"],
        ids["r3"],
        ids["r2"],
        ids["r1"],
        ids["old"],
    ]
    for item in exported:
        assert HISTORY_ITEM_KEYS <= set(item.keys())
    exported_failed = env.client.get(
        "/api/history",
        params={"format": "json", "provider": "OtherProvider", "limit": 1},
        headers=env.gateway_headers,
    )
    assert exported_failed.status_code == 200
    failed_rows = exported_failed.json()
    assert isinstance(failed_rows, list) and len(failed_rows) == 2
    assert {row["id"] for row in failed_rows} == {ids["r3"], ids["r5"]}

    # --- CSV export ------------------------------------------------------
    csv_resp = env.client.get(
        "/api/history", params={"format": "csv"}, headers=env.gateway_headers
    )
    assert csv_resp.status_code == 200, csv_resp.text
    assert "text/csv" in csv_resp.headers.get("content-type", "")
    disposition = csv_resp.headers.get("content-disposition", "")
    assert "attachment" in disposition.lower()
    assert ".csv" in disposition.lower()
    assert "no-store" in csv_resp.headers.get("cache-control", "").lower()
    for secret in secrets:
        assert secret not in csv_resp.text
    assert "Authorization" not in csv_resp.text

    reader = csv.DictReader(io.StringIO(csv_resp.text))
    assert reader.fieldnames == CSV_COLUMNS
    rows = list(reader)
    assert len(rows) == 7
    assert [int(row["status"]) for row in rows] == [200, 200, 200, 502, 429, 200, 200]
    assert rows[0]["kind"] == "health"
    assert rows[0]["account_name"] == "Alpha"
    assert int(rows[0]["total_tokens"]) == 2
    assert rows[1]["model"] == "custom-model"
    assert rows[1]["provider"] == "OtherProvider"
    assert int(rows[1]["account_id"]) == b["id"]
    assert rows[-1]["account_name"] == "Deleted Old"
    assert rows[-1]["account_id"] == ""
    assert "pending-model" not in csv_resp.text

    filtered_csv = env.client.get(
        "/api/history",
        params={"format": "csv", "kind": "gateway"},
        headers=env.gateway_headers,
    )
    assert filtered_csv.status_code == 200
    filtered_reader = csv.DictReader(io.StringIO(filtered_csv.text))
    filtered_rows = list(filtered_reader)
    assert len(filtered_rows) == 4
    assert all(row["kind"] == "gateway" for row in filtered_rows)
    assert {row["account_name"] for row in filtered_rows} == {
        "Alpha",
        "Beta",
        "Deleted Old",
    }


def test_prompts_and_completions_never_stored_in_db_exports_or_logs(env, caplog):
    prompt_marker = "PROMPT_SECRET_7f3a9c_NEVER_STORE_THIS"
    reply_marker = "REPLY_SECRET_4b8d2e_NEVER_STORE_THIS"
    env.add_active_account("No Store")
    env.transport.handler = lambda rec: ok_chat_response(
        content=f"answer {reply_marker}",
        prompt_tokens=9,
        completion_tokens=4,
    )

    caplog.set_level(logging.DEBUG)
    resp = env.chat(
        body=env.chat_body(
            messages=[
                {"role": "system", "content": f"system {prompt_marker}"},
                {"role": "user", "content": f"user {prompt_marker}"},
            ]
        )
    )
    assert resp.status_code == 200, resp.text
    assert reply_marker in resp.text
    env.wait_until(lambda: env.count("requests", "status > 0") == 1)
    assert prompt_marker in env.transport.requests[0].content.decode()
    assert env.transport.requests[0].json["messages"][0]["content"].endswith(prompt_marker)

    # SQLite main DB and WAL/SHM (if present).
    db_files = env.sqlite_files()
    assert any(p.name == "data.db" for p in db_files)
    for path in db_files:
        raw = path.read_bytes()
        assert prompt_marker.encode() not in raw, f"prompt stored in {path.name}"
        assert reply_marker.encode() not in raw, f"reply stored in {path.name}"

    # Nothing anywhere in the app home directory.
    assert env.files_containing(prompt_marker) == []
    assert env.files_containing(reply_marker) == []

    # Requests table metadata only.
    row = env.request_rows()[0]
    assert prompt_marker not in json.dumps(row)
    assert reply_marker not in json.dumps(row)
    assert row["status"] == 200
    assert row["input_tokens"] == 9 and row["output_tokens"] == 4

    # History JSON, CSV, monitoring and dashboard state never include content.
    for url in (
        "/api/history",
        "/api/history?format=json",
        "/api/history?format=csv",
        "/api/state",
        "/api/monitoring",
    ):
        r = env.client.get(url, headers=env.gateway_headers)
        assert r.status_code == 200, url
        assert prompt_marker not in r.text, f"prompt leaked in {url}"
        assert reply_marker not in r.text, f"reply leaked in {url}"

    # Logs contain only metadata.
    assert prompt_marker not in caplog.text
    assert reply_marker not in caplog.text
    assert UPSTREAM_KEY not in caplog.text
    assert env.gateway_key not in caplog.text

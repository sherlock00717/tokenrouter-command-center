"""Automatic proxy re-check after cooldown and smart pool distribution."""
from __future__ import annotations

import asyncio
import time

from backend.app import proxy_recheck


def _import(env, text: str) -> dict[str, object]:
    resp = env.client.post(
        "/api/proxies/import", json={"text": text}, headers=env.gateway_headers
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _row(env, proxy_id: int) -> dict[str, object]:
    return env.db.query_one("SELECT * FROM proxy_pool WHERE id = ?", (proxy_id,))


def _set_flags(env, proxy_id: int, **fields: object) -> None:
    names = list(fields)
    sql = f"UPDATE proxy_pool SET {', '.join(n + ' = ?' for n in names)} WHERE id = ?"
    env.db.execute(sql, [fields[n] for n in names] + [proxy_id])


def test_collect_due_rows_returns_only_expired_failed_rows(env):
    assert _import(env, "http://127.0.0.1:1").get("added", 1) >= 1
    assert _import(env, "http://127.0.0.1:2").get("added", 1) >= 1
    env.db.execute(
        "UPDATE proxy_pool SET consecutive_failures = 1, last_error = 'x', "
        "cooldown_until = ? WHERE id = 1",
        (time.time() - 1.0,),
    )
    _set_flags(env, 2, consecutive_failures=0, last_error=None, cooldown_until=0)

    due = proxy_recheck.collect_due_rows(env.state)
    assert [row["id"] for row in due] == [1]

    # Clean row 1, then check that a row still inside its cooldown is not due.
    _set_flags(env, 1, consecutive_failures=0, last_error=None, cooldown_until=0)
    env.db.execute(
        "UPDATE proxy_pool SET consecutive_failures = 2, cooldown_until = ? WHERE id = 2",
        (time.time() + 100.0,),
    )
    due = proxy_recheck.collect_due_rows(env.state)
    assert due == []


def test_recheck_pass_success_resets_row(env, monkeypatch):
    _import(env, "http://127.0.0.1:1")
    _set_flags(env, 1, consecutive_failures=2, last_error="boom", cooldown_until=time.time() - 1.0)

    async def fake_target(url, timeout):
        return None

    async def fake_probe(url, check_url, timeout):
        return True, None

    monkeypatch.setattr(proxy_recheck, "_check_target", fake_target)
    monkeypatch.setattr(proxy_recheck, "_probe", fake_probe)

    result = asyncio.run(proxy_recheck.run_recheck_pass(env.state))
    assert result["ok"] is True
    assert result["tested"] == 1
    assert result["working"] == 1
    assert result["failed"] == 0

    row = _row(env, 1)
    assert row["consecutive_failures"] == 0
    assert row["last_error"] is None
    assert row["cooldown_until"] == 0
    assert row["success_count"] >= 1


def test_recheck_pass_failure_restarts_cooldown(env, monkeypatch):
    _import(env, "http://127.0.0.1:1")
    _set_flags(env, 1, consecutive_failures=1, last_error="old", cooldown_until=time.time() - 1.0)

    async def fake_target(url, timeout):
        return None

    async def fake_probe(url, check_url, timeout):
        return False, "refused"

    monkeypatch.setattr(proxy_recheck, "_check_target", fake_target)
    monkeypatch.setattr(proxy_recheck, "_probe", fake_probe)

    result = asyncio.run(proxy_recheck.run_recheck_pass(env.state))
    assert result["working"] == 0
    assert result["failed"] == 1
    assert result["results"][0]["ok"] is False

    row = _row(env, 1)
    assert row["last_error"] == "refused"
    assert row["consecutive_failures"] == 2
    assert float(row["cooldown_until"]) > time.time()


def test_pick_pool_proxy_prefers_healthy_most_proven_then_least_recent(env):
    _import(env, "http://127.0.0.1:1")
    _import(env, "http://127.0.0.1:2")
    _import(env, "http://127.0.0.1:3")
    _set_flags(env, 1, consecutive_failures=0, success_count=5, last_used_at=1000.0, cooldown_until=0)
    _set_flags(env, 2, consecutive_failures=0, success_count=1, last_used_at=2000.0, cooldown_until=0)
    _set_flags(env, 3, consecutive_failures=3, success_count=0, last_used_at=0.0, cooldown_until=0)

    gateway = env.state.gateway
    first = gateway._pick_pool_proxy(set())
    assert first is not None and int(first["id"]) == 1
    second = gateway._pick_pool_proxy({1})
    assert second is not None and int(second["id"]) == 2
    third = gateway._pick_pool_proxy({1, 2})
    assert third is not None and int(third["id"]) == 3

    # A proxy still inside its cooldown is skipped while others are available.
    _set_flags(env, 2, cooldown_until=time.time() + 1000.0)
    pick = gateway._pick_pool_proxy(set())
    assert pick is not None and int(pick["id"]) == 1
    # When only the cooling proxy is left, it is still picked (existing fallback).
    pick = gateway._pick_pool_proxy({1, 3})
    assert pick is not None and int(pick["id"]) == 2

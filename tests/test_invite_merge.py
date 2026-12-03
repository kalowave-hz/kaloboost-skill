"""Tests for targeted invitation groups & invitation group merge CLI commands and MCP annotations."""

from __future__ import annotations

import json
import pytest

from conftest import page
from kaloboost.cli import main


def test_invite_group_reads_and_merge_lifecycle(env, capsys):
    env.responses["/invitation-groups"] = page([
        {
            "invite_id": "inv-1", "channel_invite_id": "tk-1", "shop_id": "S1",
            "name": "Autumn", "status": "ON_GOING", "can_merge": True,
            "creator_count": 10, "product_count": 1, "creator_added_count": 2,
            "creator_posted_count": 1, "end_time": "2026-12-31T00:00:00Z", "products": [],
        }
    ])
    assert main(["invite-group", "list", "--shop", "S1", "--product", "p1", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"][0]["invite_id"] == "inv-1"

    env.responses["/invitation-groups/inv-1"] = {"data": {"invite_id": "inv-1", "name": "Autumn", "can_merge": True}}
    assert main(["invite-group", "get", "inv-1", "--shop", "S1", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["invite_id"] == "inv-1"

    env.responses["/invitation-group-merges:precheck"] = {"data": {
        "can_merge": True, "exceeded": False, "current_creator_count": 18,
        "max_creator_count": 50, "duplicate_count": 2, "block_reason": None,
    }}
    assert main(["invite-merge", "precheck", "inv-1", "inv-2", "--shop", "S1", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["can_merge"] is True

    # Dry-run without --yes emits idempotency_key and sends nothing
    assert main(["invite-merge", "create", "inv-2", "inv-3", "--target", "inv-1", "--shop", "S1", "--json"]) == 0
    dry = json.loads(capsys.readouterr().out)["dry_run"]
    key = dry["idempotency_key"]
    assert dry["body"] == {"shop_id": "S1", "target_invite_id": "inv-1", "source_invite_ids": ["inv-2", "inv-3"]}

    env.responses["/invitation-group-merges"] = {"data": {
        "merge_task_id": "mt-1", "shop_id": "S1", "target_invite_id": "inv-1",
        "target_name": "Autumn_Merger", "status": "INIT",
    }}
    assert main(["invite-merge", "create", "inv-2", "inv-3", "--target", "inv-1", "--shop", "S1",
                 "--idempotency-key", key, "--yes", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["merge_task_id"] == "mt-1"
    method, path, _, headers, _ = env.requests[-1]
    assert (method, path) == ("POST", "/invitation-group-merges")
    assert headers["idempotency-key"] == key

    env.responses["/invitation-group-merges"] = page([
        {"merge_task_id": "mt-1", "status": "COMPLETED", "result_status": "SUCCESS",
         "execution_progress": 100.0, "target_invite_id": "inv-1", "target_name": "Autumn_Merger",
         "added_creator_count": 5, "skipped_creator_count": 1, "created_at": "2026-12-03T00:00:00Z"}
    ])
    assert main(["invite-merges", "--shop", "S1", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"][0]["merge_task_id"] == "mt-1"

    env.responses["/invitation-group-merges/mt-1"] = {"data": {
        "merge_task_id": "mt-1", "status": "COMPLETED", "result_status": "SUCCESS", "records": [],
    }}
    assert main(["invite-merge", "get", "mt-1", "--shop", "S1", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["result_status"] == "SUCCESS"

    env.responses["/invitation-group-merges/mt-1/skipped-creators"] = page([
        {"creator_oecuid": "oec-1", "handle": "alice", "status": "CONFLICT",
         "conflict_invite_id": "inv-9", "conflict_invite_name": "Other"}
    ])
    assert main(["invite-merge", "skipped", "mt-1", "--shop", "S1", "--status", "CONFLICT", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"][0]["handle"] == "alice"

    env.responses["/invitation-group-merges/mt-1:cancel"] = {"data": {
        "merge_task_id": "mt-1", "shop_id": "S1", "status": "CANCELED", "cancel_reason": "USER_CANCELED",
    }}
    assert main(["invite-merge", "cancel", "mt-1", "--shop", "S1", "--yes", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "CANCELED"


def test_invite_merge_validation(env, capsys):
    assert main(["invite-merge", "create", "inv-1", "--target", "inv-1", "--shop", "S1"]) == 2
    capsys.readouterr()
    assert main(["invite-merge", "create", "inv-2", "--shop", "S1"]) == 2
    capsys.readouterr()


def test_invite_merge_mcp_annotations():
    pytest.importorskip("mcp")
    import anyio
    from mcp import Client
    from kaloboost.mcp_server import create_server

    async def check():
        async with Client(create_server()) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            assert tools["invite_group_list"].annotations.read_only_hint
            assert tools["invite_group_get"].annotations.read_only_hint
            assert tools["invite_merge_precheck"].annotations.read_only_hint
            assert tools["invite_merge_list"].annotations.read_only_hint
            assert tools["invite_merge_get"].annotations.read_only_hint
            assert tools["invite_merge_skipped"].annotations.read_only_hint
            assert not tools["invite_merge_create"].annotations.read_only_hint
            assert tools["invite_merge_create"].annotations.destructive_hint
            assert not tools["invite_merge_cancel"].annotations.read_only_hint
            assert tools["invite_merge_cancel"].annotations.destructive_hint

    anyio.run(check)

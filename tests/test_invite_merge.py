"""Tests for targeted invitation groups & invitation group merge CLI commands and MCP annotations."""

from __future__ import annotations

import json
import pytest

from conftest import err, page
from kaloboost.cli import main


def run(capsys, *argv):
    code = main(list(argv))
    return code, capsys.readouterr().out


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



def test_invite_lists_default_text_output(env, capsys):
    """The default (non --json) path of all three list commands must render, not crash."""
    env.responses["/invitation-groups"] = page([
        {"invite_id": "inv-1", "name": "Autumn", "status": "ON_GOING", "can_merge": True,
         "creator_count": 10, "product_count": 1, "creator_added_count": 2,
         "creator_posted_count": 1, "end_time": "2026-12-31T00:00:00Z"}
    ], cursor="c2")
    assert main(["invite-group", "list", "--shop", "S1"]) == 0
    out = capsys.readouterr().out
    assert "inv-1" in out and "--cursor c2" in out

    env.responses["/invitation-group-merges"] = page([
        {"merge_task_id": "mt-1", "status": "COMPLETED", "result_status": "SUCCESS",
         "execution_progress": 100.0, "target_invite_id": "inv-1", "target_name": "Autumn_Merger",
         "added_creator_count": 5, "skipped_creator_count": 1, "created_at": "2026-12-03T00:00:00Z"}
    ])
    assert main(["invite-merge", "--shop", "S1"]) == 0  # bare noun defaults to list
    assert "mt-1" in capsys.readouterr().out

    env.responses["/invitation-group-merges/mt-1/skipped-creators"] = page([
        {"creator_oecuid": "oec-1", "handle": "alice", "status": "CONFLICT",
         "conflict_invite_id": "inv-9", "conflict_invite_name": "Other"}
    ])
    assert main(["invite-merge", "skipped", "mt-1", "--shop", "S1"]) == 0
    assert "alice" in capsys.readouterr().out

    # Empty pages render an empty-state, not a crash
    env.responses["/invitation-groups"] = page([])
    assert main(["invite-group", "list", "--shop", "S1"]) == 0
    capsys.readouterr()
    env.responses["/invitation-group-merges"] = page([])
    assert main(["invite-merge", "list", "--shop", "S1"]) == 0
    capsys.readouterr()
    env.responses["/invitation-group-merges/mt-1/skipped-creators"] = page([])
    assert main(["invite-merge", "skipped", "mt-1", "--shop", "S1"]) == 0
    capsys.readouterr()


def test_invite_lists_json_cursor_shape(env, capsys):
    """JSON output keeps next_cursor at the top level like every other paginated command."""
    env.responses["/invitation-groups"] = page([{"invite_id": "inv-1"}], cursor="c9")
    assert main(["invite-group", "list", "--shop", "S1", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["next_cursor"] == "c9" and "page" not in payload

    env.responses["/invitation-group-merges"] = page([{"merge_task_id": "mt-1"}], cursor="c8")
    assert main(["invite-merge", "list", "--shop", "S1", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["next_cursor"] == "c8" and "page" not in payload

    env.responses["/invitation-group-merges/mt-1/skipped-creators"] = page([{"handle": "alice"}], cursor="c7")
    assert main(["invite-merge", "skipped", "mt-1", "--shop", "S1", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["next_cursor"] == "c7" and "page" not in payload


def test_invite_ids_are_url_encoded(env, capsys):
    """IDs with path/query-breaking characters must be percent-encoded in the URL."""
    tricky = "inv/1?x#y"
    quoted = "inv%2F1%3Fx%23y"
    env.responses[f"/invitation-groups/{quoted}"] = {"data": {"invite_id": tricky}}
    assert main(["invite-group", "get", tricky, "--shop", "S1", "--json"]) == 0
    capsys.readouterr()
    assert env.requests[-1][1] == f"/invitation-groups/{quoted}"

    env.responses[f"/invitation-group-merges/{quoted}"] = {"data": {"merge_task_id": tricky, "records": []}}
    assert main(["invite-merge", "get", tricky, "--shop", "S1", "--json"]) == 0
    capsys.readouterr()
    assert env.requests[-1][1] == f"/invitation-group-merges/{quoted}"

    env.responses[f"/invitation-group-merges/{quoted}:cancel"] = {"data": {"merge_task_id": tricky, "status": "CANCELED"}}
    assert main(["invite-merge", "cancel", tricky, "--shop", "S1", "--yes", "--json"]) == 0
    capsys.readouterr()
    assert env.requests[-1][1] == f"/invitation-group-merges/{quoted}:cancel"


def test_invite_merge_precheck_comma_separated_single_argument(env, capsys):
    """`precheck inv-1,inv-2` is two groups after comma-splitting and must pass validation."""
    env.responses["/invitation-group-merges:precheck"] = {"data": {"can_merge": True}}
    assert main(["invite-merge", "precheck", "inv-1,inv-2", "--shop", "S1", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["can_merge"] is True
    _, _, _, _, body = env.requests[-1]
    assert body["invite_ids"] == ["inv-1", "inv-2"]

    # A single unique id is still rejected
    assert main(["invite-merge", "precheck", "inv-1", "--shop", "S1"]) == 2
    capsys.readouterr()


def test_invite_merge_credential_error_guides_reauthorization(capsys, env):
    """SHOP_CREDENTIAL_UNAVAILABLE must point at restoring authorization, not away from it."""
    env.responses["/invitation-group-merges"] = err(
        422, "CHANNEL_NOT_AVAILABLE", "shop_id", "SHOP_CREDENTIAL_UNAVAILABLE",
    )
    code, out = run(capsys, "invite-merge", "create", "inv-2", "--target", "inv-1", "--shop", "S1",
                    "--idempotency-key", "k12345678", "--yes")
    assert code == 1
    assert "re-authorize" in out
    assert "authorizing won't help" not in out


def test_invite_merge_caps_apply_to_distinct_ids(env, capsys):
    """Caps count distinct ids after dedupe: duplicates never shrink the budget."""
    env.responses["/invitation-group-merges:precheck"] = {"data": {"can_merge": True}}
    # 3 distinct ids with repetitions, comma-separated and positional mixed
    assert main(["invite-merge", "precheck", "a,b", "b,c", "a", "--shop", "S1", "--json"]) == 0
    capsys.readouterr()
    _, _, _, _, body = env.requests[-1]
    assert body["invite_ids"] == ["a", "b", "c"]

    # --product dedupe: same product twice counts once
    env.responses["/invitation-groups"] = page([])
    assert main(["invite-group", "list", "--shop", "S1", "--product", "p1", "--product", "p1,p2", "--json"]) == 0
    capsys.readouterr()
    _, _, query, _, _ = env.requests[-1]
    assert query["product_ids"] == "p1,p2"

    # 101 distinct sources are still rejected (cap applies to what would be sent)
    ids = [f"s{i}" for i in range(101)]
    assert main(["invite-merge", "create", *ids, "--target", "t0", "--shop", "S1"]) == 2
    capsys.readouterr()
    # exactly 100 distinct non-target sources pass even with duplicates and the target mixed in
    ok_ids = [f"s{i}" for i in range(100)] + ["t0", "s0"]
    assert main(["invite-merge", "create", *ok_ids, "--target", "t0", "--shop", "S1", "--json"]) == 0
    dry = json.loads(capsys.readouterr().out)["dry_run"]
    assert len(dry["body"]["source_invite_ids"]) == 100
    assert "t0" not in dry["body"]["source_invite_ids"]


def test_invite_merge_create_confirmation_hint_carries_key(capsys, env):
    """The text dry run must tell the user to confirm with the same idempotency key it previewed."""
    code, out = run(capsys, "invite-merge", "create", "inv-2", "--target", "inv-1", "--shop", "S1")
    assert code == 0
    key_line = next(ln for ln in out.splitlines() if "idempotency_key" in ln)
    key = key_line.rsplit(None, 1)[-1]
    assert f"--idempotency-key {key} --yes" in out


def test_invite_merge_confirmation_hint_quotes_key_with_spaces(capsys, env):
    """A key containing spaces must be shell-quoted, or pasting the hint would split it into
    an extra positional source_invite_id and the confirmed merge could cancel a group the
    preview never showed."""
    code, out = run(capsys, "invite-merge", "create", "inv-2", "--target", "inv-1", "--shop", "S1",
                    "--idempotency-key", "autumn batch")
    assert code == 0
    assert "--idempotency-key 'autumn batch' --yes" in out
    # and the positional list in the preview is still just inv-2 (no stray second source)
    assert "source_invite_ids[1]: inv-2" in out
    assert "source_invite_ids[2]" not in out


def test_invite_merge_error_advice(capsys, env):
    env.responses["/invitation-group-merges"] = err(
        409, "RESOURCE_VERSION_CONFLICT", "shop_id", "SHOP_HAS_EXECUTING_TASK",
    )
    code, out = run(capsys, "invite-merge", "create", "inv-2", "--target", "inv-1", "--shop", "S1",
                    "--idempotency-key", "k12345678", "--yes")
    assert code == 1 and "invite-merge list" in out and "--status INIT" in out and "read it again" not in out

    env.responses["/invitation-group-merges"] = err(
        422, "PLATFORM_REJECTED", "invite_ids", "CREATOR_LIMIT_EXCEEDED",
    )
    code, out = run(capsys, "invite-merge", "create", "inv-2", "--target", "inv-1", "--shop", "S1",
                    "--idempotency-key", "k12345678", "--yes")
    assert code == 1 and "invite-merge precheck" in out and "TikTok refused" not in out

    env.responses["/invitation-group-merges"] = err(
        422, "PLATFORM_REJECTED", "invite_ids", "INVITE_STATUS_NOT_ONGOING",
    )
    code, out = run(capsys, "invite-merge", "create", "inv-2", "--target", "inv-1", "--shop", "S1",
                    "--idempotency-key", "k12345678", "--yes")
    assert code == 1 and "can_merge" in out and "TikTok refused" not in out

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
            assert tools["invite_merge_cancel"].annotations.idempotent_hint
            assert not tools["invite_merge_create"].annotations.idempotent_hint

    anyio.run(check)

"""Targeted invitation groups & invitation group merge commands."""

from __future__ import annotations

import shlex
import urllib.parse
import uuid

from .. import api, render
from ..core import Command, Flag
from ..errors import UsageError
from . import common

GROUP_STATUSES = ("ALL", "ON_GOING", "EXPIRING", "CANCELING", "COMPLETED")
MERGE_STATUSES = ("INIT", "DOING", "COMPLETED", "CANCELED")
SKIPPED_STATUSES = ("CONFLICT", "ALREADY_IN_GROUP", "SKIPPED_GROUP_FULL", "UNAVAILABLE", "MOVED_INVALID")


def _q(value: str) -> str:
    return urllib.parse.quote(value, safe="")


def _unique_ids(values: list[str], noun: str, cap: int) -> list[str]:
    """Comma-split, dedupe (order kept), then cap — the API limits distinct ids."""
    ids = list(dict.fromkeys(common.ids(values, noun)))
    if len(ids) > cap:
        raise UsageError(f"at most {cap} distinct {noun}s per call, got {len(ids)}")
    return ids


def _operator_flag() -> Flag:
    return Flag("--operator", "company member email or mobile (optional; defaults to caller in gateway mode)", metavar="EMAIL|PHONE")


def group_list(cfg, opts, args) -> int:
    shop_id = common.shop(cfg, opts)
    products = _unique_ids(opts["product"], "product_id", 50) if opts.get("product") else []
    params: dict = {"shop_id": shop_id}
    if opts.get("status"):
        params["status"] = opts["status"]
    if opts.get("name"):
        params["name"] = opts["name"].strip()
    if products:
        params["product_ids"] = ",".join(products)
    rows, cursor, pages = common.fetch_pages(cfg, "/invitation-groups", params, opts)
    if opts.get("json"):
        common.dump_json({"data": rows, "next_cursor": cursor})
        return 0
    base = common.again(
        "invite-group list",
        *common.flag_pairs(shop=shop_id, status=opts.get("status"), name=opts.get("name"), limit=opts.get("limit")),
        *[x for p in products for x in ("--product", p)],
    )
    if not rows:
        render.emit_empty("invitation_groups", f"shop {shop_id}", common.page_hints(rows, cursor, pages, base, opts, []))
        return 0
    table = [
        {
            "invite_id": r.get("invite_id"),
            "name": render.clip(r.get("name")),
            "status": r.get("status"),
            "can_merge": r.get("can_merge"),
            "creators": r.get("creator_count"),
            "products": r.get("product_count"),
            "added": r.get("creator_added_count"),
            "posted": r.get("creator_posted_count"),
            "end_time": r.get("end_time"),
        }
        for r in rows
    ]
    render.emit_table(
        "invitation_groups", table,
        ["invite_id", "name", "status", "can_merge", "creators", "products", "added", "posted", "end_time"],
    )
    render.emit_help(common.page_hints(rows, cursor, pages, base, opts, [
        "can_merge=false: already in another merge or not in a mergeable status — `boost invite-group get <id> --shop %s`" % shop_id,
    ]))
    return 0


def group_get(cfg, opts, args) -> int:
    shop_id = common.shop(cfg, opts)
    env = api.request(cfg, "GET", f"/invitation-groups/{_q(args[0])}", params={"shop_id": shop_id})
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("invitation_group", data)
    return 0


def merge_precheck(cfg, opts, args) -> int:
    shop_id = common.shop(cfg, opts)
    invite_ids = _unique_ids(args, "invite_id", 100)
    if len(invite_ids) < 2:
        raise UsageError("at least 2 unique invitation group IDs are required for precheck")
    body = {"shop_id": shop_id, "invite_ids": invite_ids}
    env = api.request(cfg, "POST", "/invitation-group-merges:precheck", body=body)
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("invite_merge_precheck", data)
    return 0


def merge_create(cfg, opts, args) -> int:
    shop_id = common.shop(cfg, opts)
    target = (opts.get("target") or "").strip()
    if not target:
        raise UsageError("--target <target_invite_id> is required")
    # Cap after excluding the target: the API limits distinct entries of source_invite_ids.
    distinct = list(dict.fromkeys(common.ids(args, "source_invite_id")))
    sources = [x for x in distinct if x != target]
    if not sources:
        raise UsageError("at least one source_invite_id other than --target is required")
    if len(sources) > 100:
        raise UsageError(f"at most 100 distinct source_invite_ids per call, got {len(sources)}")
    body: dict = {
        "shop_id": shop_id,
        "target_invite_id": target,
        "source_invite_ids": sources,
    }
    if opts.get("operator"):
        body["operator_account"] = opts["operator"].strip()
    key = opts.get("idempotency_key") or str(uuid.uuid4())
    # Quote the key: pasted back unquoted, a key with spaces would split into extra positional
    # source_invite_ids and the confirmed merge could cancel a group the preview never showed.
    env = common.send(cfg, opts, "POST", "/invitation-group-merges", body=body, key=key,
                      confirm_flags=f"--idempotency-key {shlex.quote(key)} --yes")
    if env is None:
        return 0
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("invite_merge_accepted", data)
    return 0


def merge_list(cfg, opts, args) -> int:
    shop_id = common.shop(cfg, opts)
    params: dict = {"shop_id": shop_id}
    if opts.get("status"):
        params["status"] = opts["status"]
    rows, cursor, pages = common.fetch_pages(cfg, "/invitation-group-merges", params, opts)
    if opts.get("json"):
        common.dump_json({"data": rows, "next_cursor": cursor})
        return 0
    base = common.again(
        "invite-merge list",
        *common.flag_pairs(shop=shop_id, status=opts.get("status"), limit=opts.get("limit")),
    )
    if not rows:
        render.emit_empty("invite_merge_tasks", f"shop {shop_id}", common.page_hints(rows, cursor, pages, base, opts, []))
        return 0
    table = [
        {
            "merge_task_id": r.get("merge_task_id"),
            "status": r.get("status"),
            "result": r.get("result_status"),
            "progress": r.get("execution_progress"),
            "target_invite_id": r.get("target_invite_id"),
            "target_name": render.clip(r.get("target_name")),
            "added": r.get("added_creator_count"),
            "skipped": r.get("skipped_creator_count"),
            "created_at": r.get("created_at"),
        }
        for r in rows
    ]
    render.emit_table(
        "invite_merge_tasks", table,
        ["merge_task_id", "status", "result", "progress", "target_invite_id", "target_name", "added", "skipped", "created_at"],
    )
    render.emit_help(common.page_hints(rows, cursor, pages, base, opts, [
        "Progress and per-group outcomes: `boost invite-merge get <merge_task_id> --shop %s`" % shop_id,
    ]))
    return 0


def merge_get(cfg, opts, args) -> int:
    shop_id = common.shop(cfg, opts)
    env = api.request(cfg, "GET", f"/invitation-group-merges/{_q(args[0])}", params={"shop_id": shop_id})
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("invite_merge_task", data)
    return 0


def merge_skipped(cfg, opts, args) -> int:
    shop_id = common.shop(cfg, opts)
    params: dict = {"shop_id": shop_id}
    if opts.get("status"):
        params["status"] = opts["status"]
    rows, cursor, pages = common.fetch_pages(cfg, f"/invitation-group-merges/{_q(args[0])}/skipped-creators", params, opts)
    if opts.get("json"):
        common.dump_json({"data": rows, "next_cursor": cursor})
        return 0
    base = common.again(
        "invite-merge skipped",
        args[0],
        *common.flag_pairs(shop=shop_id, status=opts.get("status"), limit=opts.get("limit")),
    )
    if not rows:
        render.emit_empty(
            "invite_merge_skipped_creators", f"merge task {args[0]}",
            common.page_hints(rows, cursor, pages, base, opts, []),
        )
        return 0
    table = [
        {
            "creator_oecuid": r.get("creator_oecuid"),
            "handle": r.get("handle"),
            "status": r.get("status"),
            "conflict_invite_id": r.get("conflict_invite_id"),
            "conflict_invite_name": render.clip(r.get("conflict_invite_name")),
        }
        for r in rows
    ]
    render.emit_table(
        "invite_merge_skipped_creators", table,
        ["creator_oecuid", "handle", "status", "conflict_invite_id", "conflict_invite_name"],
    )
    render.emit_help(common.page_hints(rows, cursor, pages, base, opts, []))
    return 0


def merge_cancel(cfg, opts, args) -> int:
    shop_id = common.shop(cfg, opts)
    params: dict = {"shop_id": shop_id}
    if opts.get("operator"):
        params["operator_account"] = opts["operator"].strip()
    env = common.send(
        cfg, opts, "POST", f"/invitation-group-merges/{_q(args[0])}:cancel",
        params=params, idempotent=False, confirm_flags="--yes",
    )
    if env is None:
        return 0
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("invite_merge_cancel", data)
    return 0


COMMANDS = [
    Command(
        path="invite-group list",
        summary="List targeted invitation groups for a shop (defaults to active ON_GOING + EXPIRING)",
        handler=group_list,
        flags=[
            common.shop_flag(),
            Flag("--status", "filter by status (default: active ON_GOING + EXPIRING)", choices=GROUP_STATUSES),
            Flag("--name", "substring filter on invitation group name", metavar="TEXT"),
            Flag("--product", "filter by TikTok product_id (repeatable, OR semantics, <=50)", kind="multi", default=[], metavar="ID"),
            *common.page_flags(),
        ],
    ),
    Command(
        path="invite-group get",
        summary="Get a targeted invitation group detail and products",
        handler=group_get,
        positional="invite_id",
        pos_min=1,
        pos_max=1,
        flags=[common.shop_flag()],
    ),
    Command(
        path="invite-merge precheck",
        summary="Precheck deduplicated creator count, limit, and mergeability for 2+ invitation groups",
        handler=merge_precheck,
        positional="invite_id",
        pos_min=1,
        pos_max=None,
        flags=[common.shop_flag()],
    ),
    Command(
        path="invite-merge create",
        summary="Merge source invitation groups into --target and cancel sources asynchronously [write, --yes]",
        handler=merge_create,
        positional="source_invite_id",
        pos_min=1,
        pos_max=None,
        flags=[
            common.shop_flag(),
            Flag("--target", "REQUIRED. target invitation group ID that receives creators and stays active", metavar="INVITE_ID"),
            _operator_flag(),
            common.key_flag(),
            common.yes_flag(),
        ],
    ),
    Command(
        path="invite-merge list",
        summary="List invitation group merge tasks for a shop",
        handler=merge_list,
        flags=[
            common.shop_flag(),
            Flag("--status", "filter by merge task status", choices=MERGE_STATUSES),
            *common.page_flags(),
        ],
    ),
    Command(
        path="invite-merge get",
        summary="Get merge task progress, result_status, and per-group outcomes",
        handler=merge_get,
        positional="merge_task_id",
        pos_min=1,
        pos_max=1,
        flags=[common.shop_flag()],
    ),
    Command(
        path="invite-merge skipped",
        summary="List creators skipped or unavailable during a merge task",
        handler=merge_skipped,
        positional="merge_task_id",
        pos_min=1,
        pos_max=1,
        flags=[
            common.shop_flag(),
            Flag("--status", "filter by skip status", choices=SKIPPED_STATUSES),
            *common.page_flags(),
        ],
    ),
    Command(
        path="invite-merge cancel",
        summary="Cancel an invitation group merge task (idempotent) [write, --yes]",
        handler=merge_cancel,
        positional="merge_task_id",
        pos_min=1,
        pos_max=1,
        flags=[common.shop_flag(), _operator_flag(), common.yes_flag()],
    ),
]

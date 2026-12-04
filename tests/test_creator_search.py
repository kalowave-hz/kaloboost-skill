"""WP-26 multi-platform creator search: CLI flag -> request body, paging, errors, MCP tools."""

from __future__ import annotations

import importlib.util
import json

import pytest

from conftest import err
from kaloboost.cli import main

# Request properties of the OpenAPI contract (openapi-v1-current.json, Kalodata/kaloboost-openapi#215).
# The server rejects any other body field with 400 UNKNOWN_FIELD.
YT_FIELDS = {
    "avg_comment_count_max", "avg_comment_count_min", "avg_like_count_max", "avg_like_count_min",
    "avg_view_count_max", "avg_view_count_min", "category_ids", "comment_count_max", "comment_count_min",
    "contact_channels", "creator_ids", "cursor", "engagement_rate_max", "engagement_rate_min",
    "follower_age_groups", "follower_count_max", "follower_count_min", "follower_gender",
    "follower_gender_ratio_max", "follower_gender_ratio_min", "follower_interest_ids",
    "follower_purchase_intent_ids", "follower_regions", "keyword", "like_count_max", "like_count_min", "limit",
    "nickname", "period_days", "region", "sort_by", "sort_direction", "unique_viewer_count_max",
    "unique_viewer_count_min", "video_count_max", "video_count_min", "video_type", "view_count_max",
    "view_count_min",
}
IG_FIELDS = {
    "contact_channels", "creator_ids", "cursor", "engagement_rate_max", "engagement_rate_min",
    "follower_count_max", "follower_count_min", "hashtags", "keyword", "limit", "nickname", "sort_by",
    "sort_direction",
}
SP_FIELDS = {
    "category_ids", "click_count_max", "click_count_min", "creator_ids", "cursor", "follower_count_max",
    "follower_count_min", "gmv_max", "gmv_min", "good_fulfillment", "keyword", "limit", "nickname",
    "orange_tick_kol", "order_count_max", "order_count_min", "region", "sort_by", "sort_direction",
}

YT_CREATOR = {
    "creator_id": "UCabc", "handle": "@gamer", "nickname": "Gamer", "region": "US", "follower_count": 120000,
    "contacts": [{"channel": "EMAIL", "value": "gamer@example.com"}, {"channel": "INSTAGRAM", "value": "gamer.ig"}],
    "categories": [{"category_id": "1001", "level": 1, "name": "Gaming"}],
    "performance": {"avg_view_count": 5000, "engagement_rate": 3.25, "period_days": 90, "video_type": "TOTAL"},
    "audience": {"male_ratio": 70.5},
}


def search_page(items, cursor=None, total=None):
    return {
        "data": {"items": items, "total_count": len(items) if total is None else total},
        "page": {"next_cursor": cursor, "has_more": cursor is not None},
        "request_id": "req_ok",
    }


def last_body(env, path):
    for method, p, _, _, body in reversed(env.requests):
        if p == path:
            assert method == "POST"
            return body
    raise AssertionError(f"no request to {path}")


def test_youtube_every_flag_maps_to_contract_field(env, capsys, tmp_path):
    ids = tmp_path / "ids.txt"
    ids.write_text("# allow-list\nUCfile1\n\nUCfile2\n", encoding="utf-8")
    env.responses["/youtube-creators:search"] = search_page([YT_CREATOR])
    argv = [
        "youtube-creator", "search", "--region", "us", "--keyword", "game", "--nickname", "Pro",
        "--creator", "UC1,UC2", "--creator", "UC3", "--file", str(ids),
        "--category", "1001", "--category", "1001002,1003",
        "--contact", "email,instagram", "--contact", "WHATSAPP",
        "--video-type", "SHORTS", "--period-days", "90",
        "--follower-gender", "FEMALE", "--follower-gender-ratio-min", "40", "--follower-gender-ratio-max", "80.5",
        "--follower-age", "AGE_18_24,age_25_34", "--follower-region", "US", "--follower-region", "other",
        "--follower-interest", "11", "--follower-purchase-intent", "21,22",
        "--follower-count-min", "1000", "--follower-count-max", "500000",
        "--view-count-min", "1", "--view-count-max", "2",
        "--like-count-min", "3", "--like-count-max", "4",
        "--comment-count-min", "5", "--comment-count-max", "6",
        "--video-count-min", "7", "--video-count-max", "8",
        "--engagement-rate-min", "1.5", "--engagement-rate-max", "12.25",
        "--avg-view-count-min", "9", "--avg-view-count-max", "10",
        "--avg-like-count-min", "11", "--avg-like-count-max", "12",
        "--avg-comment-count-min", "13", "--avg-comment-count-max", "14",
        "--unique-viewer-count-min", "15", "--unique-viewer-count-max", "16",
        "--sort", "AVG_VIEW_COUNT", "--order", "ASC", "--limit", "50",
    ]
    assert main(argv) == 0
    body = last_body(env, "/youtube-creators:search")
    assert body == {
        "region": "US", "keyword": "game", "nickname": "Pro",
        "creator_ids": ["UC1", "UC2", "UC3", "UCfile1", "UCfile2"],
        "category_ids": ["1001", "1001002", "1003"],
        "contact_channels": ["EMAIL", "INSTAGRAM", "WHATSAPP"],
        "follower_age_groups": ["AGE_18_24", "AGE_25_34"], "follower_regions": ["US", "OTHER"],
        "follower_interest_ids": ["11"], "follower_purchase_intent_ids": ["21", "22"],
        "video_type": "SHORTS", "period_days": 90, "follower_gender": "FEMALE",
        "follower_gender_ratio_min": 40.0, "follower_gender_ratio_max": 80.5,
        "follower_count_min": 1000, "follower_count_max": 500000, "view_count_min": 1, "view_count_max": 2,
        "like_count_min": 3, "like_count_max": 4, "comment_count_min": 5, "comment_count_max": 6,
        "video_count_min": 7, "video_count_max": 8, "engagement_rate_min": 1.5, "engagement_rate_max": 12.25,
        "avg_view_count_min": 9, "avg_view_count_max": 10, "avg_like_count_min": 11, "avg_like_count_max": 12,
        "avg_comment_count_min": 13, "avg_comment_count_max": 14,
        "unique_viewer_count_min": 15, "unique_viewer_count_max": 16,
        "sort_by": "AVG_VIEW_COUNT", "sort_direction": "ASC", "limit": 50,
    }
    # every contract field except the cursor is reachable from a flag, and nothing else is sent
    assert set(body) == YT_FIELDS - {"cursor"}
    _, _, query, headers, _ = env.requests[-1]
    assert query == {} and "shop_id" not in json.dumps(body)
    out = capsys.readouterr().out
    # contacts are shown in plain text, as in the web console
    assert "EMAIL:gamer@example.com | INSTAGRAM:gamer.ig" in out
    assert "UCabc" in out and "mail-task precheck --platform YOUTUBE" in out


def test_instagram_every_flag_maps_to_contract_field(env, capsys):
    env.responses["/instagram-creators:search"] = search_page([{
        "creator_id": "ig1", "handle": "glow", "follower_count": 9000, "hashtags": ["#skincare"],
        "contacts": [{"channel": "WHATSAPP", "value": "+60123"}],
        "performance": {"engagement_rate": 4.1, "post_count": 12},
    }])
    assert main([
        "ig-creators", "--keyword", "glow", "--nickname", "Glow", "--creator", "ig1,ig2",
        "--hashtag", "#SkinCare", "--hashtag", "#beauty,#makeup", "--contact", "email", "--contact", "WHATSAPP",
        "--follower-count-min", "100", "--follower-count-max", "200",
        "--engagement-rate-min", "0.5", "--engagement-rate-max", "9.99",
        "--sort", "AI_CONTENT_POST_COUNT", "--order", "DESC", "--limit", "200",
    ]) == 0
    body = last_body(env, "/instagram-creators:search")
    assert body == {
        "keyword": "glow", "nickname": "Glow", "creator_ids": ["ig1", "ig2"],
        "hashtags": ["#SkinCare", "#beauty", "#makeup"], "contact_channels": ["EMAIL", "WHATSAPP"],
        "follower_count_min": 100, "follower_count_max": 200,
        "engagement_rate_min": 0.5, "engagement_rate_max": 9.99,
        "sort_by": "AI_CONTENT_POST_COUNT", "sort_direction": "DESC", "limit": 200,
    }
    assert set(body) == IG_FIELDS - {"cursor"}
    out = capsys.readouterr().out
    assert "WHATSAPP:+60123" in out and "mail-task precheck --platform INSTAGRAM" in out


def test_shopee_every_flag_maps_to_contract_field(env, capsys):
    env.responses["/shopee-creators:search"] = search_page([{
        "creator_id": "12345", "handle": "shopee_kol", "region": "ID", "follower_count": 50000,
        "orange_tick_kol": True, "good_fulfillment": False,
        "contacts": [{"channel": "SHOPEE_LIVE", "value": "kol_live"}],
        "performance": {"currency_code": "IDR", "gmv": None, "gmv_range": {"min": 1000, "max": None, "max_unbounded": True},
                        "order_count": 42, "click_count": 900},
    }])
    assert main([
        "shopee-creator", "search", "--region", "id", "--keyword", "123", "--nickname", "Kol",
        "--creator", "12345", "--category", "100,200", "--orange-tick-kol", "true", "--good-fulfillment", "false",
        "--follower-count-min", "1", "--follower-count-max", "2", "--gmv-min", "3", "--gmv-max", "4",
        "--order-count-min", "5", "--order-count-max", "6", "--click-count-min", "7", "--click-count-max", "8",
        "--sort", "CLICK_COUNT", "--order", "ASC",
    ]) == 0
    body = last_body(env, "/shopee-creators:search")
    assert body == {
        "region": "ID", "keyword": "123", "nickname": "Kol", "creator_ids": ["12345"],
        "category_ids": ["100", "200"], "orange_tick_kol": True, "good_fulfillment": False,
        "follower_count_min": 1, "follower_count_max": 2, "gmv_min": 3, "gmv_max": 4,
        "order_count_min": 5, "order_count_max": 6, "click_count_min": 7, "click_count_max": 8,
        "sort_by": "CLICK_COUNT", "sort_direction": "ASC", "limit": 20,
    }
    assert set(body) == SP_FIELDS - {"cursor"}
    out = capsys.readouterr().out
    assert "1000+ IDR" in out and "SHOPEE_LIVE:kol_live" in out
    assert "mail-task" not in out  # Shopee creators can't be emailed through the API


def test_minimal_body_sends_only_region_and_limit(env, capsys):
    assert main(["youtube-creator", "search", "--region", "US"]) == 0
    assert last_body(env, "/youtube-creators:search") == {"region": "US", "limit": 20}
    assert main(["instagram-creator", "search"]) == 0
    assert last_body(env, "/instagram-creators:search") == {"limit": 20}


def test_cursor_page_repeats_filters_and_hint_rebuilds_them(env, capsys):
    env.responses["/youtube-creators:search"] = search_page([YT_CREATOR], cursor="cur2", total=321)
    assert main(["yt-creator", "search", "--region", "US", "--contact", "EMAIL", "--follower-count-min", "10",
                 "--engagement-rate-min", "2.5", "--limit", "5"]) == 0
    out = capsys.readouterr().out
    assert "321 creators match" in out
    hint = next(line for line in out.splitlines() if "More:" in line)
    cmd = hint.split("`")[1]
    assert cmd == ("boost youtube-creator search --region US --contact EMAIL --follower-count-min 10 "
                   "--engagement-rate-min 2.5 --limit 5 --cursor cur2")
    assert "dedupe by creator_id" in out

    env.responses["/youtube-creators:search"] = search_page([], total=321)
    assert main(["yt-creator", "search", "--region", "US", "--contact", "EMAIL", "--follower-count-min", "10",
                 "--engagement-rate-min", "2.5", "--limit", "5", "--cursor", "cur2"]) == 0
    body = last_body(env, "/youtube-creators:search")
    assert body["cursor"] == "cur2" and body["limit"] == 5 and body["contact_channels"] == ["EMAIL"]


def test_all_follows_cursor_dedupes_and_paces(env, capsys, monkeypatch):
    sleeps = []
    monkeypatch.setattr("kaloboost.commands.creator_search.time.sleep", sleeps.append)
    a, b, c = (dict(YT_CREATOR, creator_id=x) for x in ("A", "B", "C"))
    env.responses["/youtube-creators:search"] = [
        search_page([a, b], cursor="p2", total=3),
        search_page([b, c], cursor=None, total=3),
    ]
    assert main(["youtube-creator", "search", "--region", "US", "--all", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert [i["creator_id"] for i in out["items"]] == ["A", "B", "C"]
    assert out["total_count"] == 3 and out["next_cursor"] is None and out["has_more"] is False
    bodies = [r[4] for r in env.requests]
    assert "cursor" not in bodies[0] and bodies[1]["cursor"] == "p2"
    assert {k: v for k, v in bodies[1].items() if k != "cursor"} == bodies[0]
    assert sleeps == [0.6]


def test_all_stops_at_page_cap(env, capsys):
    env.responses["/shopee-creators:search"] = lambda q, body: search_page(
        [{"creator_id": f"{len(env.requests)}"}], cursor=f"p{len(env.requests) + 1}", total=999)
    assert main(["shopee-creator", "search", "--region", "TH", "--all"]) == 0
    assert len(env.requests) == 10
    out = capsys.readouterr().out
    assert "Stopped after 10 pages" in out and "--all --cursor p11" in out


def test_json_single_page_is_raw_data_plus_page(env, capsys):
    env.responses["/youtube-creators:search"] = search_page([YT_CREATOR], cursor="n", total=7)
    assert main(["youtube-creator", "search", "--region", "US", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"items": [YT_CREATOR], "total_count": 7, "next_cursor": "n", "has_more": True}


@pytest.mark.parametrize("argv, message", [
    (["youtube-creator", "search"], "--region is required"),
    (["shopee-creator", "search", "--region", "  "], "--region is required"),
    (["youtube-creator", "search", "--region", "US", "--contact", "SHOPEE_LIVE"], "unsupported --contact"),
    (["instagram-creator", "search", "--contact", "INSTAGRAM"], "unsupported --contact"),
    (["youtube-creator", "search", "--region", "US", "--follower-age", "AGE_13_17"], "unsupported --follower-age"),
    (["youtube-creator", "search", "--region", "US", "--follower-gender-ratio-min", "10"], "--follower-gender"),
    (["youtube-creator", "search", "--region", "US", "--period-days", "60", "--follower-interest", "1"],
     "--period-days 90"),
    (["youtube-creator", "search", "--region", "US", "--period-days", "45"], "90, 60 or 28"),
    (["youtube-creator", "search", "--region", "US", "--engagement-rate-min", "1.234"], "at most 2 decimals"),
    (["youtube-creator", "search", "--region", "US", "--engagement-rate-min", "nan"], "finite number"),
    (["youtube-creator", "search", "--region", "US", "--follower-gender", "MALE",
      "--follower-gender-ratio-max", "101"], "at most 100"),
    (["shopee-creator", "search", "--region", "ID", "--gmv-min", "10", "--gmv-max", "5"], "greater than"),
    (["shopee-creator", "search", "--region", "ID", "--follower-count-min", "-1"], "at least 0"),
    (["shopee-creator", "search", "--region", "ID", "--orange-tick-kol", "yes"], "invalid value"),
    (["instagram-creator", "search", "--hashtag", ",".join(f"#t{i}" for i in range(11))], "at most 10"),
    (["instagram-creator", "search", "--limit", "201"], "--limit must be 1-200"),
    (["instagram-creator", "search", "--limit", "0"], "--limit must be 1-200"),
    (["instagram-creator", "search", "--creator", " , "], "holds no value"),
    (["instagram-creator", "search", "--contact", " , "], "--contact was given but holds no value"),
    (["youtube-creator", "search", "--region", "US", "--category", ""], "--category was given"),
    (["instagram-creator", "search", "--file", ""], "empty path"),
    (["instagram-creator", "search", "--file", "~no-such-user-xyz/ids.txt"], "cannot read --file"),
    (["youtube-creator", "search", "--region", "US", "--follower-gender", "MALE",
      "--follower-gender-ratio-max", "100.000000000000001"], "more digits"),
    (["instagram-creator", "search", "--engagement-rate-max", "21474836.48"], "at most 21474836.47"),
    (["instagram-creator", "search", "--region", "US"], "unknown flag --region"),
])
def test_local_validation_never_calls_api(env, capsys, argv, message):
    assert main(argv) == 2
    assert message in capsys.readouterr().out
    assert env.requests == []


def test_capability_unavailable_is_explained(env, capsys):
    env.responses["/youtube-creators:search"] = err(503, "CAPABILITY_UNAVAILABLE", "creator_search", "UNAVAILABLE")
    assert main(["youtube-creator", "search", "--region", "US"]) == 1
    out = capsys.readouterr().out
    assert "creator_search" in out and "retrying won't help" in out
    assert len(env.requests) == 1


def test_slow_search_is_not_resent(env, capsys):
    env.responses["/instagram-creators:search"] = err(
        503, "UPSTREAM_UNAVAILABLE", message="The creator search took too long; narrow the filters")
    assert main(["instagram-creator", "search"]) == 1
    assert len(env.requests) == 1
    assert "narrow the filters" in capsys.readouterr().out


def test_server_capacity_and_platform_switch_hints(env, capsys):
    env.responses["/shopee-creators:search"] = (*err(429, "RATE_LIMITED", "server_capacity", "TEMPORARILY_LIMITED"),
                                                {"Retry-After": "1"})
    assert main(["shopee-creator", "search", "--region", "ID"]) == 1
    out = capsys.readouterr().out
    assert "RATE_LIMITED [server_capacity/TEMPORARILY_LIMITED]" in out and "one at a time" in out
    assert len(env.requests) == 3  # 429 with a short Retry-After is retried, like every other call

    env.responses["/shopee-creators:search"] = err(422, "CHANNEL_NOT_AVAILABLE", "platform", "PLATFORM_UNAVAILABLE")
    assert main(["shopee-creator", "search", "--region", "ID"]) == 1
    assert "switched off" in capsys.readouterr().out

    env.responses["/shopee-creators:search"] = err(400, "INVALID_ARGUMENT", "region", "REGION_NOT_SUPPORTED")
    assert main(["shopee-creator", "search", "--region", "US"]) == 1
    assert "boost shopee-creator filter-options" in capsys.readouterr().out


def test_empty_result(env, capsys):
    env.responses["/youtube-creators:search"] = search_page([], total=0)
    assert main(["youtube-creator", "search", "--region", "US"]) == 0
    out = capsys.readouterr().out
    assert "0 results" in out and "filter-options" in out


def test_filter_options_render_and_json(env, capsys):
    options = {
        "regions": [{"region": "US", "name": "United States"}],
        "categories": [{"category_id": "1001", "name": "Gaming",
                        "children": [{"category_id": "1001002", "name": "Esports", "children": []}]}],
        "follower_interests": [{"id": "11", "name": "Tech"}],
        "follower_purchase_intents": [{"id": "21", "name": "Phones"}],
        "follower_age_groups": ["AGE_18_24"], "follower_regions": ["US", "OTHER"],
        "contact_channels": ["EMAIL"], "sort_by": ["FOLLOWER_COUNT"], "pagination": {"max_limit": 200},
    }
    env.responses["/youtube-creators/filter-options"] = {"data": options, "request_id": "r"}
    assert main(["youtube-creator", "filter-options"]) == 0
    out = capsys.readouterr().out
    assert '"1001002",Esports,"1001",2' in out
    assert "max_limit: 200" in out and "follower_interests[1]" in out
    method, path, *_ = env.requests[-1]
    assert (method, path) == ("GET", "/youtube-creators/filter-options")

    assert main(["shopee-creators", "filter-options", "--json"]) == 0
    assert env.requests[-1][1] == "/shopee-creators/filter-options"
    assert main(["instagram-creator", "filter-options", "--json"]) == 0
    assert env.requests[-1][1] == "/instagram-creators/filter-options"


def test_home_lists_creator_search(env, capsys):
    assert main([]) == 0
    out = capsys.readouterr().out
    assert "youtube-creator|instagram-creator|shopee-creator search" in out


# --- MCP ---------------------------------------------------------------------

needs_mcp = pytest.mark.skipif(importlib.util.find_spec("mcp") is None, reason="mcp extra not installed")


def _call(name, arguments):
    import anyio
    from mcp import Client

    from kaloboost.mcp_server import create_server

    async def go():
        async with Client(create_server()) as client:
            return await client.call_tool(name, arguments)

    return anyio.run(go)


def _tools():
    import anyio
    from mcp import Client

    from kaloboost.mcp_server import create_server

    async def go():
        async with Client(create_server()) as client:
            return {t.name: t for t in (await client.list_tools()).tools}

    return anyio.run(go)


@needs_mcp
def test_mcp_tools_registered_read_only_with_schema(env):
    tools = _tools()
    names = {f"{p}_creator_{op}" for p in ("youtube", "instagram", "shopee") for op in ("search", "filter_options")}
    assert names <= set(tools)
    for name in names:
        ann = tools[name].annotations
        assert ann.read_only_hint is True and not ann.destructive_hint, name
    yt = tools["youtube_creator_search"].input_schema
    assert yt["required"] == ["region"]
    assert "region" in tools["shopee_creator_search"].input_schema["required"]
    assert "required" not in tools["instagram_creator_search"].input_schema
    props = yt["properties"]
    assert "file" not in props and "json" not in props and "shop" not in props
    assert props["contact"]["type"] == "array"
    assert props["limit"]["maximum"] == 200
    ratio = props["follower_gender_ratio_max"]["anyOf"][0]
    assert ratio["type"] == "number" and ratio["maximum"] == 100
    assert set(props["sort"]["anyOf"][0]["enum"]) >= {"FOLLOWER_COUNT", "UNIQUE_VIEWER_COUNT"}


@needs_mcp
def test_mcp_search_maps_arguments_to_body(env):
    env.responses["/youtube-creators:search"] = search_page([YT_CREATOR], cursor="c2", total=5)
    result = _call("youtube_creator_search", {
        "region": "US", "contact": ["EMAIL"], "follower_count_min": 1000, "engagement_rate_min": 2,
        "follower_gender": "MALE", "follower_gender_ratio_min": 55.5, "limit": 50,
    })
    assert not result.is_error, result.structured_content
    data = result.structured_content["data"]
    assert data["next_cursor"] == "c2" and data["items"][0]["creator_id"] == "UCabc"
    assert last_body(env, "/youtube-creators:search") == {
        "region": "US", "contact_channels": ["EMAIL"], "follower_count_min": 1000, "engagement_rate_min": 2.0,
        "follower_gender": "MALE", "follower_gender_ratio_min": 55.5, "limit": 50,
    }


@needs_mcp
@pytest.mark.parametrize("name, arguments", [
    ("youtube_creator_search", {"region": "   "}),
    ("shopee_creator_search", {"region": ""}),
])
def test_mcp_blank_region_rejected_without_api_call(env, name, arguments):
    result = _call(name, arguments)
    assert result.is_error
    assert result.structured_content["kind"] == "parameter"
    assert "region is required" in result.structured_content["error"]
    assert env.requests == []


@needs_mcp
def test_mcp_unknown_argument_rejected(env):
    result = _call("instagram_creator_search", {"region": "US"})
    assert result.is_error and env.requests == []


def test_empty_or_unreadable_creator_file_is_usage_error(env, capsys, tmp_path):
    empty = tmp_path / "empty.txt"
    empty.write_text("# nothing here\n\n", encoding="utf-8")
    assert main(["youtube-creator", "search", "--region", "US", "--file", str(empty)]) == 2
    assert "gave no creator_id" in capsys.readouterr().out
    utf16 = tmp_path / "ids16.txt"
    utf16.write_text("UC1\nUC2\n", encoding="utf-16")
    assert main(["youtube-creator", "search", "--region", "US", "--file", str(utf16)]) == 2
    assert "not UTF-8" in capsys.readouterr().out
    assert env.requests == []


def test_filter_options_hint_names_only_supported_flags(env, capsys):
    env.responses["/instagram-creators/filter-options"] = {"data": {"contact_channels": ["EMAIL"]}}
    assert main(["instagram-creator", "filter-options"]) == 0
    out = capsys.readouterr().out
    assert "--contact" in out and "--category" not in out and "--region" not in out
    env.responses["/shopee-creators/filter-options"] = {"data": {"regions": []}}
    assert main(["shopee-creator", "filter-options"]) == 0
    out = capsys.readouterr().out
    assert "--category" in out and "--region" in out and "--contact" not in out


@needs_mcp
def test_mcp_infinite_percentage_is_parameter_error(env):
    from kaloboost.mcp_server import TOOLS
    from kaloboost.errors import UsageError
    from kaloboost.commands.creator_search import instagram_body

    with pytest.raises(UsageError, match="finite"):
        instagram_body({"engagement_rate_min": float("inf")})
    assert "instagram_creator_search" in TOOLS


@needs_mcp
@pytest.mark.parametrize("arguments", [{"creator": []}, {"contact": []}, {"hashtag": []}])
def test_mcp_explicit_empty_list_rejected(env, arguments):
    result = _call("instagram_creator_search", arguments)
    assert result.is_error and result.structured_content["kind"] == "parameter"
    assert env.requests == []


@needs_mcp
def test_mcp_engagement_maximum_in_schema(env):
    props = _tools()["instagram_creator_search"].input_schema["properties"]
    assert props["engagement_rate_max"]["anyOf"][0]["maximum"] == 21474836.47
    assert props["creator"]["minItems"] == 1

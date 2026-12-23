import base64
import datetime
import json

from conftest import err, page

from kaloboost import api as api_mod
from kaloboost.cli import main
from kaloboost.commands import common
from kaloboost.commands.order import merge_orders


def run(capsys, *argv):
    code = main(list(argv))
    return code, capsys.readouterr().out


# --- setup & usage -------------------------------------------------------------

def test_home_without_key(capsys, monkeypatch, tmp_path):
    monkeypatch.delenv("KALODATA_API_KEY", raising=False)
    monkeypatch.setenv("KALODATA_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("KALOBOOST_NO_UPDATE_CHECK", "1")
    code, out = run(capsys)
    assert code == 0
    assert "commands[" in out
    assert "auth: not configured" in out
    assert "open-center/account" in out


def test_key_is_read_from_shared_kalodata_config(capsys, monkeypatch, tmp_path, mock_server):
    monkeypatch.delenv("KALODATA_API_KEY", raising=False)
    monkeypatch.setenv("KALODATA_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("KALOBOOST_NO_UPDATE_CHECK", "1")
    monkeypatch.setenv("KALOBOOST_BASE_URL", f"http://127.0.0.1:{mock_server.server_address[1]}")
    (tmp_path / "config.toml").write_text('api_key = "from-kalo"\nregion = "GB"\n')
    code, _ = run(capsys, "capabilities")
    assert code == 0
    assert mock_server.requests[0][3]["secret-key"] == "from-kalo"


def test_config_set_keeps_kalo_keys(capsys, env, tmp_path):
    path = tmp_path / "cfg" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text('api_key = "k"\nregion = "GB"\n')
    code, _ = run(capsys, "config", "set", "--shop", "shop_1", "--env", "test")
    assert code == 0
    text = path.read_text()
    assert 'region = "GB"' in text and 'api_key = "k"' in text
    assert 'boost_shop = "shop_1"' in text
    assert "testopen.kaloboost.com" in text


def test_unknown_flag_exits_2(capsys, env):
    code, out = run(capsys, "sample", "list", "--shop", "s", "--stat", "x")
    assert code == 2
    assert out.startswith("error: unknown flag --stat")
    assert "--since" in out


def test_shop_required(capsys, env):
    code, out = run(capsys, "sample", "list")
    assert code == 2
    assert "--shop is required" in out
    assert "boost shops" in out
    assert env.requests == []


def test_default_shop_from_config(capsys, env, monkeypatch):
    monkeypatch.setenv("KALOBOOST_SHOP", "shop_cfg")
    run(capsys, "sample")  # bare noun runs `sample list`
    assert env.requests[0][2]["shop_id"] == "shop_cfg"


# --- time windows ----------------------------------------------------------------

def test_parse_when_forms():
    now = datetime.datetime(2026, 10, 8, 12, 30, 15, 999, tzinfo=datetime.timezone.utc)
    assert common.parse_when("7d", now=now) == "2026-10-01T12:30:15Z"
    assert common.parse_when("24h", now=now) == "2026-10-07T12:30:15Z"
    assert common.parse_when("2026-09-01") == "2026-09-01T00:00:00Z"
    assert common.parse_when("2026-09-01T08:00:00+08:00") == "2026-09-01T00:00:00Z"


def test_order_window_over_90_days_is_rejected(capsys, env):
    code, out = run(capsys, "order", "list", "--shop", "s", "--from", "2026-01-01", "--to", "2026-06-01")
    assert code == 2
    assert "longer than 90 days" in out
    assert env.requests == []


# --- happy paths -----------------------------------------------------------------

def test_shops_table_and_headers(capsys, env):
    env.responses["/shops"] = page(
        [{"shop_id": "806", "shop_name": "Demo, Shop", "shop_region": "US", "time_zone": None,
          "capabilities": ["OUTREACH", "SAMPLE"]}]
    )
    code, out = run(capsys, "shops")
    assert code == 0
    assert "shops[1]{shop_id,shop_name,region,time_zone,capabilities}:" in out
    assert '"806","Demo, Shop",US,null,OUTREACH|SAMPLE' in out
    method, path, query, headers, _ = env.requests[0]
    assert (method, path) == ("GET", "/shops")
    assert headers["secret-key"] == "test-key"
    assert headers["source-type"] == "SKILL"
    assert headers["user-agent"].startswith("boost/")  # Cloudflare blocks urllib's default UA
    assert query["limit"] == "50"


def test_more_hint_resends_shop_and_since(capsys, env):
    env.responses["/outreach-tasks"] = page([{"outreach_task_id": "t1", "status": "RUNNING"}], cursor="CUR1")
    code, out = run(capsys, "outreach", "list", "--shop", "s1", "--since", "2026-09-01")
    assert code == 0
    assert "More: `boost outreach list --shop s1 --since 2026-09-01T00:00:00Z --cursor CUR1`" in out
    assert env.requests[0][2]["updated_from"] == "2026-09-01T00:00:00Z"


def test_all_follows_cursor_resending_filters(capsys, env):
    env.responses["/outreach-tasks"] = [
        page([{"outreach_task_id": "t1"}], cursor="C1"),
        page([{"outreach_task_id": "t2"}], cursor=None),
    ]
    code, out = run(capsys, "outreach", "list", "--shop", "s1", "--since", "2026-09-01", "--all")
    assert code == 0
    assert "outreach_tasks[2]" in out
    second = env.requests[1][2]
    assert second["cursor"] == "C1"
    assert second["shop_id"] == "s1" and second["updated_from"] == "2026-09-01T00:00:00Z"
    assert "More:" not in out


def test_collab_empty_page_with_cursor_keeps_paging_and_dedupes(capsys, env):
    env.responses["/collaborations"] = [
        page([{"outreach_cooperate_id": "1", "cooperate_status": "NOT_COOPERATED", "updated_at": "2026-09-01T00:00:00Z"}], cursor="A"),
        page([], cursor="B"),
        page([{"outreach_cooperate_id": "1", "cooperate_status": "COOPERATED", "updated_at": "2026-09-02T00:00:00Z"}], cursor=None),
    ]
    code, out = run(capsys, "collab", "list", "--shop", "s", "--all")
    assert code == 0
    assert len(env.requests) == 3
    assert "collaborations[1]" in out
    assert "COOPERATED" in out and "NOT_COOPERATED" not in out
    assert "1 duplicate rows merged" in out


def test_samples_stop_on_empty_page(capsys, env):
    env.responses["/samples"] = [
        page([{"sample_request_id": "s1", "curr_status": "SHIPPED", "fulfillment": {"video_count": 2}}], cursor="X"),
        page([], cursor="Y"),
    ]
    code, out = run(capsys, "sample", "list", "--shop", "s", "--all")
    assert code == 0
    assert len(env.requests) == 2
    assert "samples[1]" in out
    assert "SHIPPED 1" in out


def test_sample_get_reports_merged_id(capsys, env):
    env.responses["/samples/old_id"] = {"data": {"sample_request_id": "new_id", "curr_status": "COMPLETED"}}
    code, out = run(capsys, "sample", "get", "old_id", "--shop", "s")
    assert code == 0
    assert "old_id was merged into new_id" in out


def test_orders_merge_items_across_pages():
    rows = [
        {"channel_order_id": "o1", "items": [{"channel_sku_id": "a"}]},
        {"channel_order_id": "o1", "items": [{"channel_sku_id": "b"}]},
        {"channel_order_id": "o2", "items": [{"channel_sku_id": "c"}]},
    ]
    merged = merge_orders(rows)
    assert [o["channel_order_id"] for o in merged] == ["o1", "o2"]
    assert [i["channel_sku_id"] for i in merged[0]["items"]] == ["a", "b"]
    assert len(rows[0]["items"]) == 1  # input untouched


def test_order_list_totals(capsys, env):
    item = {
        "channel_product_id": "p", "quantity": 2,
        "price": {"amount": "38", "currency": "USD"},
        "creator": {"username": "lind"},
        "content": {"type": "VIDEO", "channel_content_id": "755"},
        "commission": {"rate": "0.08", "estimated": {"paid": {"amount": "3.04", "currency": "USD"}}},
        "settlement_status": "TO_SETTLE", "fully_returned": False,
    }
    env.responses["/affiliate-orders"] = page([{"channel_order_id": "o1", "created_at": "2026-09-20T08:15:30Z", "items": [item]}])
    code, out = run(capsys, "order", "list", "--shop", "s", "--from", "2026-09-01", "--to", "2026-09-29")
    assert code == 0
    assert "1 orders, 1 SKU lines · GMV 76 USD · est. commission 3.04 USD" in out
    q = env.requests[0][2]
    assert q["created_from"] == "2026-09-01T00:00:00Z" and q["created_to"] == "2026-09-29T00:00:00Z"


def test_creator_resolve_builds_items(capsys, env):
    env.responses["/creator-identities/resolve"] = {"data": {"results": [
        {"external_request_id": "@demo", "status": "MATCHED", "match_basis": "EXACT_HANDLE_FALLBACK",
         "creator": {"creator_oecuid": "cr_1", "handle": "demo", "gmv_range": "$1K-$10K"}},
        {"external_request_id": "7491234567890123456", "status": "NOT_FOUND", "match_basis": "NONE"},
    ]}}
    code, out = run(capsys, "creator", "resolve", "@demo", "7491234567890123456", "--region", "gb")
    assert code == 0
    items = env.requests[0][4]["items"]
    assert items[0] == {"external_request_id": "@demo", "shop_region": "GB", "handle": "@demo"}
    assert items[1]["creator_user_id"] == "7491234567890123456"
    assert "cr_1" in out
    assert "NOT_FOUND only searched region GB" in out


def test_creator_get_rejects_handles(capsys, env):
    code, out = run(capsys, "creator", "get", "@demo")
    assert code == 2
    assert "creator resolve" in out


def test_events_poll_hint_and_has_more(capsys, env):
    env.responses["/events"] = [
        page([{"event_id": "e1", "type": "sample.updated", "data": {"curr_status": "SHIPPED"}}], cursor="E1", has_more=True),
        page([], cursor="E2", has_more=False),
    ]
    code, out = run(capsys, "event", "list", "--shop", "s", "--types", "sample.updated", "--all")
    assert code == 0
    assert len(env.requests) == 2
    assert "SHIPPED" in out
    assert "boost event list --cursor E2" in out
    assert env.requests[0][2]["types"] == "sample.updated"


def test_event_cursor_alone_is_enough(capsys, env):
    run(capsys, "event", "list", "--cursor", "E9")
    q = env.requests[0][2]
    assert q["cursor"] == "E9" and "shop_id" not in q


def test_json_output(capsys, env):
    env.responses["/capabilities"] = {"data": {"capabilities": {"sample": "PILOT"}}}
    code, out = run(capsys, "capabilities", "--json")
    assert code == 0
    assert json.loads(out) == {"capabilities": {"sample": "PILOT"}}


# --- errors ----------------------------------------------------------------------

def test_invalid_key(capsys, env):
    env.responses["/shops"] = err(401, "INVALID_API_KEY")
    code, out = run(capsys, "shops")
    assert code == 1
    assert out.startswith("error: INVALID_API_KEY")
    assert "request_id req_test" in out
    assert "boost config set --key" in out
    assert len(env.requests) == 1  # auth failures are not retried


def test_gateway_flat_error(capsys, env):
    # shape observed from open.kaloboost.com when secret-key is missing/invalid
    env.responses["/capabilities"] = (401, {"code": "INVALID_API_KEY", "message": "invalid secret-key", "request_id": "9347d259"})
    code, out = run(capsys, "capabilities")
    assert code == 1
    assert out.startswith("error: INVALID_API_KEY: invalid secret-key (request_id 9347d259)")
    assert "boost config set --key" in out


def test_shop_not_bound_hint(capsys, env):
    env.responses["/samples"] = err(403, "SHOP_NOT_AUTHORIZED", "shop_id", "SHOP_NOT_CURRENTLY_BOUND")
    code, out = run(capsys, "sample", "list", "--shop", "nope")
    assert code == 1
    assert "[shop_id/SHOP_NOT_CURRENTLY_BOUND]" in out
    assert "boost shops" in out


def test_capability_unavailable_not_retried(capsys, env):
    env.responses["/events"] = err(503, "CAPABILITY_UNAVAILABLE", "webhook", "PLANNED")
    code, out = run(capsys, "event", "list", "--shop", "s")
    assert code == 1
    assert len(env.requests) == 1
    assert "boost capabilities" in out


def test_upstream_503_is_retried(capsys, env):
    env.responses["/shops"] = [err(503, "UPSTREAM_UNAVAILABLE"), page([{"shop_id": "1"}])]
    code, out = run(capsys, "shops")
    assert code == 0
    assert len(env.requests) == 2


def test_rate_limit_waits_then_retries(capsys, env):
    limited = (429, {"error": {"code": "RATE_LIMITED", "details": []}}, {"Retry-After": "1"})
    env.responses["/shops"] = [limited, page([{"shop_id": "1"}])]
    code, _ = run(capsys, "shops")
    assert code == 0
    assert len(env.requests) == 2


def test_cursor_invalid_hint(capsys, env):
    env.responses["/samples"] = err(400, "INVALID_ARGUMENT", "cursor", "CURSOR_INVALID")
    code, out = run(capsys, "sample", "list", "--shop", "s", "--cursor", "bad")
    assert code == 1
    assert "Drop --cursor" in out


def test_affiliate_not_authorized(capsys, env):
    env.responses["/affiliate-orders"] = err(422, "CHANNEL_NOT_AVAILABLE", "shop_id", "SHOP_NOT_API_AUTHORIZED")
    code, out = run(capsys, "order", "list", "--shop", "s")
    assert code == 1
    assert "authorize TikTok Shop Open API" in out


def test_gateway_envelope_success_and_failure(capsys, env):
    env.responses["/capabilities"] = {"success": True, "data": {"data": {"capabilities": {
        "outreach": "PILOT", "content": "AVAILABLE", "chat": "PLANNED"}}, "request_id": "r"}}
    code, out = run(capsys, "capabilities")
    # PILOT and AVAILABLE both mean callable
    assert code == 0 and "outreach,PILOT,true" in out and "content,AVAILABLE,true" in out and "chat,PLANNED,false" in out
    env.responses["/shops"] = (401, {"success": False, "code": "401", "message": "invalid secret-key"})
    code, out = run(capsys, "shops")
    assert code == 1
    assert "invalid secret-key" in out


def test_account_not_eligible_follows_first_failing_item(capsys, env):
    details = [
        {"field": "kaloboost_account", "reason": "OK", "requirement": "..."},
        {"field": "enterprise_subscription", "reason": "REQUIRED", "action": "Upgrade to Enterprise.",
         "url": "https://boost.kalowave.com", "requirement": "..."},
        {"field": "openapi_access", "reason": "NOT_CHECKED", "requirement": "..."},
    ]
    env.responses["/shops"] = err(403, "ACCOUNT_NOT_ELIGIBLE", details=details)
    code, out = run(capsys, "shops")
    assert code == 1
    assert out.startswith("error: ACCOUNT_NOT_ELIGIBLE: boom")
    assert "Blocked at enterprise_subscription: REQUIRED" in out
    assert "Upgrade to Enterprise." in out and "https://boost.kalowave.com" in out



def test_account_not_eligible_for_one_feature_says_what_to_do(capsys, env):
    # single-item shape: the account is fine, one capability is not open to it
    full = {"field": "creator_search", "reason": "PLAN_NOT_INCLUDED", "action": "Check which plans include it.",
            "url": "https://boost.kalowave.com"}
    bare = {"field": "creator_search", "reason": "PLAN_NOT_INCLUDED"}
    for detail in (full, bare):
        env.responses["/youtube-creators:search"] = err(403, "ACCOUNT_NOT_ELIGIBLE", details=[detail])
        code, out = run(capsys, "youtube-creator", "search", "--region", "US")
        assert code == 1, out
        assert "Blocked at creator_search: PLAN_NOT_INCLUDED — the company's current Kaloboost plan does not include" in out
        assert "Kaloboost Enterprise plan" in out
        assert "boost capabilities" in out and "Don't retry" in out
        assert ("Check which plans include it." in out) == ("action" in detail)
        assert ("https://boost.kalowave.com" in out) == ("url" in detail)
        assert "boost jump-link" not in out and "a new key will not help" not in out
    assert len(env.requests) == 2, "a 403 is never retried"

    # legacy outreach subscription path error also mentions Enterprise plan
    env.responses["/outreach-tasks"] = err(403, "CHANNEL_NOT_AVAILABLE",
                                           details=[{"field": "shop_id", "reason": "SUBSCRIPTION_PATH_DENIED"}])
    code, out = run(capsys, "outreach", "list", "--shop", "s1")
    assert code == 1 and "Kaloboost Enterprise plan" in out

    # no shop bound yet: the next step is binding one, with or without the server's action text
    for detail in ({"field": "creator_profile", "reason": "SHOP_BINDING_REQUIRED", "action": "Bind a shop first."},
                   {"field": "creator_profile", "reason": "SHOP_BINDING_REQUIRED"}):
        env.responses["/creators:batchGet"] = err(403, "ACCOUNT_NOT_ELIGIBLE", details=[detail])
        code, out = run(capsys, "creator", "get", "c1", "c2", "--region", "US")
        assert code == 1, out
        assert "Blocked at creator_profile: SHOP_BINDING_REQUIRED — this feature opens once the company has bound" in out
        # an authorization link only when that capability is open; the sign-in link only for the account owner
        assert "`shop_authorization`" in out and "boost shop-auth create --region" in out
        assert "send it only to them in a private chat" in out
        assert "boost shops" in out and "wait a minute" not in out
        assert ("Bind a shop first." in out) == ("action" in detail)


def test_account_not_eligible_unknown_single_reason_keeps_the_generic_line(capsys, env):
    env.responses["/shops"] = err(403, "ACCOUNT_NOT_ELIGIBLE",
                                  details=[{"field": "creator_profile", "reason": "SOMETHING_NEW", "action": "Do X."}])
    code, out = run(capsys, "shops")
    assert code == 1 and "Blocked at creator_profile: SOMETHING_NEW — a new key will not help" in out and "Do X." in out
    env.responses["/shops"] = err(403, "ACCOUNT_NOT_ELIGIBLE", details=[])
    code, out = run(capsys, "shops")
    assert code == 1 and "not eligible for Kaloboost OpenAPI yet" in out


def test_account_not_eligible_disabled_account_gets_no_sign_in_link(capsys, env):
    # the server says signing in again will not help; offering a sign-in link would contradict it
    details = [
        {"field": "kaloboost_account", "reason": "DISABLED", "action": "Signing in again will not help. Contact support.",
         "url": "https://boost.kalowave.com", "requirement": "..."},
        {"field": "enterprise_subscription", "reason": "NOT_CHECKED", "requirement": "..."},
        {"field": "openapi_access", "reason": "NOT_CHECKED", "requirement": "..."},
    ]
    env.responses["/shops"] = err(403, "ACCOUNT_NOT_ELIGIBLE", details=details)
    code, out = run(capsys, "shops")
    assert code == 1
    assert "Blocked at kaloboost_account: DISABLED" in out and "Contact support." in out
    assert "boost jump-link" not in out


def test_capabilities_help_mentions_the_403_for_unavailable(capsys, env):
    env.responses["/capabilities"] = {"data": {"capabilities": {"creator_profile": "UNAVAILABLE"}}, "request_id": "r"}
    code, out = run(capsys, "capabilities")
    assert code == 0 and "creator_profile,UNAVAILABLE,false" in out
    assert "ACCOUNT_NOT_ELIGIBLE" in out and "shop must be bound first" in out
    assert "Kaloboost Enterprise plan" in out

    env.responses["/shops"] = page([{"shop_id": "s1", "shop_name": "Shop", "shop_region": "US", "capabilities": []}])
    code, out = run(capsys, "shops")
    assert code == 0 and "Kaloboost Enterprise plan" in out


def test_account_not_eligible_points_to_jump_link(capsys, env):
    for field in ("kaloboost_account", "enterprise_subscription"):
        details = [{"field": field, "reason": "REQUIRED", "action": "Sign in once.", "url": "https://boost.kalowave.com"}]
        env.responses["/shops"] = err(403, "ACCOUNT_NOT_ELIGIBLE", details=details)
        code, out = run(capsys, "shops")
        assert code == 1 and "boost jump-link" in out, out
        assert "Sign in once." in out and "https://boost.kalowave.com" in out
    details = [{"field": "openapi_access", "reason": "DISABLED", "action": "Contact support."}]
    env.responses["/shops"] = err(403, "ACCOUNT_NOT_ELIGIBLE", details=details)
    code, out = run(capsys, "shops")
    assert code == 1 and "boost jump-link" not in out


def test_jump_link_calls_gateway_path_outside_openapi(capsys, env, monkeypatch):
    # the real base URL ends in /openapi/v1; jump-links lives on the same host under /api/sso/kaloboost
    monkeypatch.setenv("KALOBOOST_BASE_URL", f"http://127.0.0.1:{env.server_address[1]}/openapi/v1")
    data = {"url": "https://open.kaloboost.com/api/sso/kaloboost/jump?jt=abc", "expires_at": "2026-12-18T08:25:00Z"}
    env.responses["/api/sso/kaloboost/jump-links"] = (201, {"data": data, "request_id": "r"})
    code, out = run(capsys, "jump-link")
    assert code == 0, out
    method, path, query, headers, body = env.requests[0]
    assert (method, path, query) == ("POST", "/api/sso/kaloboost/jump-links", {})
    assert headers["secret-key"] == "test-key"
    assert "https://open.kaloboost.com/api/sso/kaloboost/jump?jt=abc" in out
    assert "2026-12-18T08:25:00Z" in out
    assert "bind-shop window" in out and "never to a group chat" in out and "sign out" in out
    # a 403 after binding can't be read as "bound but not paid"
    assert "can't confirm the binding" in out and "bound on the website" not in out
    code, out = run(capsys, "jump-link", "--json")
    assert code == 0 and json.loads(out) == data


def test_jump_link_errors(capsys, env):
    env.responses["/api/sso/kaloboost/jump-links"] = (
        401, {"code": "INVALID_API_KEY", "message": "api key not bound to credit user", "request_id": "r"})
    code, out = run(capsys, "jump-link")
    assert code == 1 and "INVALID_API_KEY" in out and "api key not bound to credit user" in out
    env.responses["/api/sso/kaloboost/jump-links"] = (
        429, {"code": "RATE_LIMITED", "message": "at most 20 links per hour, retry later", "request_id": "r"},
        {"Retry-After": "3000"})
    code, out = run(capsys, "jump-link")
    assert code == 1 and "RATE_LIMITED" in out
    assert "20 links per hour" in out and "resend the link" in out and "page through" not in out
    # a long Retry-After is not slept through: one request, then the error
    assert len([r for r in env.requests if r[2] == {} and r[1].endswith("/jump-links")]) == 2


def test_jump_link_is_never_resent_automatically(capsys, env, monkeypatch):
    # a lost answer may already have made a valid login link: no automatic resend on 5xx or timeout
    env.responses["/api/sso/kaloboost/jump-links"] = (
        503, {"code": "UPSTREAM_UNAVAILABLE", "message": "service unavailable", "request_id": "r"})
    code, out = run(capsys, "jump-link")
    assert code == 1 and "UPSTREAM_UNAVAILABLE" in out
    assert len(env.requests) == 1

    calls = []

    def timeout(url, data, headers, timeout, method):
        calls.append(url)
        raise api_mod._Retryable("timed out")

    monkeypatch.setattr(api_mod, "_do_request", timeout)
    code, out = run(capsys, "jump-link")
    assert code == 1 and len(calls) == 1
    assert "run it once more" in out


def test_jump_link_without_url_is_an_error(capsys, env):
    for data in ({}, ["x"], "x", {"url": "https://x", "expires_at": " "}, {"url": None, "expires_at": "t"}):
        env.responses["/api/sso/kaloboost/jump-links"] = (201, {"data": data, "request_id": "r"})
        code, out = run(capsys, "jump-link")
        assert code == 1 and "without a link" in out, data
    code, out = run(capsys, "jump-link", "--json")
    assert code == 1


def test_jump_link_5xx_hint_is_about_this_link(capsys, env):
    env.responses["/api/sso/kaloboost/jump-links"] = (
        503, {"code": "UPSTREAM_UNAVAILABLE", "message": "service unavailable", "request_id": "r"},
        {"Retry-After": "60"})
    code, out = run(capsys, "jump-link")
    assert code == 1 and "run it once more" in out and "TikTok" not in out and "shop" not in out.lower()


def test_jump_link_listed_on_home_screen(capsys, env):
    code, out = run(capsys)
    assert code == 0 and "boost jump-link" in out

# --- writes ----------------------------------------------------------------------

DM = ("outreach", "create", "111", "222", "--shop", "s", "--operator", "a@b.com", "--template", "T1")


def test_outreach_create_without_yes_sends_nothing(capsys, env):
    code, out = run(capsys, *DM)
    assert code == 0
    assert env.requests == []
    assert out.startswith("dry_run:")
    assert "recipients[2]{creator_oecuid}" in out
    ext = next(ln.split(": ")[1] for ln in out.splitlines() if "external_task_id" in ln)
    assert f"--external-id {ext} --yes" in out


def test_outreach_create_sends_with_external_id_as_key(capsys, env):
    env.responses["/outreach-tasks"] = (202, {"data": {"outreach_task_id": "t9", "status": "QUEUED", "total_count": 2}})
    code, out = run(capsys, *DM, "--external-id", "ext-1", "--yes")
    assert code == 0
    method, path, _, headers, body = env.requests[0]
    assert (method, path) == ("POST", "/outreach-tasks")
    assert headers["idempotency-key"] == "ext-1"
    assert headers["content-type"].startswith("application/json")
    assert body == {
        "external_task_id": "ext-1", "shop_id": "s", "operator_account": "a@b.com",
        "outreach_method": "TIKTOK_DM", "template_id": "T1",
        "recipients": [{"creator_oecuid": "111"}, {"creator_oecuid": "222"}],
    }
    assert "boost outreach recipients t9 --shop s" in out


def test_outreach_create_invitation_body(capsys, env, tmp_path):
    env.responses["/outreach-tasks"] = (202, {"data": {"outreach_task_id": "t1", "total_count": 1}})
    f = tmp_path / "c.txt"
    f.write_text("# creators\n111\n\n222\n")
    code, out = run(
        capsys, "outreach", "create", "--file", str(f), "--shop", "s", "--operator", "a@b.com",
        "--method", "TIKTOK_TARGET_COLLABORATION", "--template", "C1", "--product-template", "P1",
        "--expire", "2026-12-31T00:00:00Z", "--products", "p1,p2", "--at", "2026-11-20", "--yes",
    )
    assert code == 0
    body = env.requests[0][4]
    assert body["invitation"] == {"product_template_id": "P1", "expire_at": "2026-12-31T00:00:00Z"}
    assert body["schedule"] == {"not_before": "2026-11-20T00:00:00Z"}
    assert [r["creator_oecuid"] for r in body["recipients"]] == ["111", "222"]
    assert all(r["channel_product_ids"] == ["p1", "p2"] for r in body["recipients"])
    assert "1 creator(s) dropped: already invited" in out


def test_outreach_create_validates_locally(capsys, env):
    code, out = run(capsys, *DM, "--expire", "7d")
    assert code == 2 and "only apply to --method TIKTOK_TARGET_COLLABORATION" in out
    code, out = run(capsys, "outreach", "create", "1", "--shop", "s", "--operator", "a@b.com",
                    "--method", "TIKTOK_TARGET_COLLABORATION", "--template", "C1")
    assert code == 2 and "needs --product-template" in out
    code, out = run(capsys, "outreach", "create", "1", "--shop", "s")
    assert code == 2 and "inline content, or --template" in out
    code, out = run(capsys, "outreach", "create", "1", "--shop", "s", "--template", "T", "--text", "hi")
    assert code == 2 and "exclusive" in out
    code, out = run(capsys, "outreach", "create", *[str(i) for i in range(10001)], "--shop", "s", "--template", "T")
    assert code == 2 and "at most 10000 creators" in out
    assert env.requests == []


def test_outreach_create_operator_defaults_to_own_account(capsys, env):
    env.responses["/outreach-tasks"] = (202, {"data": {"outreach_task_id": "t1", "total_count": 1}})
    code, out = run(capsys, "outreach", "create", "111", "--shop", "s", "--template", "T1", "--yes")
    assert code == 0
    assert "operator_account" not in env.requests[0][4]
    assert "--operator" not in out


def test_outreach_create_inline_dm(capsys, env):
    env.responses["/outreach-tasks"] = (202, {"data": {"outreach_task_id": "t1", "total_count": 1}})
    code, _ = run(
        capsys, "outreach", "create", "111", "--shop", "s", "--text", "Hi ${handle}!", "--text", "More",
        "--image", "img_1", "--card", "p1", "--external-id", "e1", "--yes",
    )
    assert code == 0
    body = env.requests[0][4]
    assert "template_id" not in body and "invitation" not in body
    assert body["content"] == {"dm": {"segments": [
        {"type": "TEXT", "text": "Hi ${handle}!"}, {"type": "TEXT", "text": "More"},
        {"type": "IMAGE", "image_id": "img_1"}, {"type": "PRODUCT", "product_id": "p1"},
    ]}}


def test_outreach_create_inline_invitation(capsys, env):
    env.responses["/outreach-tasks"] = (202, {"data": {"outreach_task_id": "t1", "total_count": 1}})
    code, out = run(
        capsys, "outreach", "create", "111", "--shop", "s", "--method", "TIKTOK_TARGET_COLLABORATION",
        "--invite-name", "Zupet bottle", "--invite-message", "Hi ${handle}! Free sample?",
        "--contact", "whatsapp:812345678:th", "--contact", "EMAIL:hi@shop.co", "--sample-review", "AUTO",
        "--sync-dm", "Hi ${handle}, sent!", "--sync-dedup", "DAYS_30",
        "--products", "p1,p2:0.2", "--commission", "0.15", "--at", "2026-11-20", "--yes",
    )
    assert code == 0, out
    body = env.requests[0][4]
    assert body["invitation"] == {"expire_at": "2026-11-27T00:00:00Z"}
    assert body["content"] == {
        "invitation": {
            "invite_name": "Zupet bottle", "invite_message": "Hi ${handle}! Free sample?",
            "sample_review_type": "AUTO",
            "contacts": [{"type": "WHATSAPP", "value": "812345678", "country_code": "TH"},
                         {"type": "EMAIL", "value": "hi@shop.co"}],
            "sync_dm": {"dedup_type": "DAYS_30", "segments": [
                {"type": "TEXT", "text": "Hi ${handle}, sent!"}, {"type": "INVITE_CARD"}]},
        },
        "products": [{"product_id": "p1", "commission_rate": "0.15"}, {"product_id": "p2", "commission_rate": "0.2"}],
    }
    assert "channel_product_ids" not in body["recipients"][0]


def test_outreach_create_content_json(capsys, env):
    env.responses["/outreach-tasks"] = (202, {"data": {"outreach_task_id": "t1"}})
    content = {"dm": {"segments": [{"type": "TEXT", "text": "x"}]}}
    code, _ = run(capsys, "outreach", "create", "1", "--shop", "s", "--content", json.dumps(content), "--yes")
    assert code == 0 and env.requests[0][4]["content"] == content
    code, out = run(capsys, "outreach", "create", "1", "--shop", "s", "--content", "{}", "--text", "x")
    assert code == 2 and "replaces the content flags" in out


def test_outreach_inline_content_is_checked_locally(capsys, env):
    base = ("outreach", "create", "1", "--shop", "s")
    inv = (*base, "--method", "TIKTOK_TARGET_COLLABORATION", "--invite-name", "N", "--invite-message", "M",
           "--products", "p1")
    for argv, expect in [
        ((*base, "--text", "Hi {creator}!"), "unsupported placeholder {creator}"),
        ((*base, "--text", "Hi @${handle}"), "drop the @"),
        ((*base, "--text", "Hi {{name}}"), "unsupported placeholder {{name}}"),
        ((*base, "--image", "img"), "at least one --text"),
        ((*base, "--text", "x", "--invite-name", "N"), "only apply to --method TIKTOK_TARGET_COLLABORATION"),
        ((*inv, "--contact", "WHATSAPP:1"), "no commission for product p1"),
        ((*inv, "--contact", "WHATSAPP:1", "--commission", "15%"), "not a ratio"),
        ((*inv, "--contact", "WHATSAPP:1", "--commission", "15"), "0.01-0.80"),
        ((*inv, "--commission", "0.1"), "needs --contact"),
        ((*inv, "--commission", "0.1", "--contact", "WHATSAPP:REPLACE_WITH_MERCHANT_WHATSAPP_NUMBER"), "placeholder"),
        ((*inv, "--commission", "0.1", "--contact", "SMS:1"), "invalid --contact"),
        ((*inv, "--commission", "0.1", "--contact", "WHATSAPP:1", "--text", "x"), "build a DM"),
        ((*base, "--method", "TIKTOK_TARGET_COLLABORATION", "--invite-name", "Hi ${handle}",
          "--invite-message", "M", "--contact", "WHATSAPP:1", "--products", "p1:0.1"), "invite name can't hold"),
    ]:
        code, out = run(capsys, *argv)
        assert code == 2 and expect in out, (argv, out)
    assert env.requests == []


def test_outreach_inline_rejection_hints(capsys, env):
    env.responses["/outreach-tasks"] = err(422, "TEMPLATE_NOT_APPROVED", "content.invitation.contacts[0].type", "CONTACT_INVALID")
    code, out = run(capsys, "outreach", "create", "1", "--shop", "s", "--text", "x", "--yes")
    assert code == 1 and "never make one up" in out and len(env.requests) == 1
    env.responses["/outreach-tasks"] = err(503, "CAPABILITY_UNAVAILABLE", "content", "NOT_IMPLEMENTED")
    code, out = run(capsys, "outreach", "create", "1", "--shop", "s", "--text", "x", "--yes")
    assert code == 1 and "use --template here" in out


def test_captcha_503_is_not_retried(capsys, env):
    env.responses["/outreach-tasks"] = (503, {"error": {"code": "UPSTREAM_UNAVAILABLE", "message": "m"}}, {"Retry-After": "300"})
    env.requests.clear()
    code, out = run(capsys, "outreach", "create", "1", "--shop", "s", "--text", "x", "--external-id", "e", "--yes")
    assert code == 1 and len(env.requests) == 1
    assert "wait at least 300s" in out and "--external-id e" in out


def test_outreach_products(capsys, env, monkeypatch):
    slept = []
    monkeypatch.setattr("kaloboost.commands.common.time.sleep", slept.append)
    env.responses["/outreach-products"] = [
        page([{"product_id": "p1", "title": "Bottle", "price": {"min_format": "$1", "max_format": "$2"},
               "selectable": True}], cursor="C"),
        page([{"product_id": "p1", "selectable": True},
              {"product_id": "p2", "selectable": False, "unselectable_reason": "OUT_OF_STOCK"}]),
    ]
    code, out = run(capsys, "outreach", "products", "--shop", "s", "--method", "TIKTOK_TARGET_COLLABORATION",
                    "--keyword", "bot", "--all")
    assert code == 0
    assert "products[2]" in out and "OUT_OF_STOCK" in out and "--products <product_id>" in out
    q = env.requests[0][2]
    assert q == {"shop_id": "s", "outreach_method": "TIKTOK_TARGET_COLLABORATION", "keyword": "bot", "limit": "20"}
    assert slept == [1.0]


def test_outreach_upload_image(capsys, env, tmp_path):
    img = tmp_path / "bottle.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 10)
    env.responses["/outreach-images"] = {"data": {"image_id": "img_abc", "width": 1, "height": 1}}
    code, out = run(capsys, "outreach", "upload-image", str(img), "--shop", "s")
    assert code == 0 and "--image img_abc" in out
    method, path, _, headers, body = env.requests[0]
    assert (method, path) == ("POST", "/outreach-images") and "idempotency-key" not in headers
    assert body["file_name"] == "bottle.png"
    assert base64.b64decode(body["file_base64"]) == img.read_bytes()
    bad = tmp_path / "notes.txt"
    bad.write_text("secret")
    code, out = run(capsys, "outreach", "upload-image", str(bad), "--shop", "s")
    assert code == 2 and "not a JPG or PNG" in out and len(env.requests) == 1


def test_outreach_create_template(capsys, env):
    argv = ("outreach", "create-template", "--shop", "s", "--name", "Bottle", "--products", "p1", "--commission", "0.15")
    code, out = run(capsys, *argv)
    assert code == 0 and env.requests == [] and out.startswith("dry_run:")
    assert "idempotency_key" not in out
    env.responses["/outreach-templates"] = {"data": {"template_id": "tpl1", "template_type": "INVITE_PRODUCT"}}
    code, out = run(capsys, *argv, "--yes")
    assert code == 0 and "--product-template tpl1" in out
    _, path, _, headers, body = env.requests[0]
    assert path == "/outreach-templates" and "idempotency-key" not in headers
    assert body == {"shop_id": "s", "template_name": "Bottle",
                    "products": [{"product_id": "p1", "commission_rate": "0.15"}]}
    code, out = run(capsys, "outreach", "create-template", "--shop", "s", "--name", "X", "--text", "a",
                    "--products", "p1")
    assert code == 2 and "exactly one of" in out


def test_outreach_create_template_is_not_retried(capsys, env):
    env.responses["/outreach-templates"] = err(503, "UPSTREAM_UNAVAILABLE")
    code, out = run(capsys, "outreach", "create-template", "--shop", "s", "--name", "DM1", "--text", "hi", "--yes")
    assert code == 1 and len(env.requests) == 1
    assert "look for 'DM1'" in out


def test_outreach_create_503_keeps_key_and_hints_retry(capsys, env):
    env.responses["/outreach-tasks"] = err(503, "UPSTREAM_UNAVAILABLE")
    code, out = run(capsys, *DM, "--external-id", "ext-7", "--yes")
    assert code == 1
    assert len(env.requests) == 3
    assert {r[3]["idempotency-key"] for r in env.requests} == {"ext-7"}
    assert "--external-id ext-7" in out


def test_outreach_create_conflict_hints(capsys, env):
    env.responses["/outreach-tasks"] = err(409, "IDEMPOTENCY_CONFLICT", "external_task_id", "EXTERNAL_ID_IN_USE")
    code, out = run(capsys, *DM, "--yes")
    assert code == 1
    assert "already created a task" in out


def test_outreach_create_waits_for_in_progress(capsys, env, monkeypatch):
    slept = []
    monkeypatch.setattr("kaloboost.commands.outreach.time.sleep", slept.append)
    env.responses["/outreach-tasks"] = [
        err(409, "IDEMPOTENCY_CONFLICT", "Idempotency-Key", "IN_PROGRESS"),
        (202, {"data": {"outreach_task_id": "t5", "total_count": 1}}),
    ]
    code, out = run(capsys, *DM, "--external-id", "ext-9", "--yes")
    assert code == 0 and "t5" in out
    assert [r[3]["idempotency-key"] for r in env.requests] == ["ext-9", "ext-9"]
    assert slept == [20.0]


def test_outreach_recipients_explain_creator_failures(capsys, env):
    env.responses["/outreach-tasks/t1/recipients"] = page([
        {"creator_oecuid": "1", "send_status": "SEND_FAILED", "error_code": "TARGET_INVITATION_UNAVAILABLE_CREATOR"},
    ])
    code, out = run(capsys, "outreach", "recipients", "t1", "--shop", "s")
    assert code == 0 and "ask the user for other creators" in out


def test_outreach_cancel(capsys, env):
    env.responses["/outreach-tasks/t1:cancel"] = (202, {"data": {"outreach_task_id": "t1", "status": "CANCELED"}})
    code, out = run(capsys, "outreach", "cancel", "t1", "--shop", "s", "--operator", "+86 138",
                    "--idempotency-key", "k1", "--yes")
    assert code == 0
    method, path, query, headers, body = env.requests[0]
    assert (method, path, body) == ("POST", "/outreach-tasks/t1:cancel", None)
    assert query == {"shop_id": "s", "operator_account": "+86 138"}
    assert headers["idempotency-key"] == "k1"
    assert "CANCELED" in out


def test_webhook_create_shows_secret_once(capsys, env, monkeypatch):
    monkeypatch.setenv("KALOBOOST_SHOP", "s_cfg")
    env.responses["/webhook-endpoints"] = {"data": {"endpoint_id": "whe_1", "status": "ACTIVE", "secret": "whsec_x"}}
    code, out = run(capsys, "webhook", "create", "--url", "https://h.example.com/k", "--yes")
    assert code == 0
    body = env.requests[0][4]
    assert body["shop_ids"] == ["s_cfg"]
    assert body["event_types"] == list(common.EVENT_TYPES)
    assert "whsec_x" in out and "shown only this once" in out


def test_webhook_update_is_patch(capsys, env):
    env.responses["/webhook-endpoints/whe_1"] = {"data": {"endpoint_id": "whe_1", "status": "ACTIVE"}}
    code, out = run(capsys, "webhook", "update", "whe_1", "--status", "ACTIVE", "--shop", "a", "--shop", "b,c", "--yes")
    assert code == 0
    method, path, _, _, body = env.requests[0]
    assert (method, path) == ("PATCH", "/webhook-endpoints/whe_1")
    assert body == {"shop_ids": ["a", "b", "c"], "status": "ACTIVE"}
    assert "webhook replay whe_1" in out


def test_webhook_replay_and_list(capsys, env):
    env.responses["/webhook-endpoints/whe_1:replay"] = (202, {"data": {"replay_id": "whr_1"}})
    code, out = run(capsys, "webhook", "replay", "whe_1", "--from", "2026-10-01", "--to", "2026-10-02",
                    "--types", "sample.updated", "--yes")
    assert code == 0
    assert env.requests[0][4] == {"occurred_from": "2026-10-01T00:00:00Z", "occurred_to": "2026-10-02T00:00:00Z",
                                  "event_types": ["sample.updated"]}
    env.responses["/webhook-endpoints"] = {"data": [{"endpoint_id": "whe_1", "status": "PAUSED", "paused_reason": "AUTO_4XX",
                                                     "event_types": ["sample.updated"], "shop_ids": ["s"]}]}
    code, out = run(capsys, "webhook")
    assert code == 0
    assert "whe_1,PAUSED,AUTO_4XX" in out
    assert "--status ACTIVE" in out


# --- other new reads -------------------------------------------------------------

def test_resolve_job_flow(capsys, env):
    env.responses["/identity-resolution-jobs"] = {"data": {"job_id": "irj_1", "status": "QUEUED", "total_count": 2}}
    code, out = run(capsys, "resolve-job", "create", "@a", "7491234567890123456", "--region", "GB")
    assert code == 0
    _, _, _, headers, body = env.requests[0]
    assert headers["idempotency-key"]
    assert body["items"][1] == {"external_request_id": "7491234567890123456", "shop_region": "GB",
                                "creator_user_id": "7491234567890123456"}
    assert "boost resolve-job get irj_1" in out
    env.responses["/identity-resolution-jobs/irj_1/results"] = page(
        [{"external_request_id": "@a", "status": "MATCHED", "creator": {"creator_oecuid": "c1"}}]
    )
    code, out = run(capsys, "resolve-job", "results", "irj_1")
    assert code == 0
    assert "MATCHED 1" in out and "c1" in out


def test_creator_resolve_over_100_points_to_job(capsys, env):
    code, out = run(capsys, "creator", "resolve", *[f"@c{i}" for i in range(101)])
    assert code == 2
    assert "resolve-job create" in out


def test_content_list_filters_and_more_hint(capsys, env):
    env.responses["/creator-content"] = page(
        [{"content_id": "cnt_1", "content_type": "VIDEO", "metrics": {"watch_cnt": 10, "direct_gmv_amount": "1.5",
                                                                     "currency_code": "USD"}}], cursor="C1")
    code, out = run(capsys, "content", "--shop", "s", "--creator", "cr", "--published-from", "2026-09-01")
    assert code == 0
    q = env.requests[0][2]
    assert q["creator_oecuid"] == "cr" and q["published_time_from"] == "2026-09-01T00:00:00Z"
    assert "1.5 USD" in out
    assert "boost content list --shop s --creator cr --published-from 2026-09-01T00:00:00Z --cursor C1" in out


def test_attribution_not_implemented(capsys, env):
    env.responses["/affiliate-attributions"] = err(503, "CAPABILITY_UNAVAILABLE", "affiliate_attribution", "NOT_IMPLEMENTED")
    code, out = run(capsys, "attribution", "list", "--shop", "s")
    assert code == 1
    assert len(env.requests) == 1
    assert "not live on the server yet" in out


def test_creator_changes(capsys, env):
    env.responses["/creator-changes"] = page([{"creator_oecuid": "c1", "resource_version": 3,
                                               "change_mask": ["identity.handle", "metrics.follower_count"],
                                               "creator": {"identity": {"handle": "new"}}}])
    code, out = run(capsys, "creator", "changes", "--region", "us", "--since", "2026-10-01")
    assert code == 0
    assert env.requests[0][2]["shop_region"] == "US"
    assert "identity.handle metrics.follower_count" in out


# --- chat ------------------------------------------------------------------------

def test_chat_list_caps_limit_and_repeats_filters(capsys, env):
    env.responses["/chat/conversations"] = page(
        [{"conversation_id": "c1", "username": "amy", "unread_count": 2, "creator_im_id": "im1"}], cursor="n2",
    )
    code, out = run(capsys, "chat", "--shop", "s", "--status", "UNREAD", "--limit", "50")
    assert code == 0
    assert env.requests[0][2] == {"shop_id": "s", "conversation_status": "UNREAD", "limit": "50"}
    assert "boost chat list --shop s --status UNREAD --limit 50 --cursor n2" in out
    code, out = run(capsys, "chat", "list", "--shop", "s", "--limit", "51")
    assert code == 2 and "--limit must be 1-50" in out


def test_chat_messages_render_text_and_cards(capsys, env):
    env.responses["/chat/conversations/c%2F1/messages"] = page([
        {"message_id": "m1", "sender_role": "CREATOR", "msg_type": "TEXT", "content": {"content": "Hi!"},
         "created_at": "2026-10-22T00:00:00Z"},
        {"message_id": "m2", "sender_role": "MERCHANT", "msg_type": "PRODUCT_CARD", "content": {"product_id": "9"}},
        {"message_id": "m3", "sender_role": "UNKNOWN", "msg_type": "SYSTEM", "content": None, "content_raw": "raw"},
    ])
    code, out = run(capsys, "chat", "messages", "c/1", "--shop", "s", "--limit", "30")
    assert code == 2 and "1-20" in out
    code, out = run(capsys, "chat", "messages", "c/1", "--shop", "s")
    assert code == 0
    assert env.requests[-1][1] == "/chat/conversations/c%2F1/messages"
    assert "Hi!" in out and "[product] 9" in out and "raw" in out


def test_chat_send_is_dry_run_until_yes(capsys, env):
    code, out = run(capsys, "chat", "send", "c1", "--shop", "s", "--text", "Hello")
    assert code == 0 and "dry_run" in out and env.requests == []
    code, _ = run(capsys, "chat", "send", "c1", "--shop", "s", "--text", "Hello", "--idempotency-key", "k1", "--yes")
    assert code == 0
    method, path, _, headers, body = env.requests[0]
    assert (method, path) == ("POST", "/chat/conversations/c1/messages")
    assert headers["idempotency-key"] == "k1"
    assert body == {"shop_id": "s", "msg_type": "TEXT", "content": {"content": "Hello"}}


def test_confirm_hints_shell_quote_keys_with_spaces(capsys, env):
    """A key containing whitespace must be shell-quoted in the confirm hint, so re-running
    the hint verbatim cannot split the key into extra positional arguments (issue #16)."""
    # chat send
    code, out = run(capsys, "chat", "send", "c1", "--shop", "s", "--text", "Hello",
                    "--idempotency-key", "autumn batch")
    assert code == 0 and "--idempotency-key 'autumn batch' --yes" in out
    # outreach create (external-id variant)
    code, out = run(capsys, *DM, "--external-id", "ext 1")
    assert code == 0 and "--external-id 'ext 1' --yes" in out
    # sample review
    code, out = run(capsys, "sample", "review", "sr1", "--shop", "s", "--decision", "APPROVE",
                    "--idempotency-key", "key with space")
    assert code == 0 and "--idempotency-key 'key with space' --yes" in out


def _sent(capsys, env, *flags):
    code, out = run(capsys, "chat", "send", "c1", "--shop", "s", *flags, "--json")
    assert code == 0, out
    return json.loads(out)["dry_run"]["body"]


def test_chat_send_picks_msg_type_from_flags(capsys, env):
    assert _sent(capsys, env, "--image", "https://x/a.png", "--width", "8", "--height", "6") == {
        "shop_id": "s", "msg_type": "IMAGE", "content": {"url": "https://x/a.png", "width": 8, "height": 6}}
    assert _sent(capsys, env, "--product", "11")["msg_type"] == "PRODUCT_CARD"
    body = _sent(capsys, env, "--text", "Look", "--product", "11,12", "--title", "Picks")
    assert body["msg_type"] == "CRM_TEXT_WITH_PRODUCTS_CARD"
    assert body["content"] == {"product_ids": "11,12", "content": "Look", "title": "Picks"}
    body = _sent(capsys, env, "--text", "See", "--image", "https://x/a.png")
    assert body["content"] == {"image_url": "https://x/a.png", "content": "See"}
    assert _sent(capsys, env, "--collab", "77")["content"] == {"target_collaboration_id": "77"}
    assert _sent(capsys, env, "--sample", "88", "--operator", "a@b.com") == {
        "shop_id": "s", "msg_type": "FREE_SAMPLE_CARD", "content": {"apply_id": "88"}, "operator_account": "a@b.com"}
    assert env.requests == []


def test_chat_send_validates_locally(capsys, env):
    cases = [
        ((), "nothing to send"),
        (("--image", "u"), "--width and --height"),
        (("--text", "x" * 2001), "at most 2000"),
        (("--text", "x" * 501, "--product", "1"), "at most 500"),
        (("--text", "x", "--product", "1,2,3,4,5,6"), "1-5 products"),
        (("--product", "1,2"), "one --product"),
        (("--product", "abc"), "must be TikTok product ids"),
        (("--collab", "1", "--text", "x"), "card of its own"),
        (("--text", "x", "--title", "t"), "--title only"),
        (("--text", "x", "--image", "u", "--product", "1"), "not both"),
    ]
    for flags, msg in cases:
        code, out = run(capsys, "chat", "send", "c1", "--shop", "s", *flags)
        assert code == 2 and msg in out, (flags, out)
    assert env.requests == []


def test_chat_send_outcome_unknown_is_not_retried(capsys, env):
    env.responses["/chat/conversations/c1/messages"] = err(
        503, "UPSTREAM_UNAVAILABLE", "submission", "OUTCOME_UNKNOWN")
    code, out = run(capsys, "chat", "send", "c1", "--shop", "s", "--text", "Hi", "--yes")
    assert code == 1
    assert len(env.requests) == 1
    assert "may already have been sent" in out
    assert "retry the identical command" not in out
    assert "retry shortly" not in out


def test_chat_send_not_submitted_exhausted_keeps_verdict(capsys, env):
    env.responses["/chat/conversations/c1/messages"] = err(
        503, "UPSTREAM_UNAVAILABLE", "submission", "NOT_SUBMITTED")
    code, out = run(capsys, "chat", "send", "c1", "--shop", "s", "--text", "Hi", "--idempotency-key", "k", "--yes")
    assert code == 1
    assert len(env.requests) == 3
    assert "Not sent to TikTok" in out
    assert "may have been sent" not in out and "unreachable" not in out


def test_chat_send_not_submitted_is_retried_with_same_key(capsys, env):
    env.responses["/chat/conversations/c1/messages"] = [
        err(503, "UPSTREAM_UNAVAILABLE", "submission", "NOT_SUBMITTED"),
        {"data": {"accepted": True, "conversation_id": "c1", "msg_type": "TEXT", "message_id": None}},
    ]
    code, out = run(capsys, "chat", "send", "c1", "--shop", "s", "--text", "Hi", "--yes")
    assert code == 0 and "accepted" in out
    keys = {r[3]["idempotency-key"] for r in env.requests}
    assert len(env.requests) == 2 and len(keys) == 1


def test_chat_open_and_read(capsys, env):
    env.responses["/chat/conversations"] = {"data": {"conversation_id": "c9", "is_new": True}}
    code, out = run(capsys, "chat", "open", "oec1", "--shop", "s")
    assert code == 0 and "boost chat messages c9" in out
    assert env.requests[0][4] == {"shop_id": "s", "creator_oecuid": "oec1"}
    assert env.requests[0][3]["idempotency-key"]
    env.responses["/chat/conversations:markRead"] = {"data": {"failed_conversation_ids": ["c2"]}}
    code, out = run(capsys, "chat", "read", "c1", "c2", "--shop", "s")
    assert code == 0 and "marked_read: 1 of 2" in out and "failed[1]: c2" in out
    assert env.requests[1][4] == {"shop_id": "s", "conversation_ids": ["c1", "c2"]}
    code, out = run(capsys, "chat", "read", "c1", "c1", "--shop", "s")
    assert code == 2


def test_chat_status(capsys, env):
    env.responses["/chat/conversations/c1/status"] = {"data": {"conversation_id": "c1", "action": "ARCHIVED"}}
    code, _ = run(capsys, "chat", "status", "c1", "--shop", "s", "--action", "ARCHIVED")
    assert code == 0
    assert env.requests[0][4] == {"shop_id": "s", "action": "ARCHIVED"}
    code, out = run(capsys, "chat", "status", "c1", "--shop", "s")
    assert code == 2 and "--action is required" in out


def test_chat_upload_image_is_multipart(capsys, env, tmp_path):
    img = tmp_path / "a.webp"
    img.write_bytes(b"RIFF\x00\x00\x00\x00WEBPVP8 data")
    env.responses["/chat/images"] = {"data": {"url": "https://img/x.webp", "width": 10, "height": 20}}
    code, out = run(capsys, "chat", "upload-image", str(img), "--shop", "s", "--operator", "a@b.com")
    assert code == 0
    assert "--image 'https://img/x.webp' --width 10 --height 20" in out
    _, path, _, headers, body = env.requests[0]
    assert path == "/chat/images"
    assert headers["content-type"].startswith("multipart/form-data; boundary=")
    assert headers["idempotency-key"]
    assert b'name="shop_id"\r\n\r\ns\r\n' in body
    assert b'name="operator_account"\r\n\r\na@b.com\r\n' in body
    assert b'filename="a.webp"\r\nContent-Type: image/webp\r\n\r\nRIFF' in body
    bad = tmp_path / "a.txt"
    bad.write_text("nope")
    code, out = run(capsys, "chat", "upload-image", str(bad), "--shop", "s")
    assert code == 2 and "not a JPG, PNG, GIF or WebP" in out


def test_event_list_explains_chat_events(capsys, env):
    env.responses["/events"] = page([{
        "event_id": "e1", "type": "chat.message.created", "resource_id": "opaque",
        "data": {"conversation_id": "c1", "sender_role": "CREATOR", "msg_type": "TEXT"},
    }])
    code, out = run(capsys, "event", "list", "--shop", "s", "--types", "chat.message.created")
    assert code == 0
    assert "CREATOR TEXT in c1" in out
    assert "boost chat messages" in out


# --- sample review ------------------------------------------------------------

def test_sample_review_is_dry_run_until_yes(capsys, env):
    code, out = run(capsys, "sample", "review", "sr1", "--shop", "s", "--decision", "APPROVE")
    assert code == 0 and out.startswith("dry_run:") and env.requests == []
    key = next(l.split(": ", 1)[1] for l in out.splitlines() if l.strip().startswith("idempotency_key:"))
    assert f"--idempotency-key {key} --yes" in out
    env.responses["/samples/sr1/review"] = {"data": {
        "review_id": "rv1", "sample_request_id": "sr1", "shop_id": "s", "decision": "APPROVE",
        "replayed": False, "platform": {"observed": True, "status": "AWAITING_SHIPMENT",
                                        "curr_status": "READY_TO_SHIP", "channel_main_order_id": "o1"},
    }}
    code, out = run(capsys, "sample", "review", "sr1", "--shop", "s", "--decision", "APPROVE",
                    "--idempotency-key", "k1", "--yes")
    assert code == 0, out
    method, path, query, headers, body = env.requests[0]
    assert (method, path, query, body) == ("POST", "/samples/sr1/review", {"shop_id": "s"}, {"decision": "APPROVE"})
    assert headers["idempotency-key"] == "k1"
    assert "READY_TO_SHIP" in out and "Keep channel_main_order_id" in out


def test_sample_review_reject_needs_reason(capsys, env):
    code, out = run(capsys, "sample", "review", "sr1", "--shop", "s", "--decision", "REJECT", "--yes")
    assert code == 2 and "--reject-reason" in out and env.requests == []
    code, _ = run(capsys, "sample", "review", "sr1", "--shop", "s", "--decision", "APPROVE",
                  "--reject-reason", "OTHER", "--yes")
    assert code == 2 and env.requests == []
    code, _ = run(capsys, "sample", "review", "sr1", "--shop", "s", "--yes")
    assert code == 2 and env.requests == []
    code, _ = run(capsys, "sample", "review", "sr1", "--shop", "s", "--decision", "REJECT",
                  "--reject-reason", "too expensive", "--yes")
    assert code == 2 and env.requests == []
    code, out = run(capsys, "sample", "review", "sr1", "--shop", "s", "--decision", "REJECT",
                    "--reject-reason", "OUT_OF_STOCK", "--json")
    assert json.loads(out)["dry_run"]["body"] == {"decision": "REJECT", "reject_reason": "OUT_OF_STOCK"}


def test_sample_review_unobserved_is_not_failure(capsys, env):
    env.responses["/samples/sr1/review"] = {"data": {"sample_request_id": "sr1", "decision": "REJECT",
                                                     "replayed": True, "platform": {"observed": False}}}
    code, out = run(capsys, "sample", "review", "sr1", "--shop", "s", "--decision", "REJECT",
                    "--reject-reason", "NOT_MATCH", "--yes")
    assert code == 0
    assert "not a failure" in out and "replayed=true" in out


def test_sample_review_503_keeps_key(capsys, env):
    env.responses["/samples/sr1/review"] = err(503, "UPSTREAM_UNAVAILABLE")
    code, out = run(capsys, "sample", "review", "sr1", "--shop", "s", "--decision", "APPROVE",
                    "--idempotency-key", "k9", "--yes")
    assert code == 1
    assert {r[3]["idempotency-key"] for r in env.requests} == {"k9"}
    assert "--idempotency-key k9" in out


def test_sample_review_not_reviewable_hints(capsys, env):
    env.responses["/samples/sr1/review"] = err(409, "SAMPLE_NOT_REVIEWABLE", details=[
        {"field": "sample_request_id", "reason": "NOT_PENDING"},
        {"field": "platform_status", "reason": "REJECT_CANCELLED"},
    ])
    code, out = run(capsys, "sample", "review", "sr1", "--shop", "s", "--decision", "APPROVE", "--yes")
    assert code == 1 and "now REJECT_CANCELLED" in out and len(env.requests) == 1
    env.responses["/samples/sr1/review"] = err(409, "SAMPLE_NOT_REVIEWABLE", "sample_request_id", "NOT_PENDING")
    code, out = run(capsys, "sample", "review", "sr1", "--shop", "s", "--decision", "APPROVE", "--yes")
    assert code == 1 and "may already be in effect" in out
    env.responses["/samples/sr1/review"] = err(422, "CHANNEL_NOT_AVAILABLE", "sample_request_id", "AGENCY_APPLICATION")
    code, out = run(capsys, "sample", "review", "sr1", "--shop", "s", "--decision", "APPROVE", "--yes")
    assert code == 1 and "Seller Center" in out


def test_sample_review_no_effect_says_check_then_retry_once(capsys, env):
    env.responses["/samples/sr1/review"] = err(422, "PLATFORM_REJECTED", "channel_code", "NO_EFFECT")
    code, out = run(capsys, "sample", "review", "sr1", "--shop", "s", "--decision", "APPROVE", "--yes")
    assert code == 1 and "ONCE with a NEW idempotency key" in out and "changes nothing on TikTok" in out
    assert "can't confirm it sooner" in out and "may have taken effect" not in out
    env.responses["/samples/sr1/review"] = err(422, "CHANNEL_NOT_AVAILABLE", "shop_id", "SCOPE_MISSING")
    code, out = run(capsys, "sample", "review", "sr1", "--shop", "s", "--decision", "APPROVE", "--yes")
    assert code == 1 and "sample-management permission in TikTok" in out
    assert "re-authorize" not in out and "boost shop-auth create --shop s" in out


def test_creator_batch_get_shows_level(capsys, env):
    env.responses["/creators:batchGet"] = {"data": {"results": [
        {"creator_oecuid": "c1", "status": "FOUND", "creator": {
            "creator_oecuid": "c1", "identity": {"handle": "demo"},
            "profile": {"nickname": "Demo", "creator_level": 3}, "metrics": {}}},
    ]}}
    code, out = run(capsys, "creator", "get", "c1", "c2", "--region", "JP")
    assert code == 0, out
    assert "level" in out.splitlines()[0] and ",3," in out


# --- shop orders / returns / authorization links (WP-23) -------------------------

SHOP_ORDER = {
    "channel_order_id": "587377468873737737", "status": "AWAITING_SHIPMENT",
    "created_at": "2026-11-20T08:00:00Z",
    "deadlines": {"ship_sla_at": "2026-11-22T08:00:00Z"},
    "payment": {"sub_total": {"amount": "90", "currency": "IDR"}, "total_amount": {"amount": "100", "currency": "IDR"}},
    "tracking_number": "JX123",
    "line_items": [{"channel_line_item_id": "l1"}, {"channel_line_item_id": "l2"}],
}

SHOP_RETURN = {
    "channel_return_id": "r1", "channel_order_id": "587377468873737737", "type": "RETURN_AND_REFUND",
    "status": "BUYER_SHIPPED_ITEM", "created_at": "2026-11-21T00:00:00Z",
    "seller_actions": [{"action": "SELLER_RESPOND_RECEIVE_PACKAGE", "deadline": "2026-11-24T00:00:00Z"}],
    "refund": {"total": {"amount": "100", "currency": "IDR"}},
}


def test_shop_commands_resolve_past_shop_alias():
    from kaloboost.cli import _resolve

    assert _resolve(["shop-auth", "create"])[0].path == "shop-auth create"
    assert _resolve(["shop-auth", "--shop", "1"])[0].path == "shop-auth create"
    assert _resolve(["shop"])[0].path == "shops"
    assert _resolve(["shop-orders"])[0].path == "shop-order list"
    assert _resolve(["shop-returns", "list"])[0].path == "shop-return list"
    assert _resolve(["orders"])[0].path == "order list"


def test_shop_order_list_query_table_and_more_hint(capsys, env):
    env.responses["/shop-orders"] = page([SHOP_ORDER], cursor="C1")
    code, out = run(capsys, "shop-order", "list", "--shop", "s", "--from", "2026-11-01", "--to", "2026-11-25",
                    "--status", "awaiting_shipment", "--buyer-cancel-requested", "--sort", "asc")
    assert code == 0, out
    method, path, query, _, _ = env.requests[0]
    assert (method, path) == ("GET", "/shop-orders")
    assert query == {
        "shop_id": "s", "created_from": "2026-11-01T00:00:00Z", "created_to": "2026-11-25T00:00:00Z",
        "status": "AWAITING_SHIPMENT", "buyer_cancel_requested": "true", "sort": "asc", "limit": "50",
    }
    assert "shop_orders[1]{channel_order_id,status,created_at,ship_by,lines,buyer_paid,tracking_number}:" in out
    assert '"587377468873737737",AWAITING_SHIPMENT,"2026-11-20T08:00:00Z","2026-11-22T08:00:00Z",2,100 IDR,JX123' in out
    assert ("More: `boost shop-order list --shop s --from 2026-11-01T00:00:00Z --to 2026-11-25T00:00:00Z "
            "--status AWAITING_SHIPMENT --sort asc --buyer-cancel-requested --cursor C1`") in out


def test_shop_order_list_updated_window_and_default(capsys, env):
    code, _ = run(capsys, "shop-order", "list", "--shop", "s", "--updated-from", "2026-11-20", "--updated-to", "2026-11-21")
    assert code == 0
    q = env.requests[0][2]
    assert (q["updated_from"], q["updated_to"]) == ("2026-11-20T00:00:00Z", "2026-11-21T00:00:00Z")
    assert "created_from" not in q and "status" not in q and "sort" not in q and "buyer_cancel_requested" not in q
    code, _ = run(capsys, "shop-order", "list", "--shop", "s")
    assert code == 0
    q = env.requests[1][2]
    a = datetime.datetime.fromisoformat(q["created_from"].replace("Z", "+00:00"))
    b = datetime.datetime.fromisoformat(q["created_to"].replace("Z", "+00:00"))
    assert b - a == datetime.timedelta(days=30) and "updated_from" not in q


def test_shop_order_list_validates_locally(capsys, env):
    for argv in (
        ["--from", "7d", "--updated-from", "1d"],                # both time groups
        ["--from", "2026-01-01", "--to", "2026-06-01"],          # over 90 days
        ["--updated-from", "2026-11-02", "--updated-to", "2026-11-01"],
        ["--status", "AWAITING_SHIPMENT,DELIVERED"],             # TikTok takes one status
        ["--status", ""], ["--status", " "],
        ["--sort", "up"],
    ):
        code, out = run(capsys, "shop-order", "list", "--shop", "s", *argv)
        assert code == 2, (argv, out)
    assert env.requests == []


def test_shop_order_list_json(capsys, env):
    env.responses["/shop-orders"] = page([SHOP_ORDER], cursor="C2")
    code, out = run(capsys, "shop-orders", "--shop", "s", "--json")
    assert code == 0
    assert json.loads(out) == {"data": [SHOP_ORDER], "next_cursor": "C2"}


def test_shop_return_list_query_and_table(capsys, env):
    env.responses["/shop-returns"] = page([SHOP_RETURN])
    code, out = run(capsys, "shop-return", "list", "--shop", "s", "--order", "587377468873737737",
                    "--status", "buyer_shipped_item, AWAITING_BUYER_SHIP", "--type", "REFUND,return_and_refund")
    assert code == 0, out
    method, path, query, _, _ = env.requests[0]
    assert (method, path) == ("GET", "/shop-returns")
    assert query == {
        "shop_id": "s", "channel_order_id": "587377468873737737", "status": "BUYER_SHIPPED_ITEM,AWAITING_BUYER_SHIP",
        "type": "REFUND,RETURN_AND_REFUND", "limit": "20",
    }  # --order alone needs no time window
    assert "shop_returns[1]{channel_return_id,channel_order_id,type,status,created_at,seller_todo,refund_total}:" in out
    assert "SELLER_RESPOND_RECEIVE_PACKAGE by 2026-11-24T00:00:00Z" in out and "100 IDR" in out


def test_shop_return_list_window_rules(capsys, env):
    code, _ = run(capsys, "shop-return", "list", "--shop", "s")
    assert code == 0
    q = env.requests[0][2]
    assert "created_from" in q and "created_to" in q and "channel_order_id" not in q
    code, _ = run(capsys, "shop-return", "list", "--shop", "s", "--order", "1", "--updated-from", "7d", "--sort", "desc")
    assert code == 0
    q = env.requests[1][2]
    assert "updated_from" in q and "updated_to" in q and q["sort"] == "desc" and q["channel_order_id"] == "1"


def test_shop_return_list_validates_locally(capsys, env):
    for argv in (
        ["--limit", "9"], ["--limit", "51"], ["--type", "REFUND,,EXCHANGE"], ["--type", ""],
        ["--status", "BUYER_SHIPPED_ITEM, "], ["--order", "12a"], ["--from", "2026-01-01", "--to", "2026-06-01"],
    ):
        code, out = run(capsys, "shop-return", "list", "--shop", "s", *argv)
        assert code == 2, (argv, out)
    assert env.requests == []


def test_shop_auth_create_needs_region_or_shop(capsys, env, monkeypatch):
    monkeypatch.setenv("KALOBOOST_SHOP", "806")  # the default shop must not turn into a re-authorization
    code, out = run(capsys, "shop-auth", "create")
    assert code == 2 and "--region" in out and "--shop" in out
    code, _ = run(capsys, "shop-auth", "create", "--region", "XX")
    assert code == 2
    assert env.requests == []


def test_shop_auth_create_for_bound_shop(capsys, env):
    env.responses["/shop-authorization-links"] = {"data": {
        "authorization_url": "https://services.tiktokshop.com/open/authorize?service_id=1&state=p1",
        "shop_region": "ID", "expires_at": "2026-11-25T14:00:00Z"}, "request_id": "r"}
    code, out = run(capsys, "shop-auth", "create", "--shop", "806")
    assert code == 0, out
    method, path, query, headers, body = env.requests[0]
    assert (method, path, query, body) == ("POST", "/shop-authorization-links", {}, {"shop_id": "806"})
    assert "idempotency-key" not in headers
    assert "https://services.tiktokshop.com/open/authorize?service_id=1&state=p1" in out
    assert "2026-11-25T14:00:00Z" in out
    assert "shop owner" in out and "once" in out and "one link per shop" in out
    assert "rerun the command that failed" in out


def test_shop_auth_create_new_shop_and_json(capsys, env):
    data = {"authorization_url": "https://x/authorize", "shop_region": "ID", "expires_at": "2026-11-25T14:00:00Z"}
    env.responses["/shop-authorization-links"] = {"data": data}
    code, out = run(capsys, "shop-auth", "create", "--region", "id")
    assert code == 0, out
    assert env.requests[0][4] == {"shop_region": "ID"}
    assert "boost shops" in out
    code, out = run(capsys, "shop-auth", "create", "--region", "ID", "--json")
    assert code == 0 and json.loads(out) == data


def test_reauthorize_hints(capsys, env):
    env.responses["/shop-orders"] = err(422, "CHANNEL_NOT_AVAILABLE", "shop_id", "SCOPE_MISSING")
    code, out = run(capsys, "shop-order", "list", "--shop", "s")
    assert code == 1 and "re-authorize" in out and "boost shop-auth create --shop" in out
    env.responses["/shop-orders"] = err(422, "CHANNEL_NOT_AVAILABLE", "shop_id", "SHOP_NOT_API_AUTHORIZED")
    code, out = run(capsys, "shop-order", "list", "--shop", "s")
    assert code == 1 and "authorize TikTok Shop Open API" in out and "boost shop-auth create --shop" in out
    env.responses["/shop-authorization-links"] = err(422, "CHANNEL_NOT_AVAILABLE", "company_id", "SHOP_QUOTA_EXCEEDED")
    code, out = run(capsys, "shop-auth", "create", "--region", "ID")
    assert code == 1 and "shop limit" in out and "--shop" in out
    env.responses["/shop-authorization-links"] = err(422, "CHANNEL_NOT_AVAILABLE", "shop_region", "REGION_NOT_SUPPORTED")
    code, out = run(capsys, "shop-auth", "create", "--region", "GB")
    assert code == 1 and "Kaloboost web console" in out


def test_home_lists_shop_order_commands(capsys, env):
    code, out = run(capsys)
    assert code == 0
    for c in ("boost shop-order list", "boost shop-return list", "boost shop-auth create"):
        assert c in out


def test_unknown_status_and_type_go_to_server(capsys, env):
    env.responses["/shop-orders"] = err(400, "INVALID_ARGUMENT", "status", "UNSUPPORTED")
    code, out = run(capsys, "shop-order", "list", "--shop", "s", "--status", "shipped")
    assert code == 1 and env.requests[0][2]["status"] == "SHIPPED"
    assert "[status/UNSUPPORTED]" in out and "Unsupported status value; see SKILL.md" in out
    env.responses["/shop-returns"] = err(400, "INVALID_ARGUMENT", "type", "UNSUPPORTED")
    code, out = run(capsys, "shop-return", "list", "--shop", "s", "--order", "1",
                    "--status", "NEW_STATUS, NEW_STATUS", "--type", "SWAP,REFUND")
    assert code == 1
    q = env.requests[1][2]
    assert (q["status"], q["type"]) == ("NEW_STATUS", "SWAP,REFUND")
    assert "Unsupported type value; see SKILL.md" in out


# --- coupons / promotions / product diagnoses (WP-24) --------------------------

SHOP_COUPON = {
    "channel_coupon_id": "7312345678901234567", "title": "Flash 10", "status": "ONGOING",
    "display_type": "REGULAR", "claim_start_time": "2026-11-01T00:00:00Z", "claim_end_time": "2026-11-30T00:00:00Z",
    "redemption": {"type": "ABSOLUTE", "start_time": "2026-11-01T00:00:00Z", "end_time": "2026-12-01T00:00:00Z"},
    "discount": {"type": "PERCENTAGE", "percentage": "10"},
    "usage_stats": {"claimed_count": 20, "redeemed_count": 7},
}

SHOP_COUPON_RELATIVE = dict(SHOP_COUPON, redemption={"type": "RELATIVE", "relative_days": 7})

SHOP_PROMOTION = {
    "channel_promotion_id": "900000000000000211", "title": "11.11", "type": "FLASHSALE", "status": "ONGOING",
    "begin_time": "2026-11-10T00:00:00Z", "end_time": "2026-11-12T00:00:00Z",
    "products": [{"channel_product_id": "p1"}, {"channel_product_id": "p2"}],
}

PRODUCT_DIAGNOSIS = {
    "channel_product_id": "1737463459808511821", "listing_quality": None,
    "diagnoses": [
        {"field": "IMAGE", "issues": [{"code": "I1"}, {"code": "I2"}]},
        {"field": "TITLE", "issues": [{"code": "T1"}]},
    ],
}


def test_coupon_promotion_resolve_and_aliases():
    from kaloboost.cli import _resolve

    assert _resolve(["coupon", "list"])[0].path == "coupon list"
    assert _resolve(["coupons"])[0].path == "coupon list"
    assert _resolve(["coupon"])[0].path == "coupon list"
    assert _resolve(["promotions", "get", "x"])[0].path == "promotion get"
    assert _resolve(["product", "diagnose"])[0].path == "product diagnose"


def test_coupon_list_query_and_table(capsys, env):
    env.responses["/shop-coupons"] = page([SHOP_COUPON], cursor="C1")
    code, out = run(capsys, "coupon", "list", "--shop", "s", "--status", "ongoing, NOT_START",
                    "--display-type", "regular", "--title", "flash")
    assert code == 0, out
    method, path, query, _, _ = env.requests[0]
    assert (method, path) == ("GET", "/shop-coupons")
    assert query == {"shop_id": "s", "status": "ONGOING,NOT_START", "display_type": "REGULAR",
                     "title": "flash", "limit": "50"}
    assert "coupons[1]{channel_coupon_id,title,status,claim_end,redeem_by,discount,usage}:" in out
    assert '"7312345678901234567",Flash 10,ONGOING,"2026-11-30T00:00:00Z","2026-12-01T00:00:00Z",PERCENTAGE 10,20/7' in out
    assert "--cursor C1`" in out


def test_coupon_list_relative_redemption_hint(capsys, env):
    env.responses["/shop-coupons"] = page([SHOP_COUPON_RELATIVE])
    code, out = run(capsys, "coupon", "list", "--shop", "s")
    assert code == 0
    assert "RELATIVE 7d" in out  # no absolute end_time exists for RELATIVE redemptions


def test_coupon_list_validates_locally(capsys, env):
    for argv in (["--status", ""], ["--status", "ONGOING,"]):
        code, out = run(capsys, "coupon", "list", "--shop", "s", *argv)
        assert code == 2, (argv, out)
    assert env.requests == []


def test_coupon_get(capsys, env):
    env.responses["/shop-coupons/7312345678901234567"] = {"data": SHOP_COUPON, "request_id": "r"}
    code, out = run(capsys, "coupon", "get", "7312345678901234567", "--shop", "s")
    assert code == 0, out
    method, path, query, _, _ = env.requests[0]
    assert (method, path) == ("GET", "/shop-coupons/7312345678901234567")
    assert query == {"shop_id": "s"}
    code, out = run(capsys, "coupon", "get", "a%2Fb", "--shop", "s")
    assert code == 2  # path-injection charset rejected locally
    code, out = run(capsys, "coupon", "get", "--shop", "s")
    assert code == 2


def test_promotion_list_query_and_table(capsys, env):
    env.responses["/shop-promotions"] = page([SHOP_PROMOTION])
    code, out = run(capsys, "promotion", "list", "--shop", "s", "--status", "ongoing", "--type", "flashsale")
    assert code == 0, out
    method, path, query, _, _ = env.requests[0]
    assert (method, path) == ("GET", "/shop-promotions")
    assert query == {"shop_id": "s", "status": "ONGOING", "type": "FLASHSALE", "limit": "50"}
    assert "promotions[1]{channel_promotion_id,title,type,status,begin_time,end_time,products}:" in out
    assert '"900000000000000211","11.11",FLASHSALE,ONGOING' in out and out.count("\n") > 0
    code, out = run(capsys, "promotion", "list", "--shop", "s", "--status", "ONGOING,EXPIRED")
    assert code == 2  # single-valued per the contract


def test_promotion_get(capsys, env):
    env.responses["/shop-promotions/900000000000000211"] = {"data": SHOP_PROMOTION, "request_id": "r"}
    code, out = run(capsys, "promotion", "get", "900000000000000211", "--shop", "s", "--json")
    assert code == 0
    assert json.loads(out)["channel_promotion_id"] == "900000000000000211"


def test_product_diagnose(capsys, env):
    env.responses["/product-diagnoses"] = {"data": [PRODUCT_DIAGNOSIS], "request_id": "r"}
    code, out = run(capsys, "product", "diagnose", "--shop", "s",
                    "--products", "1737463459808511821,1729999999999999999")
    assert code == 0, out
    method, path, query, _, _ = env.requests[0]
    assert (method, path) == ("GET", "/product-diagnoses")
    assert query == {"shop_id": "s", "product_ids": "1737463459808511821,1729999999999999999"}
    assert "product_diagnoses[1]{channel_product_id,listing_quality,issues,image_issues}:" in out
    assert '"1737463459808511821",-,3,2' in out  # listing_quality null -> '-', 3 issues of which 2 image
    assert "1 missing = do not exist or not in this shop" in out


def test_product_diagnose_validates_locally(capsys, env):
    code, out = run(capsys, "product", "diagnose", "--shop", "s", "--products", "a%2F")
    assert code == 2
    many = ",".join("1737000000000000%02d" % i for i in range(201))
    code, out = run(capsys, "product", "diagnose", "--shop", "s", "--products", many)
    assert code == 2
    assert env.requests == []


# --- product detail ------------------------------------------------------------

PRODUCT_DETAIL = {
    "channel_product_id": "1732052184829694361", "title": "Glow Serum 30ml",
    "description": "<p>Brightening serum</p>", "status": "ACTIVATE",
    "category_chains": [
        {"id": "600001", "parent_id": "0", "name": "Beauty & Personal Care", "is_leaf": False},
        {"id": "601450", "parent_id": "600001", "name": "Skincare", "is_leaf": True},
    ],
    "main_images": [{"url": "https://p16.example/img.jpg?x-expires=1", "width": 800, "height": 800}],
    "package_weight": {"value": "0.25", "unit": "KILOGRAM"},
    "package_dimensions": {"length": "10", "width": "5", "height": "3", "unit": "CENTIMETER"},
    "product_attributes": [{"id": "100392", "name": "Skin Type", "values": [
        {"id": "1", "name": "Oily"}, {"id": "2", "name": "Dry"}]}],
    "is_cod_allowed": True,
    "skus": [
        {"channel_sku_id": "1729000000000000001", "seller_sku": "GS-30-A",
         "price": {"sale_price": "19.90", "currency": "USD"},
         "inventory": [{"warehouse_id": "w1", "quantity": 120}, {"warehouse_id": "w2", "quantity": 53}],
         "sales_attributes": [{"id": "100000", "name": "Color", "value_id": "7", "value_name": "Rose"}]},
        {"channel_sku_id": "1729000000000000002", "seller_sku": None, "price": None,
         "inventory": [], "sales_attributes": []},
    ],
}


def test_product_get_resolves():
    from kaloboost.cli import _resolve

    assert _resolve(["product", "get", "1"])[0].path == "product get"


def test_product_get_request_and_render(capsys, env):
    env.responses["/products/1732052184829694361"] = {"data": PRODUCT_DETAIL, "request_id": "r"}
    code, out = run(capsys, "product", "get", "1732052184829694361", "--shop", "s")
    assert code == 0, out
    method, path, query, _, body = env.requests[0]
    assert (method, path, query, body) == ("GET", "/products/1732052184829694361", {"shop_id": "s"}, None)
    assert "channel_product_id: \"1732052184829694361\"" in out
    assert "status: ACTIVATE" in out
    assert "Beauty & Personal Care > Skincare" in out
    assert "package_weight: 0.25 KILOGRAM" in out and "package_dimensions: 10x5x3 CENTIMETER" in out
    assert "Skin Type: Oily|Dry" in out
    assert "skus[2]{channel_sku_id,seller_sku,price,inventory,warehouses,sales_attributes}:" in out
    assert '"1729000000000000001",GS-30-A,19.90 USD,173,2,Color=Rose' in out  # stock summed over warehouses
    assert '"1729000000000000002",null,null,null,0,null' in out
    assert "status null = not confirmed" in out


def test_product_get_unconfirmed_values_stay_null(capsys, env):
    item = dict(PRODUCT_DETAIL, status=None, package_weight=None, package_dimensions=None, is_cod_allowed=None,
                skus=[], category_chains=[], main_images=[], product_attributes=[], description=None)
    env.responses["/products/p1"] = {"data": item, "request_id": "r"}
    code, out = run(capsys, "product", "get", "p1", "--shop", "s")
    assert code == 0, out
    for line in ("status: null", "package_weight: null", "package_dimensions: null", "is_cod_allowed: null",
                 "category: null", "skus: 0"):
        assert line in out, line
    assert "skus[" not in out  # no SKU table when there are none


def test_product_get_partial_values_are_not_shown_as_known(capsys, env):
    item = dict(PRODUCT_DETAIL,
                package_weight={"value": None, "unit": "KILOGRAM"},
                package_dimensions={"length": "10", "width": "5", "height": None, "unit": "CENTIMETER"},
                product_attributes=[{"id": "100392", "name": None, "values": [{"id": "9", "name": None}]}],
                skus=[{"channel_sku_id": "1729000000000000003", "seller_sku": "X", "price": None,
                       "inventory": [{"warehouse_id": "w1", "quantity": 0}, {"warehouse_id": "w2", "quantity": None}],
                       "sales_attributes": [{"id": "100000", "name": None, "value_id": "7", "value_name": None}]}])
    env.responses["/products/p2"] = {"data": item, "request_id": "r"}
    code, out = run(capsys, "product", "get", "p2", "--shop", "s")
    assert code == 0, out
    assert "None" not in out  # never the literal Python text
    assert "package_weight: null" in out and "package_dimensions: null" in out
    assert "[100392]: [9]" in out  # unnamed attribute falls back to ids
    # one warehouse unknown -> stock unknown (null), not a misleading 0 for 2 warehouses
    assert '"1729000000000000003",X,null,null,2,[100000]=[7]' in out


def test_product_get_json_is_raw(capsys, env):
    env.responses["/products/1732052184829694361"] = {"data": PRODUCT_DETAIL, "request_id": "r"}
    code, out = run(capsys, "product", "get", "1732052184829694361", "--shop", "s", "--json")
    assert code == 0
    assert json.loads(out) == PRODUCT_DETAIL


def test_product_get_validates_locally(capsys, env):
    for argv in (["a%2Fb"], ["x" * 65], []):
        code, out = run(capsys, "product", "get", *argv, "--shop", "s")
        assert code == 2, (argv, out)
    assert env.requests == []


def test_product_get_errors(capsys, env):
    env.responses["/products/p404"] = err(404, "RESOURCE_NOT_FOUND")
    code, out = run(capsys, "product", "get", "p404", "--shop", "s")
    assert code == 1 and "RESOURCE_NOT_FOUND" in out and "Check the id" in out
    assert len(env.requests) == 1  # a 404 is not retried

    env.responses["/products/p422"] = err(422, "CHANNEL_NOT_AVAILABLE", "shop_id", "SHOP_NOT_API_AUTHORIZED")
    code, out = run(capsys, "product", "get", "p422", "--shop", "s")
    assert code == 1 and "SHOP_NOT_API_AUTHORIZED" in out and "boost shop-auth create --shop" in out

    env.responses["/products/p403"] = err(403, "SHOP_NOT_AUTHORIZED", "shop_id", "NOT_BOUND")
    code, out = run(capsys, "product", "get", "p403", "--shop", "s")
    assert code == 1 and "boost shops" in out

    env.responses["/products/p503"] = err(503, "CAPABILITY_UNAVAILABLE", "product_detail", "UNAVAILABLE")
    before = len(env.requests)
    code, out = run(capsys, "product", "get", "p503", "--shop", "s")
    assert code == 1 and "boost capabilities" in out
    assert len(env.requests) == before + 1  # capability errors are not retried


def test_chat_messages_404_says_no_such_conversation_in_this_shop(capsys, env):
    env.responses["/chat/conversations/c9/messages"] = err(404, "RESOURCE_NOT_FOUND")
    code, out = run(capsys, "chat", "messages", "c9", "--shop", "s")
    assert code == 1
    assert "no conversation with that id" in out and "boost chat list --shop s" in out
    assert "recent" not in out


def test_chat_send_explains_message_types_a_shop_cannot_send(capsys, env):
    env.responses["/chat/conversations/c1/messages"] = err(422, "CHANNEL_NOT_AVAILABLE", "msg_type", "MSG_TYPE_NOT_AVAILABLE")
    code, out = run(capsys, "chat", "send", "c1", "--shop", "s", "--sample", "a1", "--yes")
    assert code == 1 and "MSG_TYPE_NOT_AVAILABLE" in out
    assert "send text or another card instead" in out and "shop-auth" not in out
    # a shop that really has no usable authorization still gets the reauthorize hint, on open as well
    rejected = err(422, "CHANNEL_NOT_AVAILABLE", "shop_id", "SHOP_NOT_API_AUTHORIZED")
    env.responses["/chat/conversations"] = rejected
    code, out = run(capsys, "chat", "open", "oec1", "--shop", "s")
    assert code == 1 and "boost shop-auth create --shop" in out


def test_chat_send_collab_card_to_a_creator_outside_the_invitation_explains(capsys, env):
    env.responses["/chat/conversations/c1/messages"] = err(
        400, "INVALID_ARGUMENT", "content.target_collaboration_id", "CREATOR_NOT_IN_COLLABORATION")
    code, out = run(capsys, "chat", "send", "c1", "--shop", "s", "--collab", "7500000000000000001", "--yes")
    assert code == 1 and "CREATOR_NOT_IN_COLLABORATION" in out
    assert "not one of that invitation's creators" in out and "nothing was sent" in out


def test_chat_send_sample_card_of_another_creator_explains(capsys, env):
    env.responses["/chat/conversations/c1/messages"] = err(400, "INVALID_ARGUMENT", "content.apply_id", "SAMPLE_NOT_OF_CREATOR")
    code, out = run(capsys, "chat", "send", "c1", "--shop", "s", "--sample", "a1", "--yes")
    assert code == 1 and "SAMPLE_NOT_OF_CREATOR" in out
    assert "not from the creator of this conversation" in out and "nothing was sent" in out


def test_chat_send_text_card_refused_by_tiktok_says_what_to_do(capsys, env):
    for field, reason, code, status, expect in (
            ("conversation_id", "CREATOR_NOT_REPLIED", "PLATFORM_REJECTED", 422, "wait for the creator"),
            ("shop_id", "MESSAGE_QUOTA_EXCEEDED", "PLATFORM_REJECTED", 422, "try again tomorrow"),
            ("content.content", "CONTENT_RISK", "PLATFORM_REJECTED", 422, "change the content"),
            ("conversation_id", "CREATOR_BLOCKED_SHOP", "PLATFORM_REJECTED", 422, "has blocked the shop"),
            ("content.product_ids", "INVALID_PRODUCT", "INVALID_ARGUMENT", 400, "live in this shop")):
        env.responses["/chat/conversations/c1/messages"] = err(status, code, field, reason)
        rc, out = run(capsys, "chat", "send", "c1", "--shop", "s", "--text", "hi", "--product", "1,2", "--yes")
        assert rc == 1 and reason in out, reason
        assert expect in out and "nothing was sent" in out, reason
    # a reason we don't know keeps the general advice
    env.responses["/chat/conversations/c1/messages"] = err(422, "PLATFORM_REJECTED", "conversation_id", "SOMETHING_NEW")
    rc, out = run(capsys, "chat", "send", "c1", "--shop", "s", "--text", "hi", "--product", "1,2", "--yes")
    assert rc == 1 and "TikTok refused it" in out


def test_chat_upload_image_over_a_shops_smaller_limit_says_how_small(capsys, env, tmp_path):
    pic = tmp_path / "p.png"
    pic.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    env.responses["/chat/images"] = err(400, "INVALID_ARGUMENT", "file", "OUT_OF_RANGE")
    code, out = run(capsys, "chat", "upload-image", str(pic), "--shop", "s")
    assert code == 1 and "5 MB or less" in out
    env.responses["/chat/images"] = err(422, "PLATFORM_REJECTED", "content", "RISK")
    code, out = run(capsys, "chat", "upload-image", str(pic), "--shop", "s")
    assert code == 1 and "5 MB or less" not in out


# --- platform campaigns / open collaboration (WP-24 batch 2) -------------------

CAMPAIGN_GROUP = {
    "channel_campaign_group_id": "7400000000000000001", "title": "12.12 Mega Sale", "type": "NORMAL",
    "status": "ONGOING", "region": "ID", "is_invited": None, "campaign_count": 3,
    "campaign_period": {"start_at": "2026-12-01T00:00:00.000Z", "end_at": "2026-12-13T00:00:00.000Z"},
    "campaigns": [],
}

CAMPAIGN = {
    "channel_campaign_id": "7400000000000000101", "title": "12.12 Product", "type": "PRODUCT", "status": "ACTIVE",
    "is_invited": True, "has_joined": None,
    "registration_period": {"start_at": "2026-11-20T00:00:00.000Z", "end_at": "2026-12-05T00:00:00.000Z"},
    "registration_summary": {"is_eligible": False, "is_registration_available": False,
                             "registration_block_reason": {"code": "INELIGIBLE", "message": "no"}},
}

CAMPAIGN_UNMAPPED = {"channel_campaign_id": "7400000000000000102", "title": "x", "type": "UNMAPPED",
                     "channel_type": "NEW_KIND", "registration_summary": None}

CAMPAIGN_DETAIL = dict(
    CAMPAIGN, region="ID", registration_period={"status": "OPEN", "end_at": "2026-12-05T00:00:00.000Z"},
    registration_availability={"is_available": False, "reasons": [{"code": "INELIGIBLE"}]},
    benefits=[{"type": "TRAFFIC"}], fees=None,
)


def test_campaign_resolve_and_aliases():
    from kaloboost.cli import _resolve

    assert _resolve(["campaign", "groups"])[0].path == "campaign groups"
    assert _resolve(["campaigns"])[0].path == "campaign groups"
    assert _resolve(["campaigns", "--shop", "s"])[0].path == "campaign groups"
    assert _resolve(["campaign", "list"])[0].path == "campaign list"
    assert _resolve(["campaign", "get", "1"])[0].path == "campaign get"
    assert _resolve(["campaign", "registered"])[0].path == "campaign registered"
    assert _resolve(["campaign", "counts"])[0].path == "campaign counts"
    assert _resolve(["open-collab"])[0].path == "open-collab settings"
    assert _resolve(["open-collaboration", "sample-rules"])[0].path == "open-collab sample-rules"


def test_campaign_groups_query_table_and_cursor(capsys, env):
    env.responses["/campaign-groups"] = page([CAMPAIGN_GROUP], cursor="G2")
    code, out = run(capsys, "campaign", "groups", "--shop", "s", "--name", " mega ", "--invited-only",
                    "--registration", "unregistered", "--locale", "id-ID")
    assert code == 0, out
    method, path, query, _, _ = env.requests[0]
    assert (method, path) == ("GET", "/campaign-groups")
    assert query == {"shop_id": "s", "name": "mega", "invited_only": "true", "registration": "UNREGISTERED",
                     "locale": "id-ID", "limit": "20"}
    assert ("campaign_groups[1]{channel_campaign_group_id,title,type,status,region,is_invited,campaign_count,"
            "start_at,end_at}:") in out
    assert '"7400000000000000001",12.12 Mega Sale,NORMAL,ONGOING,ID,null,3' in out  # null stays null
    # the continuation repeats every filter the cursor is bound to
    assert ("`boost campaign groups --shop s --name mega --invited-only --registration UNREGISTERED "
            "--locale id-ID --cursor G2`") in out


def test_campaign_groups_validates_locally(capsys, env):
    for argv in (["--invited-only", "--pending-only"], ["--registration", "BOTH"],
                 ["--registration", "REGISTERED,UNREGISTERED"], ["--locale", "en_US"], ["--name", "x" * 101]):
        code, out = run(capsys, "campaign", "groups", "--shop", "s", *argv)
        assert code == 2, (argv, out)
    assert env.requests == []


def test_campaign_groups_empty_page_with_cursor_is_not_the_end(capsys, env):
    env.responses["/campaign-groups"] = page([], cursor="G2")
    code, out = run(capsys, "campaign", "groups", "--shop", "s")
    assert code == 0
    assert "campaign_groups: 0 results" in out
    assert "an empty page is not the end" in out and "--cursor G2`" in out


def test_campaign_groups_all_follows_cursor_past_empty_page(capsys, env):
    env.responses["/campaign-groups"] = [page([], cursor="G2"), page([CAMPAIGN_GROUP])]
    code, out = run(capsys, "campaign", "groups", "--shop", "s", "--all", "--json")
    assert code == 0
    assert json.loads(out) == {"data": [CAMPAIGN_GROUP], "next_cursor": None}
    assert [r[2].get("cursor") for r in env.requests] == [None, "G2"]


def test_campaign_list_query_and_table(capsys, env):
    env.responses["/campaigns"] = page([CAMPAIGN, CAMPAIGN_UNMAPPED])
    code, out = run(capsys, "campaign", "list", "--shop", "s", "--group", "7400000000000000001",
                    "--pending-only", "--eligibility", "eligible", "--types", "shop, product,SHOP")
    assert code == 0, out
    method, path, query, _, _ = env.requests[0]
    assert (method, path) == ("GET", "/campaigns")
    assert query == {"shop_id": "s", "campaign_group_id": "7400000000000000001", "pending_registration_only": "true",
                     "eligibility": "ELIGIBLE", "types": "SHOP,PRODUCT", "limit": "20"}
    assert ("campaigns[2]{channel_campaign_id,title,type,status,is_invited,has_joined,eligible,can_register,"
            "block_reason,registration_end_at}:") in out
    assert '"7400000000000000101",12.12 Product,PRODUCT,ACTIVE,true,null,false,false,INELIGIBLE' in out
    assert "1 campaigns have type UNMAPPED or null — their detail can't be fetched yet" in out


def test_campaign_list_validates_locally(capsys, env):
    code, out = run(capsys, "campaign", "list", "--shop", "s")
    assert code == 2 and "--group" in out
    for argv in (["--group", "0"], ["--group", "01"], ["--group", "9223372036854775808"], ["--group", "abc"],
                 ["--group", "1", "--types", "PRODUCT,VIDEO"], ["--group", "1", "--eligibility", "SOME"]):
        code, out = run(capsys, "campaign", "list", "--shop", "s", *argv)
        assert code == 2, (argv, out)
    assert env.requests == []


def test_campaign_get(capsys, env):
    env.responses["/campaigns/7400000000000000101"] = {"data": CAMPAIGN_DETAIL, "request_id": "r"}
    code, out = run(capsys, "campaign", "get", "7400000000000000101", "--shop", "s", "--type", "product")
    assert code == 0, out
    method, path, query, _, _ = env.requests[0]
    assert (method, path) == ("GET", "/campaigns/7400000000000000101")
    assert query == {"shop_id": "s", "type": "PRODUCT"}
    assert "OPEN" in out  # registration phase from registration_period.status
    assert "eligibility:" in out and "registration_availability:" in out
    assert "add --json for benefits" in out and "fees" not in out.split("add --json for")[1].split("\n")[0]
    assert "only possible in Seller Center" in out


def test_campaign_get_needs_known_type(capsys, env):
    for argv in ([], ["--type", "UNMAPPED"], ["--type", "VIDEO"]):
        code, out = run(capsys, "campaign", "get", "7400000000000000101", "--shop", "s", *argv)
        assert code == 2, (argv, out)
        assert "UNMAPPED or null can't be fetched" in out
    code, out = run(capsys, "campaign", "get", "a%2Fb", "--shop", "s", "--type", "SHOP")
    assert code == 2
    assert env.requests == []


def test_campaign_get_not_found(capsys, env):
    env.responses["/campaigns/7400000000000000101"] = err(404, "RESOURCE_NOT_FOUND")
    code, out = run(capsys, "campaign", "get", "7400000000000000101", "--shop", "s", "--type", "SHOP")
    assert code == 1


def test_campaign_registered_query_and_table(capsys, env):
    row = {"channel_campaign_id": "7400000000000000201", "title": "Payday", "type": "SHOP", "status": "ACTIVE",
           "region": "MY", "registration_statistics": {"registered_count": None, "approved_count": 2,
                                                       "under_review_count": 0, "rejected_count": 1},
           "campaign_period": {"end_at": "2026-12-31T00:00:00.000Z"}}
    env.responses["/registered-campaigns"] = page([row], cursor="R2")
    code, out = run(capsys, "campaign", "registered", "--shop", "s", "--types", "shop", "--statuses",
                    "active,upcoming", "--regions", "my, eu", "--name", "pay")
    assert code == 0, out
    query = env.requests[0][2]
    assert query == {"shop_id": "s", "name": "pay", "types": "SHOP", "statuses": "ACTIVE,UPCOMING",
                     "regions": "MY,EU", "limit": "20"}
    assert ("registered_campaigns[1]{channel_campaign_id,title,type,status,region,registered,approved,"
            "under_review,rejected,end_at}:") in out
    assert '"7400000000000000201",Payday,SHOP,ACTIVE,MY,null,2,0,1' in out
    assert ("--types SHOP --statuses ACTIVE,UPCOMING --regions MY,EU --cursor R2`") in out


def test_campaign_registered_validates_locally(capsys, env):
    code, out = run(capsys, "campaign", "registered", "--shop", "s", "--statuses", "DEACTIVATED")
    assert code == 2 and "counted under EXPIRED" in out
    for argv in (["--regions", "USA"], ["--regions", "US,"], ["--types", ""]):
        code, out = run(capsys, "campaign", "registered", "--shop", "s", *argv)
        assert code == 2, (argv, out)
    assert env.requests == []


def test_campaign_counts(capsys, env):
    env.responses["/registered-campaigns/counts"] = {
        "data": {"all_count": 5, "upcoming_count": 0, "active_count": None, "ended_count": 4}, "request_id": "r"}
    code, out = run(capsys, "campaign", "counts", "--shop", "s")
    assert code == 0, out
    assert env.requests[0][1:3] == ("/registered-campaigns/counts", {"shop_id": "s"})
    assert "active_count: null" in out and "upcoming_count: 0" in out
    assert "need not add up to all_count" in out


def test_open_collab_settings(capsys, env):
    env.responses["/open-collaboration-settings"] = {
        "data": {"auto_add_product": {"enabled": True, "commission_rate": "0.1000"}}, "request_id": "r"}
    code, out = run(capsys, "open-collab", "settings", "--shop", "s")
    assert code == 0, out
    assert env.requests[0][1:3] == ("/open-collaboration-settings", {"shop_id": "s"})
    assert "auto_add_product_enabled: true" in out
    assert '0.1000 = 10%' in out
    env.responses["/open-collaboration-settings"] = {"data": {"auto_add_product": None}, "request_id": "r"}
    code, out = run(capsys, "open-collab", "--shop", "s")
    assert code == 0 and "auto_add_product_enabled: null" in out


def test_open_collab_sample_rules(capsys, env):
    rule = {"channel_product_id": "1729000000000000001", "status": "ONGOING", "sample_quota": 50,
            "available_quantity": 12, "is_sample_time_unlimited": True, "start_time": None, "end_time": None,
            "thresholds": {"minimum_follower_count": 1000, "minimum_gmv": 0}}
    env.responses["/open-collaboration-sample-rules"] = {
        "data": {"rules": [rule], "products_not_returned": ["1729000000000000002"]}, "request_id": "r"}
    code, out = run(capsys, "open-collab", "sample-rules", "--shop", "s",
                    "--products", "1729000000000000002,1729000000000000001,1729000000000000002")
    assert code == 0, out
    method, path, query, _, _ = env.requests[0]
    assert (method, path) == ("GET", "/open-collaboration-sample-rules")
    assert query == {"shop_id": "s", "product_ids": "1729000000000000002,1729000000000000001"}
    assert ("sample_rules[1]{channel_product_id,status,sample_quota,available_quantity,start_time,end_time,"
            "min_followers,min_gmv}:") in out
    assert '"1729000000000000001",ONGOING,50,12,unlimited,unlimited,1000,0' in out
    assert "1 of 2 products have a free-sample rule" in out
    assert "no free-sample rule, does not exist, or not in this shop" in out


def test_open_collab_sample_rules_all_missing_and_json(capsys, env):
    env.responses["/open-collaboration-sample-rules"] = {
        "data": {"rules": [], "products_not_returned": ["a1"]}, "request_id": "r"}
    code, out = run(capsys, "open-collab", "sample-rules", "--shop", "s", "--products", "a1")
    assert code == 0
    assert "sample_rules: 0 results" in out and "no free-sample rule, does not exist, or not in this shop" in out
    code, out = run(capsys, "open-collab", "sample-rules", "--shop", "s", "--products", "a1", "--json")
    assert json.loads(out) == {"rules": [], "products_not_returned": ["a1"]}


def test_open_collab_sample_rules_validates_locally(capsys, env):
    code, out = run(capsys, "open-collab", "sample-rules", "--shop", "s")
    assert code == 2
    code, out = run(capsys, "open-collab", "sample-rules", "--shop", "s", "--products", "a%2F")
    assert code == 2
    many = ",".join("1737000000000000%03d" % i for i in range(201))
    code, out = run(capsys, "open-collab", "sample-rules", "--shop", "s", "--products", many)
    assert code == 2
    assert env.requests == []


def test_campaign_scope_missing_hint(capsys, env):
    env.responses["/campaign-groups"] = err(422, "CHANNEL_NOT_AVAILABLE", "shop_id", "SCOPE_MISSING")
    code, out = run(capsys, "campaign", "groups", "--shop", "s")
    assert code == 1
    assert "lacks a permission" in out


# --- shop / product / SKU performance and open collaboration search (WP-24 batch 3) ----------

SHOP_PERF = {
    "latest_available_date": "2026-11-26",
    "intervals": [{
        "start_date": "2026-11-20", "end_date": "2026-11-27",
        "sales": {"gmv": {"amount": "1234.50", "currency": "MYR"}, "orders_count": 12, "items_sold": 0,
                  "customers_count": None, "avg_order_value": {"amount": "102.88", "currency": "MYR"}},
        "traffic": {"product_impressions": 5000, "product_clicks": 300, "avg_conversation_rate": "0.0843"},
        "breakdowns": {"content_breakdown": []},
    }],
}

PRODUCT_PERF = {
    "channel_product_id": "1729000000000000001", "latest_available_date": "2026-11-26",
    "total_performance": {"gmv": {"amount": "500", "currency": "IDR"}, "orders": 3, "items_sold": 4,
                          "sku_orders": 3, "product_impressions": 100, "product_clicks": 9, "ctr": "0.0900",
                          "click_order_rate": "0.3333", "refunds": None},
    "seller_live_performance": {"gmv": {"amount": "0", "currency": "IDR"}},
}

SKU_PERF = {"channel_sku_id": "1729000000000009999", "channel_product_id": "1729000000000000001",
            "gmv": {"amount": "500", "currency": "IDR"}, "sku_orders": 3, "units_sold": 4,
            "latest_available_date": "2026-11-26"}

OPEN_COLLAB = {
    "channel_open_collaboration_id": "7300000000000000001", "status": "TERMINATING", "channel_status": None,
    "current_commission": {"rate": "0.1000", "start_at": "2026-11-01T00:00:00Z", "end_at": "2026-12-01T00:00:00Z"},
    "showcase_creator_count": 0, "content_creator_count": None,
    "product": {"channel_product_id": "1729000000000000001", "title": "Serum", "main_image_url": "https://x/y.jpg",
                "status": "UNMAPPED", "channel_status": "NEW_STATE", "inventory": 7,
                "original_price": {"currency": "MYR", "minimum_amount": "10.00", "maximum_amount": "12.50"}},
}


def _freeze_today(monkeypatch, day="2026-11-27"):
    monkeypatch.setattr("kaloboost.commands.shop_analytics._today", lambda: datetime.date.fromisoformat(day))


def test_performance_resolve():
    from kaloboost.cli import _resolve

    assert _resolve(["shop-performance"])[0].path == "shop-performance"
    assert _resolve(["product-performance"])[0].path == "product-performance"
    assert _resolve(["sku-performance"])[0].path == "sku-performance"
    assert _resolve(["open-collab", "list"])[0].path == "open-collab list"
    assert _resolve(["product", "diagnose"])[0].path == "product diagnose"  # untouched


def test_shop_performance_defaults_to_last_7_days(capsys, env, monkeypatch):
    _freeze_today(monkeypatch)
    env.responses["/shop-performance"] = {"data": SHOP_PERF, "request_id": "r"}
    code, out = run(capsys, "shop-performance", "--shop", "s")
    assert code == 0, out
    method, path, query, _, _ = env.requests[0]
    assert (method, path) == ("GET", "/shop-performance")
    assert query == {"shop_id": "s", "start_date": "2026-11-20", "end_date": "2026-11-27"}
    assert ("shop_performance[1]{start_date,end_date,gmv,orders,items_sold,customers,aov,refunds,"
            "product_impressions,product_clicks,conversion_rate}:") in out
    assert "2026-11-20,2026-11-27,1234.50 MYR,12,0,null,102.88 MYR,null,5000,300,\"0.0843\"" in out
    assert "latest_available_date = 2026-11-26" in out and "8.43%" in out
    assert "not the same numbers as KaloData" in out


def test_shop_and_sku_performance_say_live_when_there_is_no_latest_available_date(capsys, env, monkeypatch):
    # some shops are served without an offline-data date and without avg_order_value: numbers are live
    _freeze_today(monkeypatch)
    interval = dict(SHOP_PERF["intervals"][0])
    interval["sales"] = {k: v for k, v in interval["sales"].items() if k != "avg_order_value"}
    env.responses["/shop-performance"] = {"data": {"latest_available_date": None, "intervals": [interval]}}
    code, out = run(capsys, "shop-performance", "--shop", "s")
    assert code == 0, out
    assert "numbers are live" in out and "latest_available_date =" not in out
    assert "2026-11-20,2026-11-27,1234.50 MYR,12,0,null,null,null,5000,300" in out  # aov column stays empty
    # an empty answer has nothing to call live
    env.responses["/shop-performance"] = {"data": {"latest_available_date": None, "intervals": []}}
    code, out = run(capsys, "shop-performance", "--shop", "s")
    assert code == 0 and "numbers are live" not in out
    env.responses["/shop-sku-performance"] = {
        "data": [{"channel_sku_id": "1", "channel_product_id": "2", "latest_available_date": None,
                  "gmv": {"amount": "5.00", "currency": "EUR"}, "sku_orders": 1, "units_sold": 1}],
        "page": {"next_cursor": None, "has_more": False}}
    code, out = run(capsys, "sku-performance", "--shop", "s")
    assert code == 0 and "numbers are live" in out


def test_shop_performance_query_and_lag(capsys, env, monkeypatch):
    _freeze_today(monkeypatch)
    env.responses["/shop-performance"] = {"data": dict(SHOP_PERF, latest_available_date="2026-11-20")}
    code, out = run(capsys, "shop-performance", "--shop", "s", "--from", "2026-11-01", "--to", "2026-11-25",
                    "--granularity", "day")
    assert code == 0, out
    assert env.requests[0][2] == {"shop_id": "s", "start_date": "2026-11-01", "end_date": "2026-11-25",
                                  "granularity": "DAY"}
    assert "days after it are not complete yet" in out
    # relative --from counts back from --to
    run(capsys, "shop-performance", "--shop", "s", "--from", "30d", "--to", "2026-11-25", "--json")
    assert env.requests[1][2]["start_date"] == "2026-10-26"
    # only --from given: --to = today
    run(capsys, "shop-performance", "--shop", "s", "--from", "2026-11-26", "--json")
    assert (env.requests[2][2]["start_date"], env.requests[2][2]["end_date"]) == ("2026-11-26", "2026-11-27")


def test_shop_performance_json_is_raw(capsys, env, monkeypatch):
    _freeze_today(monkeypatch)
    env.responses["/shop-performance"] = {"data": SHOP_PERF}
    code, out = run(capsys, "shop-performance", "--shop", "s", "--json")
    assert code == 0
    assert json.loads(out) == SHOP_PERF


def test_shop_performance_validates_dates_locally(capsys, env, monkeypatch):
    _freeze_today(monkeypatch)
    for argv in (["--from", "2026-11-27", "--to", "2026-11-27"],    # to must be after from (exclusive)
                 ["--from", "2026-11-28", "--to", "2026-11-27"],
                 ["--from", "2026-08-28", "--to", "2026-11-27"],    # 91 days
                 ["--from", "91d"],
                 ["--from", "2026/11/01"], ["--to", "2026-02-30"], ["--from", "7h"],
                 ["--granularity", "1D"],
                 ["--currency", "USD"]):  # no currency option: money is always the shop's local currency
        code, out = run(capsys, "shop-performance", "--shop", "s", *argv)
        assert code == 2, (argv, out)
    assert env.requests == []
    code, _ = run(capsys, "shop-performance", "--shop", "s", "--from", "2026-08-29", "--to", "2026-11-27", "--json")
    assert code == 0  # exactly 90 days is fine


def test_product_performance_query_table_and_cursor(capsys, env, monkeypatch):
    _freeze_today(monkeypatch)
    env.responses["/shop-product-performance"] = page([PRODUCT_PERF], cursor="P2")
    code, out = run(capsys, "product-performance", "--shop", "s", "--from", "2026-11-01", "--to", "2026-11-27",
                    "--sort", "ITEMS_SOLD", "--order", "asc", "--categories", "601, 602,601", "--status", "live",
                    "--limit", "50")
    assert code == 0, out
    method, path, query, _, _ = env.requests[0]
    assert (method, path) == ("GET", "/shop-product-performance")
    assert query == {"shop_id": "s", "start_date": "2026-11-01", "end_date": "2026-11-27",
                     "sort": "items_sold", "order": "ASC", "category_ids": "601,602", "product_status": "LIVE",
                     "limit": "50"}
    assert ("product_performance[1]{channel_product_id,gmv,orders,items_sold,sku_orders,product_impressions,"
            "product_clicks,ctr,click_order_rate,refunds}:") in out
    assert '"1729000000000000001",500 IDR,3,4,3,100,9,"0.0900","0.3333",null' in out
    assert "seller_live_performance" in out  # pass-through objects are pointed to --json
    # the continuation repeats the resolved dates and every filter the cursor is bound to
    assert ("`boost product-performance --shop s --from 2026-11-01 --to 2026-11-27 --sort items_sold "
            "--order ASC --categories 601,602 --status LIVE --cursor P2`") in out


def test_product_performance_empty_page_with_cursor(capsys, env, monkeypatch):
    _freeze_today(monkeypatch)
    env.responses["/shop-product-performance"] = page([], cursor="P2")
    code, out = run(capsys, "product-performance", "--shop", "s")
    assert code == 0
    assert "product_performance: 0 results" in out
    assert "only a null next_cursor ends the list" in out
    assert "--from 2026-11-20 --to 2026-11-27 --cursor P2`" in out


def test_product_performance_validates_locally(capsys, env, monkeypatch):
    _freeze_today(monkeypatch)
    many = ",".join(str(i) for i in range(101))
    for argv in (["--sort", "units_sold"], ["--order", "UP"], ["--status", "DELETED"], ["--categories", "a/b"],
                 ["--categories", "1,,2"], ["--categories", many], ["--products", "1"], ["--limit", "101"]):
        code, out = run(capsys, "product-performance", "--shop", "s", *argv)
        assert code == 2, (argv, out)
    assert env.requests == []


def test_sku_performance_query_and_table(capsys, env, monkeypatch):
    _freeze_today(monkeypatch)
    env.responses["/shop-sku-performance"] = page([SKU_PERF])
    code, out = run(capsys, "sku-performance", "--shop", "s", "--sort", "units_sold", "--products", "11,12,11")
    assert code == 0, out
    method, path, query, _, _ = env.requests[0]
    assert (method, path) == ("GET", "/shop-sku-performance")
    assert query == {"shop_id": "s", "start_date": "2026-11-20", "end_date": "2026-11-27", "sort": "units_sold",
                     "product_ids": "11,12", "limit": "20"}
    assert "sku_performance[1]{channel_sku_id,channel_product_id,gmv,sku_orders,units_sold}:" in out
    assert '"1729000000000009999","1729000000000000001",500 IDR,3,4' in out
    for argv in (["--sort", "items_sold"], ["--products", "a%2F"]):
        code, _ = run(capsys, "sku-performance", "--shop", "s", *argv)
        assert code == 2, argv
    assert len(env.requests) == 1


def test_performance_scope_missing(capsys, env, monkeypatch):
    _freeze_today(monkeypatch)
    env.responses["/shop-performance"] = err(422, "CHANNEL_NOT_AVAILABLE", "shop_id", "SCOPE_MISSING")
    code, out = run(capsys, "shop-performance", "--shop", "s")
    assert code != 0
    assert "re-authorize" in out and "boost shop-auth create" in out


def test_open_collab_list_query_and_table(capsys, env):
    env.responses["/open-collaborations"] = page([OPEN_COLLAB], cursor="O2")
    code, out = run(capsys, "open-collab", "list", "--shop", "s", "--product-name", " serum ", "--category", "601",
                    "--sort", "PRODUCT_ORIGINAL_PRICE", "--order", "asc")
    assert code == 0, out
    method, path, query, _, _ = env.requests[0]
    assert (method, path) == ("GET", "/open-collaborations")
    assert query == {"shop_id": "s", "product_name": "serum", "category_id": "601", "sort": "product_original_price",
                     "order": "ASC", "limit": "20"}
    assert ("open_collaborations[1]{channel_open_collaboration_id,status,commission,commission_end_at,"
            "channel_product_id,title,product_status,price,inventory,showcase_creators,content_creators}:") in out
    assert ('"7300000000000000001",TERMINATING,0.1000 (10%),"2026-12-01T00:00:00Z","1729000000000000001",Serum,'
            '"UNMAPPED:NEW_STATE",10.00-12.50 MYR,7,0,null') in out
    assert ("`boost open-collab list --shop s --product-name serum --category 601 --sort product_original_price "
            "--order ASC --cursor O2`") in out


def test_open_collab_list_by_product_and_validation(capsys, env):
    code, _ = run(capsys, "open-collab", "list", "--shop", "s", "--product", "1729000000000000001", "--json")
    assert code == 0
    assert env.requests[0][2] == {"shop_id": "s", "product_id": "1729000000000000001", "limit": "20"}
    for argv in (["--product", "1", "--product-name", "x"], ["--product", "a/b"], ["--product-name", "é" * 51],
                 ["--category", "0"], ["--category", "abc"], ["--sort", "price"], ["--order", "UP"]):
        code, out = run(capsys, "open-collab", "list", "--shop", "s", *argv)
        assert code == 2, (argv, out)
    assert len(env.requests) == 1


# --- open collaboration writes (WP-24 batch 4) ---------------------------------------

def test_open_collab_settings_set_is_dry_run_until_yes(capsys, env):
    code, out = run(capsys, "open-collab", "settings", "set", "--shop", "s", "--enable", "--commission", "0.1000")
    assert code == 0 and out.startswith("dry_run:") and env.requests == []
    assert "method: PUT" in out and "path: /open-collaboration-settings" in out
    key = next(l.split(": ", 1)[1] for l in out.splitlines() if l.strip().startswith("idempotency_key:"))
    assert f"--idempotency-key {key} --yes" in out
    env.responses["/open-collaboration-settings"] = {"data": {
        "outcome": "SUBMITTED", "reason": None, "channel_code": None, "observed": "READ_BACK", "result": None}}
    code, out = run(capsys, "open-collab", "settings", "set", "--shop", "s", "--enable", "--commission", "0.1000",
                    "--idempotency-key", "k1", "--yes")
    assert code == 0, out
    method, path, query, headers, body = env.requests[0]
    assert (method, path, query) == ("PUT", "/open-collaboration-settings", {"shop_id": "s"})
    assert body == {"auto_add_product": {"enabled": True, "commission_rate": "0.1000"}}
    assert headers["idempotency-key"] == "k1"
    assert "outcome: SUBMITTED" in out and "0.1000 = 10%" in out
    assert "do NOT retry" not in out


def test_open_collab_settings_set_validates_locally(capsys, env):
    for argv in (["--enable"], ["--commission", "0.1"], ["--enable", "--disable", "--commission", "0.1"],
                 ["--enable", "--commission", "0"], ["--enable", "--commission", "0.81"],
                 ["--enable", "--commission", "0.12345"], ["--enable", "--commission", "15%"],
                 ["--enable", "--commission", "1e-2"], ["--enable", "--commission", "abc"]):
        code, out = run(capsys, "open-collab", "settings", "set", "--shop", "s", *argv)
        assert code == 2, (argv, out)
    assert env.requests == []
    code, out = run(capsys, "open-collab", "settings", "set", "--shop", "s", "--disable", "--commission", "0.05", "--json")
    assert code == 0
    preview = json.loads(out)["dry_run"]
    assert preview["body"] == {"auto_add_product": {"enabled": False, "commission_rate": "0.05"}}


def test_open_collab_settings_set_unknown_warns_read_back_first(capsys, env):
    env.responses["/open-collaboration-settings"] = {"data": {
        "outcome": "UNKNOWN", "reason": None, "channel_code": None, "observed": None, "result": None}}
    code, out = run(capsys, "open-collab", "settings", "set", "--shop", "s", "--enable", "--commission", "0.1", "--yes")
    assert code == 0, out
    assert "WARNING outcome=UNKNOWN" in out
    assert "may already have taken effect" in out and "do NOT retry" in out
    assert "boost open-collab settings --shop s" in out
    assert "never retry with a new key" in out
    code, out = run(capsys, "open-collab", "settings", "set", "--shop", "s", "--enable", "--commission", "0.1",
                    "--yes", "--json")
    assert json.loads(out)["outcome"] == "UNKNOWN"


def test_open_collab_settings_set_platform_rejected_and_not_submitted(capsys, env):
    env.responses["/open-collaboration-settings"] = {"data": {
        "outcome": "PLATFORM_REJECTED", "reason": "RISK_CONTROL", "channel_code": "10001", "observed": None, "result": None}}
    code, out = run(capsys, "open-collab", "settings", "set", "--shop", "s", "--enable", "--commission", "0.1", "--yes")
    assert code == 0 and "TikTok refused it" in out and "don't resend" in out
    env.responses["/open-collaboration-settings"] = {"data": {
        "outcome": "NOT_SUBMITTED", "reason": None, "channel_code": None, "observed": None, "result": None}}
    code, out = run(capsys, "open-collab", "settings", "set", "--shop", "s", "--enable", "--commission", "0.1", "--yes")
    assert code == 0 and "Nothing reached TikTok" in out


def test_open_collab_settings_set_503_keeps_key_and_unknown_advice(capsys, env):
    env.responses["/open-collaboration-settings"] = err(503, "UPSTREAM_UNAVAILABLE")
    code, out = run(capsys, "open-collab", "settings", "set", "--shop", "s", "--enable", "--commission", "0.1",
                    "--idempotency-key", "k9", "--yes")
    assert code == 1
    assert {r[3]["idempotency-key"] for r in env.requests} == {"k9"}
    assert "--idempotency-key k9" in out
    assert "outcome=UNKNOWN" in out and "read it back" in out


def test_open_collab_sample_rule_set_active_bodies(capsys, env):
    code, out = run(capsys, "open-collab", "sample-rule", "set", "p1", "--shop", "s", "--status", "ACTIVE",
                    "--quota", "50", "--unlimited", "--json")
    assert code == 0, out
    assert json.loads(out)["dry_run"]["body"] == {"status": "ACTIVE", "sample_quota": 50, "time_unlimited": True}
    env.responses["/open-collaboration-sample-rules/p1"] = {"data": {
        "outcome": "SUBMITTED", "reason": None, "channel_code": None, "observed": None, "result": None}}
    code, out = run(capsys, "open-collab", "sample-rule", "set", "p1", "--shop", "s", "--status", "ACTIVE",
                    "--quota", "50", "--start", "24h", "--end", "7d", "--min-followers", "1000", "--min-gmv", "0",
                    "--min-avg-video-views", "500", "--category-ids", "c1,c2", "--fulfillment-rank", "LOW", "--yes")
    assert code == 0, out
    method, path, query, _, body = env.requests[0]
    assert (method, path, query) == ("PUT", "/open-collaboration-sample-rules/p1", {"shop_id": "s"})
    assert body["status"] == "ACTIVE" and body["time_unlimited"] is False
    assert body["start_at"] < body["end_at"] and body["start_at"].endswith("Z")
    assert body["thresholds"] == {"minimum_follower_count": 1000, "minimum_gmv": 0, "avg_ec_video_views": 500,
                                  "category_ids": ["c1", "c2"], "predicted_fulfillment_rank": "LOW"}
    assert "observed is not READ_BACK" in out  # not read back: verify hint
    assert "sample-rules --shop s --products p1" in out


def test_open_collab_sample_rule_set_inactive_carries_no_detail(capsys, env):
    code, out = run(capsys, "open-collab", "sample-rule", "set", "p1", "--shop", "s", "--status", "INACTIVE", "--json")
    assert code == 0
    assert json.loads(out)["dry_run"]["body"] == {"status": "INACTIVE"}
    for extra in (["--quota", "5"], ["--unlimited"], ["--start", "24h"], ["--end", "7d"],
                  ["--min-followers", "1"], ["--fulfillment-rank", "ALL"]):
        code, out = run(capsys, "open-collab", "sample-rule", "set", "p1", "--shop", "s", "--status", "INACTIVE", *extra)
        assert code == 2, (extra, out)
    assert env.requests == []


def test_open_collab_sample_rule_set_validates_locally(capsys, env):
    base = ["open-collab", "sample-rule", "set", "p1", "--shop", "s"]
    for extra in ([], ["--status", "ACTIVE"],  # no quota, no window
                  ["--status", "ACTIVE", "--quota", "0", "--unlimited"],
                  ["--status", "ACTIVE", "--quota", "5"],  # no window
                  ["--status", "ACTIVE", "--quota", "5", "--unlimited", "--start", "24h"],
                  ["--status", "ACTIVE", "--quota", "5", "--start", "24h"],  # missing end
                  ["--status", "ACTIVE", "--quota", "5", "--start", "7d", "--end", "24h"],  # end before start
                  ["--status", "ACTIVE", "--quota", "5", "--unlimited", "--min-followers", "-1"],
                  ["--status", "ACTIVE", "--quota", "5", "--unlimited", "--fulfillment-rank", "TOP"]):
        code, out = run(capsys, *base, *extra)
        assert code == 2, (extra, out)
    code, out = run(capsys, "open-collab", "sample-rule", "set", "a/b", "--shop", "s", "--status", "INACTIVE")
    assert code == 2
    assert env.requests == []


def test_open_collab_add_is_dry_run_until_yes(capsys, env):
    code, out = run(capsys, "open-collab", "add", "p1", "--shop", "s", "--commission", "0.15")
    assert code == 0 and out.startswith("dry_run:") and env.requests == []
    env.responses["/open-collaborations"] = {"data": {
        "outcome": "SUBMITTED", "reason": None, "channel_code": None, "observed": "READ_BACK",
        "result": {"channel_open_collaboration_id": "oc1", "product_id": "p1", "effective_at": "2026-11-28T00:00:00Z"}}}
    code, out = run(capsys, "open-collab", "add", "p1", "--shop", "s", "--commission", "0.15",
                    "--idempotency-key", "k2", "--yes")
    assert code == 0, out
    method, path, query, headers, body = env.requests[0]
    assert (method, path, query) == ("POST", "/open-collaborations", {"shop_id": "s"})
    assert body == {"product_id": "p1", "commission_rate": "0.15"} and headers["idempotency-key"] == "k2"
    assert "channel_open_collaboration_id: oc1" in out
    assert "nothing was created when the product doesn't exist" in out
    assert "already is in open collaboration" in out


def test_open_collab_add_validates_and_unknown_points_to_search(capsys, env):
    for argv in ([], ["--commission", "0.9"], ["--commission", "x"]):
        code, out = run(capsys, "open-collab", "add", "p1", "--shop", "s", *argv)
        assert code == 2, (argv, out)
    code, out = run(capsys, "open-collab", "add", "a%2F", "--shop", "s", "--commission", "0.1")
    assert code == 2
    assert env.requests == []
    env.responses["/open-collaborations"] = {"data": {
        "outcome": "UNKNOWN", "reason": None, "channel_code": None, "observed": None, "result": None}}
    code, out = run(capsys, "open-collab", "add", "p1", "--shop", "s", "--commission", "0.1", "--yes")
    assert code == 0 and "WARNING outcome=UNKNOWN" in out
    assert "boost open-collab list --shop s --product p1" in out


def test_open_collab_remove_is_delete_and_explains_midnight(capsys, env):
    code, out = run(capsys, "open-collab", "remove", "p1", "--shop", "s")
    assert code == 0 and out.startswith("dry_run:") and env.requests == []
    assert "method: DELETE" in out
    env.responses["/open-collaborations/p1"] = {"data": {
        "outcome": "SUBMITTED", "reason": None, "channel_code": None, "observed": "READ_BACK",
        "result": {"terminated_effective_at": "2026-11-29T00:00:00Z"}}}
    code, out = run(capsys, "open-collab", "remove", "p1", "--shop", "s", "--idempotency-key", "k3", "--yes")
    assert code == 0, out
    method, path, query, headers, body = env.requests[0]
    assert (method, path, query) == ("DELETE", "/open-collaborations/p1", {"shop_id": "s"})
    assert body is None and headers["idempotency-key"] == "k3"
    assert "midnight in the shop's timezone (2026-11-29T00:00:00Z)" in out
    assert "can't be undone" in out and "TERMINATING" in out


def test_open_collab_remove_validates_product_id(capsys, env):
    code, out = run(capsys, "open-collab", "remove", "a/b", "--shop", "s", "--yes")
    assert code == 2 and env.requests == []


def test_open_collab_read_commands_still_resolve(capsys, env):
    # the nested write subcommands must not shadow the reads or the bare-noun default
    env.responses["/open-collaboration-settings"] = {
        "data": {"auto_add_product": {"enabled": True, "commission_rate": "0.1000"}}, "request_id": "r"}
    code, out = run(capsys, "open-collab", "settings", "--shop", "s")
    assert code == 0 and "auto_add_product_enabled: true" in out
    assert env.requests[0][0] == "GET"
    code, out = run(capsys, "open-collab", "--shop", "s")
    assert code == 0 and env.requests[1][0] == "GET"
    code, out = run(capsys, "open-collab", "settings", "--help")
    assert code == 0 and "read-only" in out

"""`boost youtube-creator`, `instagram-creator`, `shopee-creator` — find creators by filters (WP-26).

Company-scoped (capability `creator_search`, no --shop), read-only. Each platform has
`search` (POST /{platform}-creators:search, JSON body) and `filter-options`
(GET /{platform}-creators/filter-options). The server rejects unknown body fields with 400,
so the body is built only from the contract's fields. Results carry plain-text contacts
(`contacts[].value`): they are printed like the web console shows them, never logged.
"""

from __future__ import annotations

import decimal
import math
import shlex
import time
from dataclasses import dataclass, field
from pathlib import Path

from .. import api, render
from ..core import Command, Flag
from ..errors import BoostError, UsageError
from . import common

SEARCH_MAX_LIMIT = 200
SEARCH_ALL_MAX_PAGES = 10  # --all safety cap: 10 pages x up to 200 creators
SEARCH_PACE = 0.6  # seconds between --all pages: searches are limited to 2 per second
SEARCH_TIMEOUT = 40.0  # above the server's own 25s upstream deadline, so its answer wins
LIST_MAX = 100
CREATOR_IDS_MAX = 10000
HASHTAGS_MAX = 10
ENGAGEMENT_MAX = 21474836.47  # contract maximum of engagement_rate_min/max
PERIOD_DAYS = (90, 60, 28)
DIRECTIONS = ("DESC", "ASC")
BOOLS = ("true", "false")

YT_CONTACTS = ("EMAIL", "INSTAGRAM", "FACEBOOK", "TIKTOK", "TWITTER", "DISCORD", "TELEGRAM", "TWITCH",
               "WHATSAPP", "LINKTREE")
IG_CONTACTS = ("EMAIL", "WHATSAPP")
YT_AGE_GROUPS = ("AGE_18_24", "AGE_25_34", "AGE_35_44", "AGE_45_54", "AGE_55_64", "AGE_65_PLUS")
YT_FOLLOWER_REGIONS = (
    "US", "IN", "ID", "GB", "PK", "CA", "BR", "JP", "MY", "MX", "SA", "DE", "PH", "KR", "AE", "VN", "TW",
    "PT", "AR", "RU", "TH", "FR", "ES", "TR", "AU", "IT", "CH", "SG", "BE", "OTHER",
)
YT_SORTS = ("FOLLOWER_COUNT", "VIEW_COUNT", "LIKE_COUNT", "COMMENT_COUNT", "VIDEO_COUNT", "ENGAGEMENT_RATE",
            "AVG_VIEW_COUNT", "AVG_LIKE_COUNT", "AVG_COMMENT_COUNT", "UNIQUE_VIEWER_COUNT")
IG_SORTS = ("FOLLOWER_COUNT", "ENGAGEMENT_RATE", "POST_COUNT", "AI_CONTENT_POST_COUNT")
SP_SORTS = ("GMV", "FOLLOWER_COUNT", "ORDER_COUNT", "CLICK_COUNT")
VIDEO_TYPES = ("TOTAL", "VOD", "SHORTS")
GENDERS = ("MALE", "FEMALE")

# flags that are not request filters
_PAGING = {"cursor", "all", "json"}


# --- flags -------------------------------------------------------------------

def _range(name: str, what: str, kind: str = "int", max_value=None) -> list[Flag]:
    unit = "percent, up to 2 decimals" if kind == "float" else "at least 0"
    return [
        Flag(f"--{name}-min", f"{what} from (inclusive; {unit})", kind=kind, min=0, max=max_value,
             metavar="PCT" if kind == "float" else "N"),
        Flag(f"--{name}-max", f"{what} up to (inclusive; {unit})", kind=kind, min=0, max=max_value,
             metavar="PCT" if kind == "float" else "N"),
    ]


def _common_head(region: str | None) -> list[Flag]:
    flags = []
    if region:
        flags.append(Flag("--region", f"creator country (required): {region}", required=True, metavar="REGION"))
    flags += [
        Flag("--keyword", "creator id or handle contains (case-insensitive)", metavar="TEXT"),
        Flag("--nickname", "nickname contains (case-insensitive)", metavar="TEXT"),
        Flag("--creator", f"only these creator_id values, repeatable or comma-separated (<= {CREATOR_IDS_MAX})",
             kind="multi", default=[], metavar="CREATOR_ID", nonempty=True),
        Flag("--file", "read more creator_id values from a file, one per line (# comments ok)", metavar="PATH"),
    ]
    return flags


def _common_tail(sorts: tuple, default_sort: str) -> list[Flag]:
    return [
        Flag("--sort", f"sort by: {' '.join(sorts)} (default {default_sort})", choices=sorts, metavar="FIELD"),
        Flag("--order", "DESC (default) or ASC", choices=DIRECTIONS, metavar="ORDER"),
        Flag("--limit", f"creators per page (1-{SEARCH_MAX_LIMIT}); keep it the same on every page",
             kind="int", default=20, min=1, max=SEARCH_MAX_LIMIT),
        Flag("--cursor", "continue from a previous page's next_cursor (repeat every other flag unchanged)",
             metavar="CURSOR"),
        Flag("--all", f"follow next_cursor automatically (up to {SEARCH_ALL_MAX_PAGES} pages, deduplicated)",
             kind="flag", default=False),
    ]


def _list_flag(name: str, what: str, values: tuple | None = None, cap: int = LIST_MAX) -> Flag:
    tail = f": {' '.join(values)}" if values else ""
    return Flag(f"--{name}", f"{what}, repeatable or comma-separated, matches any (<= {cap}){tail}",
                kind="multi", default=[], metavar="VALUE", nonempty=True)


YT_FLAGS = [
    *_common_head("see `boost youtube-creator filter-options`"),
    _list_flag("category", "content category id (either level) from filter-options"),
    _list_flag("contact", "has a contact in channel", YT_CONTACTS),
    Flag("--video-type", "metrics of TOTAL (default) | VOD | SHORTS", choices=VIDEO_TYPES, metavar="TYPE"),
    Flag("--period-days", "statistics window: 90 (default) | 60 | 28", kind="int", min=28, max=90, metavar="DAYS"),
    Flag("--follower-gender", "MALE | FEMALE; required with --follower-gender-ratio-min/max", choices=GENDERS,
         metavar="GENDER"),
    *_range("follower-gender-ratio", "percent of followers who are --follower-gender", kind="float", max_value=100),
    _list_flag("follower-age", "follower age group", YT_AGE_GROUPS),
    _list_flag("follower-region", "main follower country", YT_FOLLOWER_REGIONS),
    _list_flag("follower-interest", "follower interest id from filter-options (only with period 90)"),
    _list_flag("follower-purchase-intent", "follower purchase intent id from filter-options (only with period 90)"),
    *_range("follower-count", "followers"),
    *_range("view-count", "views in the period"),
    *_range("like-count", "likes in the period"),
    *_range("comment-count", "comments in the period"),
    *_range("video-count", "videos in the period"),
    *_range("engagement-rate", "engagement rate", kind="float", max_value=ENGAGEMENT_MAX),
    *_range("avg-view-count", "average views per video"),
    *_range("avg-like-count", "average likes per video"),
    *_range("avg-comment-count", "average comments per video"),
    *_range("unique-viewer-count", "unique viewers"),
    *_common_tail(YT_SORTS, "FOLLOWER_COUNT"),
]

IG_FLAGS = [
    *_common_head(None),
    _list_flag("hashtag", "complete hashtag, matched exactly as given (case and leading # included)",
               cap=HASHTAGS_MAX),
    _list_flag("contact", "has a contact in channel", IG_CONTACTS),
    *_range("follower-count", "followers"),
    *_range("engagement-rate", "engagement rate", kind="float", max_value=ENGAGEMENT_MAX),
    *_common_tail(IG_SORTS, "FOLLOWER_COUNT"),
]

SP_FLAGS = [
    *_common_head("see `boost shopee-creator filter-options` (ID TH PH VN MY)"),
    _list_flag("category", "promotion category id from filter-options"),
    Flag("--orange-tick-kol", "only orange-tick KOLs (true) or only others (false)", choices=BOOLS, metavar="BOOL"),
    Flag("--good-fulfillment", "only creators with good fulfillment (true) or only others (false)", choices=BOOLS,
         metavar="BOOL"),
    *_range("follower-count", "followers"),
    *_range("gmv", "30-day GMV in local currency"),
    *_range("order-count", "30-day orders"),
    *_range("click-count", "30-day clicks"),
    *_common_tail(SP_SORTS, "GMV"),
]


# --- request body ------------------------------------------------------------

def _values(opts, dest: str, flag: str, *, upper: bool = False, allowed: tuple | None = None,
            cap: int = LIST_MAX) -> list[str] | None:
    raw = opts.get(dest) or []
    out: list[str] = []
    for v in raw:
        out.extend(p.strip() for p in str(v).split(",") if p.strip())
    if upper:
        out = [v.upper() for v in out]
    if not out:
        if raw:
            # a filter that came out empty must not turn into a broader search
            raise UsageError(f"{flag} was given but holds no value", [f"Drop {flag} to search without it"])
        return None
    if allowed:
        bad = [v for v in out if v not in allowed]
        if bad:
            raise UsageError(f"unsupported {flag} value(s): {', '.join(bad)}", [f"valid values: {' '.join(allowed)}"])
    if len(out) > cap:
        raise UsageError(f"at most {cap} {flag} values, got {len(out)}")
    return out


def _creator_ids(opts) -> list[str] | None:
    values = list(opts.get("creator") or [])
    path = opts.get("file")
    if path is not None:
        if not str(path).strip():
            raise UsageError("--file was given an empty path", ["Drop --file to search without an allow-list"])
        try:
            text = Path(path).expanduser().read_text(encoding="utf-8")
        except (OSError, RuntimeError) as e:  # RuntimeError: `~unknown-user` can't be expanded
            raise UsageError(f"cannot read --file {path}: {getattr(e, 'strerror', None) or e}") from None
        except UnicodeDecodeError:
            raise UsageError(f"--file {path} is not UTF-8 text", ["Save the creator id list as UTF-8, one id per line"]) from None
        values += [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    ids = _values({"ids": values}, "ids", "--creator", cap=CREATOR_IDS_MAX) if values else None
    if ids is None and (path is not None or opts.get("creator")):
        # an allow-list that came out empty must not turn into an unrestricted search
        raise UsageError("--creator / --file gave no creator_id", ["Drop them to search without an allow-list"])
    return ids


def _number(value, flag: str, *, kind: str, max_value=None):
    if value is None:
        return None
    if kind == "float":
        if not math.isfinite(float(value)):
            raise UsageError(f"{flag} must be a finite number")
        d = decimal.Decimal(repr(float(value)))
        if d.as_tuple().exponent < -2:
            raise UsageError(f"{flag} takes at most 2 decimals, got {value}", ["Percentages: 3.5 means 3.5%"])
        value = float(value)
    else:
        value = int(value)
    if value < 0:
        raise UsageError(f"{flag} must be at least 0, got {value}")
    if max_value is not None and value > max_value:
        raise UsageError(f"{flag} must be at most {max_value}, got {value}")
    return value


def _ranges(opts, body: dict, flags: list[Flag]) -> None:
    """Copy every --x-min / --x-max pair into body[x_min] / body[x_max]; min must not exceed max."""
    for f in flags:
        if not f.dest.endswith("_min"):
            continue
        base = f.dest[:-4]
        hi_flag = next(g for g in flags if g.dest == base + "_max")
        lo = _number(opts.get(f.dest), f.name, kind=f.kind, max_value=f.max)
        hi = _number(opts.get(hi_flag.dest), hi_flag.name, kind=hi_flag.kind, max_value=hi_flag.max)
        if lo is not None and hi is not None and lo > hi:
            raise UsageError(f"{f.name} ({lo}) is greater than {hi_flag.name} ({hi})")
        if lo is not None:
            body[f.dest] = lo
        if hi is not None:
            body[hi_flag.dest] = hi


def _text(opts, dest: str) -> str | None:
    value = opts.get(dest)
    return value if isinstance(value, str) and value.strip() else None


def _region(opts) -> str:
    value = (opts.get("region") or "").strip().upper()
    if not value:
        raise UsageError("--region is required")
    return value


def _common_body(opts, body: dict) -> None:
    for dest in ("keyword", "nickname"):
        if _text(opts, dest) is not None:
            body[dest] = opts[dest]
    ids = _creator_ids(opts)
    if ids:
        body["creator_ids"] = ids
    if opts.get("sort"):
        body["sort_by"] = opts["sort"]
    if opts.get("order"):
        body["sort_direction"] = opts["order"]


def youtube_body(opts) -> dict:
    body: dict = {"region": _region(opts)}
    _common_body(opts, body)
    lists = {
        "category_ids": _values(opts, "category", "--category"),
        "contact_channels": _values(opts, "contact", "--contact", upper=True, allowed=YT_CONTACTS),
        "follower_age_groups": _values(opts, "follower_age", "--follower-age", upper=True, allowed=YT_AGE_GROUPS),
        "follower_regions": _values(opts, "follower_region", "--follower-region", upper=True,
                                    allowed=YT_FOLLOWER_REGIONS),
        "follower_interest_ids": _values(opts, "follower_interest", "--follower-interest"),
        "follower_purchase_intent_ids": _values(opts, "follower_purchase_intent", "--follower-purchase-intent"),
    }
    body.update({k: v for k, v in lists.items() if v})
    if opts.get("video_type"):
        body["video_type"] = opts["video_type"]
    period = opts.get("period_days")
    if period is not None:
        if int(period) not in PERIOD_DAYS:
            raise UsageError(f"--period-days must be 90, 60 or 28, got {period}")
        body["period_days"] = int(period)
    if opts.get("follower_gender"):
        body["follower_gender"] = opts["follower_gender"]
    _ranges(opts, body, YT_FLAGS)
    if ("follower_gender_ratio_min" in body or "follower_gender_ratio_max" in body) and "follower_gender" not in body:
        raise UsageError("--follower-gender-ratio-min/max needs --follower-gender MALE|FEMALE")
    if (lists["follower_interest_ids"] or lists["follower_purchase_intent_ids"]) and body.get("period_days", 90) != 90:
        raise UsageError("--follower-interest / --follower-purchase-intent only work with --period-days 90")
    return body


def instagram_body(opts) -> dict:
    body: dict = {}
    _common_body(opts, body)
    hashtags = _values(opts, "hashtag", "--hashtag", cap=HASHTAGS_MAX)
    if hashtags:
        body["hashtags"] = hashtags
    contacts = _values(opts, "contact", "--contact", upper=True, allowed=IG_CONTACTS)
    if contacts:
        body["contact_channels"] = contacts
    _ranges(opts, body, IG_FLAGS)
    return body


def shopee_body(opts) -> dict:
    body: dict = {"region": _region(opts)}
    _common_body(opts, body)
    categories = _values(opts, "category", "--category")
    if categories:
        body["category_ids"] = categories
    for dest in ("orange_tick_kol", "good_fulfillment"):
        if opts.get(dest) is not None:
            body[dest] = opts[dest] == "true"
    _ranges(opts, body, SP_FLAGS)
    return body


# --- display -----------------------------------------------------------------

def _contacts(c: dict) -> str | None:
    pairs = [f"{x.get('channel')}:{x.get('value')}" for x in c.get("contacts") or []
             if isinstance(x, dict) and x.get("value")]
    return " | ".join(pairs) or None


def _categories(c: dict) -> str | None:
    names = [str(x.get("name") or x.get("category_id")) for x in c.get("categories") or [] if isinstance(x, dict)]
    return render.clip(common.joined(names), 60)


def youtube_row(c: dict) -> dict:
    perf = c.get("performance") or {}
    return {
        "creator_id": c.get("creator_id"), "handle": c.get("handle"), "nickname": render.clip(c.get("nickname"), 32),
        "region": c.get("region"), "followers": c.get("follower_count"), "avg_views": perf.get("avg_view_count"),
        "engagement_rate": perf.get("engagement_rate"), "categories": _categories(c), "contacts": _contacts(c),
    }


def instagram_row(c: dict) -> dict:
    perf = c.get("performance") or {}
    return {
        "creator_id": c.get("creator_id"), "handle": c.get("handle"), "nickname": render.clip(c.get("nickname"), 32),
        "followers": c.get("follower_count"), "engagement_rate": perf.get("engagement_rate"),
        "posts_30d": perf.get("post_count"), "hashtags": render.clip(common.joined(c.get("hashtags"), " "), 60),
        "contacts": _contacts(c),
    }


def _metric(exact, rng: dict | None, currency: str | None = None) -> str | None:
    unit = f" {currency}" if currency else ""
    if exact is not None:
        return f"{exact}{unit}"
    if not isinstance(rng, dict) or rng.get("min") is None:
        return None
    hi = "+" if rng.get("max_unbounded") or rng.get("max") is None else f"-{rng['max']}"
    return f"{rng['min']}{hi}{unit}"


def shopee_row(c: dict) -> dict:
    perf = c.get("performance") or {}
    return {
        "creator_id": c.get("creator_id"), "handle": c.get("handle"), "nickname": render.clip(c.get("nickname"), 32),
        "region": c.get("region"), "followers": c.get("follower_count"),
        "gmv_30d": _metric(perf.get("gmv"), perf.get("gmv_range"), perf.get("currency_code")),
        "orders_30d": _metric(perf.get("order_count"), perf.get("order_count_range")),
        "clicks_30d": perf.get("click_count"), "orange_tick": c.get("orange_tick_kol"),
        "good_fulfillment": c.get("good_fulfillment"), "categories": _categories(c), "contacts": _contacts(c),
    }


# --- handlers ----------------------------------------------------------------

@dataclass
class Platform:
    noun: str  # youtube-creator
    path: str  # /youtube-creators
    label: str  # YouTube
    flags: list[Flag]
    body: object  # opts -> dict
    row: object  # item -> dict
    mail_platform: str | None = None  # mail-task --platform, when its creator_id works there
    notes: list[str] = field(default_factory=list)


def _again(p: Platform, opts) -> str:
    parts = ["boost", f"{p.noun} search"]
    for f in p.flags:
        if f.dest in _PAGING or f.kind == "flag":
            continue
        value = opts.get(f.dest)
        for v in value if isinstance(value, list) else [value]:
            if v is None or v == "":
                continue
            parts += [f.name, shlex.quote(str(v))]
    return " ".join(parts)


def _call(cfg, method: str, path: str, p: Platform, **kw) -> dict:
    try:
        return api.request(cfg, method, path, **kw)
    except BoostError as e:
        text = str(e)
        if text.startswith("INVALID_ARGUMENT"):
            e.help_lines.append(f"Valid regions, category / interest ids and channels: "
                                f"`boost {p.noun} filter-options`")
        elif text.startswith("UPSTREAM_UNAVAILABLE"):
            e.help_lines.append("If it keeps failing, narrow the filters (region, ranges, categories) before retrying")
        raise


def search(p: Platform):
    def handler(cfg, opts, args):
        body = p.body(opts)
        body["limit"] = common.limit(opts, SEARCH_MAX_LIMIT)
        cursor = opts.get("cursor")
        items: list = []
        seen: set = set()
        total = None
        pages = 0
        while True:
            req = dict(body, cursor=cursor) if cursor else dict(body)
            # retry=False: a slow search that timed out server-side must not be resent three times
            env = _call(cfg, "POST", f"{p.path}:search", p, body=req, retry=False, timeout=SEARCH_TIMEOUT)
            data = env.get("data") if isinstance(env.get("data"), dict) else {}
            if total is None:
                total = data.get("total_count")
            for item in data.get("items") or []:
                key = item.get("creator_id") if isinstance(item, dict) else None
                if key is not None:
                    if key in seen:
                        continue
                    seen.add(key)
                items.append(item)
            pages += 1
            page = env.get("page") or {}
            cursor = page.get("next_cursor") if page.get("has_more", True) else None
            if not opts.get("all") or not cursor or pages >= SEARCH_ALL_MAX_PAGES:
                break
            time.sleep(SEARCH_PACE)
        if opts.get("json"):
            common.dump_json({"items": items, "total_count": total, "next_cursor": cursor,
                              "has_more": bool(cursor)})
            return 0
        noun = p.noun.replace("-", "_") + "s"
        hints = [f"{total} creators match these filters" if total is not None else ""]
        if cursor:
            base = _again(p, opts)
            if opts.get("all") and pages >= SEARCH_ALL_MAX_PAGES:
                hints.append(f"Stopped after {pages} pages; continue with `{base} --all --cursor {cursor}`")
            else:
                hints.append(f"More: `{base} --cursor {cursor}` (or add --all)")
            hints.append("Pages can repeat or skip a creator (data refreshes daily) — dedupe by creator_id")
        if not items:
            render.emit_empty(noun, "no creator matches these filters",
                              [*hints, f"Loosen the filters; valid values: `boost {p.noun} filter-options`"])
            return 0
        render.emit_table(noun, [p.row(c) for c in items], list(p.row({}).keys()))
        if p.mail_platform:
            hints.append(f"Email them: `boost mail-task precheck --platform {p.mail_platform} --creator <creator_id> "
                         "--sender <mail_sender_id>` (creator_id works as-is)")
        hints += p.notes
        hints.append("Add --json for the full creator objects (audience, all metrics, every contact)")
        render.emit_help(hints)
        return 0
    return handler


def _flatten(nodes, parent=None, level=1) -> list[dict]:
    rows = []
    for n in nodes or []:
        if not isinstance(n, dict):
            continue
        rows.append({"category_id": n.get("category_id"), "name": n.get("name"), "parent_id": parent, "level": level})
        rows.extend(_flatten(n.get("children"), n.get("category_id"), level + 1))
    return rows


def filter_options(p: Platform):
    def handler(cfg, opts, args):
        data = _call(cfg, "GET", f"{p.path}/filter-options", p).get("data") or {}
        if opts.get("json"):
            common.dump_json(data)
            return 0
        rest: dict = {}
        for key, value in data.items():
            if key == "categories":
                render.emit_table("categories", _flatten(value), ("category_id", "name", "parent_id", "level"))
            elif isinstance(value, list) and value and all(isinstance(x, dict) for x in value):
                fields: list[str] = []
                for x in value:
                    fields += [k for k in x if k not in fields]
                render.emit_table(key, value, fields)
            elif key == "pagination" and isinstance(value, dict):
                rest["max_limit"] = value.get("max_limit")
            else:
                rest[key] = value
        if rest:
            render.emit_detail("options", rest)
        names = {f.name for f in p.flags}
        how = [x for x, flag in (("category ids with --category", "--category"), ("channels with --contact", "--contact"),
                                 ("countries with --region", "--region"), ("sort fields with --sort", "--sort"))
               if flag in names]
        hints = [f"Use these values in `boost {p.noun} search`: {', '.join(how)}"]
        if p.noun == "youtube-creator":
            hints.append("--follower-interest / --follower-purchase-intent take the ids above and need --period-days 90")
        render.emit_help(hints)
        return 0
    return handler


PLATFORMS = [
    Platform("youtube-creator", "/youtube-creators", "YouTube", YT_FLAGS, youtube_body, youtube_row, "YOUTUBE",
             ["engagement_rate and ratios are percentages; null = unknown, 0 is a real value"]),
    Platform("instagram-creator", "/instagram-creators", "Instagram", IG_FLAGS, instagram_body, instagram_row,
             "INSTAGRAM", ["Instagram creators have no country filter; engagement_rate is a percentage"]),
    Platform("shopee-creator", "/shopee-creators", "Shopee", SP_FLAGS, shopee_body, shopee_row, None,
             ["gmv_30d / orders_30d show a range (min-max, + = no upper bound) when the exact number is unknown"]),
]

_EXAMPLES = {
    "youtube-creator": [
        "boost youtube-creator search --region US --follower-count-min 10000 --contact EMAIL --limit 50",
        "boost youtube-creator search --region GB --category 1001 --engagement-rate-min 2.5 --sort AVG_VIEW_COUNT",
    ],
    "instagram-creator": [
        "boost instagram-creator search --hashtag '#skincare' --contact EMAIL --follower-count-min 5000",
        "boost instagram-creator search --keyword beauty --sort ENGAGEMENT_RATE --limit 100",
    ],
    "shopee-creator": [
        "boost shopee-creator search --region ID --orange-tick-kol true --gmv-min 1000000",
        "boost shopee-creator search --region TH --category 100 --sort ORDER_COUNT --all",
    ],
}

COMMANDS = []
for _p in PLATFORMS:
    COMMANDS += [
        Command(
            path=f"{_p.noun} search",
            summary=f"Search {_p.label} creators by filters: followers, metrics, contact channels "
                    "(company-scoped, no --shop; results include plain-text contacts)",
            handler=search(_p),
            flags=list(_p.flags),
            examples=_EXAMPLES[_p.noun],
        ),
        Command(
            path=f"{_p.noun} filter-options",
            summary=f"Values {_p.label} creator search accepts: "
                    + ("countries, categories, follower interests / age groups / countries, contact channels, "
                       "sort fields" if _p.noun == "youtube-creator" else
                       "contact channels, sort fields" if _p.noun == "instagram-creator" else
                       "countries with currency, promotion categories, sort fields") + ", max page size",
            handler=filter_options(_p),
            examples=[f"boost {_p.noun} filter-options"],
        ),
    ]

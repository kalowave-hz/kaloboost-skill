"""Content for the no-args home view.

The SKILL.md next to this package mirrors this command table — keep both
in sync when commands change.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

from . import __version__, onboarding, toon
from .config import DEFAULT_BASE_URL, Config

DESCRIPTION = (
    "Kaloboost creator outreach for TikTok Shop sellers — shops, creator lookup, YouTube / Instagram / Shopee creator search, outreach tasks "
    "(read, send, cancel), creator chat, collaborations, samples, content, affiliate orders, shop orders and returns, product details, coupons, promotions, product diagnoses, platform campaigns, open collaboration settings, sample rules and products, shop / product / SKU performance, change events, webhooks"
)

# (command, what) — the `what` column is deliberately terse; details live in --help
COMMAND_TABLE = [
    ("boost capabilities", "which features are open for this key; creator regions; rate limits"),
    ("boost shops", "bound shops → shop_id for --shop; per-shop capabilities"),
    ("boost creator resolve <@handle|user_id...>", "TikTok creator → creator_oecuid (≤100); --region"),
    ("boost creator get <creator_oecuid...>", "profile, contact email/phone, followers, GMV band; --region"),
    ("boost creator changes", "creators of a region whose profile or metrics changed; --since"),
    ("boost resolve-job create|get|results", "async resolve of up to 10,000 handles / user ids"),
    ("boost youtube-creator|instagram-creator|shopee-creator search", "find creators by filters: followers, metrics, contact channels (no --shop); --region (not Instagram)"),
    ("boost youtube-creator|instagram-creator|shopee-creator filter-options", "countries, categories, interests, contact channels, sort fields the search accepts"),
    ("boost outreach list", "outreach tasks + send progress; --since"),
    ("boost outreach get <task_id>", "schedule, invitation products, commission"),
    ("boost outreach recipients <task_id>", "per-creator send result and failure reason"),
    ("boost outreach templates", "DM / invitation templates; --method"),
    ("boost outreach products", "products usable in a DM card / invitation (selectable); --method"),
    ("boost outreach upload-image <path>", "JPG/PNG → image_id for DM image segments"),
    ("boost outreach create <creator_oecuid...>", "send a DM / target invitation, content inline or template [write, --yes]"),
    ("boost outreach create-template", "save a DM / invitation template in Kaloboost [write, --yes]"),
    ("boost outreach cancel <task_id>", "stop what is not sent yet [write, --yes]"),
    ("boost invite-group list|get", "targeted invitation groups of a shop: status, can_merge, products"),
    ("boost invite-merge precheck", "deduplicated creator count, single-group limit, mergeability of 2+ groups"),
    ("boost invite-merge list|get|skipped", "merge task progress, per-group outcomes, skipped creators"),
    ("boost invite-merge create|cancel", "merge groups into --target and cancel sources; cancel a task [write, --yes]"),
    ("boost mail-sender providers|list|get|running-tasks", "company email senders, quota, and in-flight tasks (no --shop)"),
    ("boost mail-sender verify|bind|update|unbind", "verify / bind / edit / unbind SMTP email sender [write, --yes]"),
    ("boost mail-attachment upload|download-url|delete", "upload email FILE/IMAGE (<=10MB via gateway), signed URL, delete"),
    ("boost mail-template list|get|create|update|delete", "company email templates (body_text / body_html / body_slate)"),
    ("boost mail-task precheck|preview|create", "email outreach precheck, ${handle} preview, create task [write, --yes]"),
    ("boost mail-task list|get|recipients|content|pause|resume|cancel", "email tasks, recipient_email status, sent content, pause/resume/cancel"),
    ("boost chat list", "chat conversations with creators, unread counts; --status UNREAD|UNREPLIED|…"),
    ("boost chat messages <conversation_id>", "messages of a conversation, sender role"),
    ("boost chat open <creator_oecuid>", "get or start the conversation with a creator → conversation_id"),
    ("boost chat send <conversation_id>", "reply: text, image, product / invitation / sample card [write, --yes]"),
    ("boost chat upload-image <path>", "JPG/PNG/GIF/WebP → url, width, height for chat images"),
    ("boost chat read <conversation_id...>", "mark conversations read (1-20); acts at once, no --yes"),
    ("boost chat status <conversation_id> --action", "star / unstar / archive; acts at once, no --yes"),
    ("boost chat counts", "unread / unreplied / archived conversation counts"),
    ("boost collab list", "collaboration records: cooperate_status, outreach_result; --since"),
    ("boost collab get <id>", "one collaboration record"),
    ("boost sample list", "sample requests: status, product, commission, content counts; --since --status"),
    ("boost sample get <id>", "SKUs, fulfillment, status timeline"),
    ("boost sample contents <id>", "videos/lives posted for a sample: views, likes, orders"),
    ("boost sample review <id> --decision", "approve / reject a PENDING sample application on TikTok [write, --yes]"),
    ("boost content list", "creator videos/lives of a shop with metrics; --creator --published-from"),
    ("boost content get <id>", "one video/live: sample & collaboration links, metrics"),
    ("boost order list", "affiliate orders only, by order time; --from --to (≤90 days)"),
    ("boost shop-order list", "all orders of a shop: status, ship-by deadline, buyer paid; --from|--updated-from --status"),
    ("boost shop-return list", "returns / refunds of a shop, seller to-dos; --status --type --order (--limit 10-50)"),
    ("boost coupon list|get", "seller coupons of a shop: status, claim/redemption window, discount, usage (read-only)"),
    ("boost promotion list|get", "seller promotions of a shop: type, status, window, activity prices"),
    ("boost product get <product_id>", "one product: title, status, category, package, attributes, SKUs (price, sellable stock)"),
    ("boost product diagnose", "TikTok listing diagnoses of 1-200 products: quality, issues, suggestions"),
    ("boost campaign groups|list|get", "TikTok platform campaigns a shop can join: eligibility, benefits, fees (read-only)"),
    ("boost campaign registered|counts", "platform campaigns the shop registered for, review counts"),
    ("boost open-collab settings|sample-rules", "open collaboration auto-add / commission; free-sample rules of 1-200 products"),
    ("boost open-collab list", "products in open collaboration: commission rate, status, price, creators"),
    ("boost open-collab settings set", "change auto-add + default commission of open collaboration [write, --yes]"),
    ("boost open-collab sample-rule set <id>", "activate / deactivate a product's free-sample rule [write, --yes]"),
    ("boost open-collab add <id>", "put one product into open collaboration with a commission rate [write, --yes]"),
    ("boost open-collab remove <id>", "remove a product — effective midnight shop time, can't be undone [write, --yes]"),
    ("boost shop-performance", "TikTok Shop Analytics: GMV, orders, buyers, traffic; --from --to (≤90 days, --to exclusive)"),
    ("boost product-performance|sku-performance", "product / SKU sales ranking (TikTok official numbers); --sort --status"),
    ("boost shop-auth create", "authorization link for the shop owner: new shop --region, re-authorize --shop"),
    ("boost jump-link", "sign-in link to the Kaloboost website for ACCOUNT_NOT_ELIGIBLE accounts: bind a shop there"),
    ("boost attribution list", "affiliate attribution per order line; --creator --order --since"),
    ("boost attribution get <id>", "one attribution record: amounts, settlement"),
    ("boost event list", "change events (outreach, collab, sample, chat message); --types --since"),
    ("boost webhook list", "push endpoints for change events"),
    ("boost webhook create|update|rotate-secret|test|replay", "manage push endpoints [write, --yes]"),
    ("boost config", "show/set key (shared with kalo), default shop, endpoint"),
]

CONVENTIONS = [
    "Shop-level commands need --shop <shop_id> from `boost shops` (or `boost config set --shop`)",
    "Lists take --limit (1-100; creator search 1-200) --cursor --all; follow the `More:` hint to page, it repeats the needed flags",
    "--since/--from/--to take 30m | 24h | 7d | yyyy-MM-dd | ISO 8601 UTC",
    "Creator commands are per market: --region US (default) GB ID TH VN PH MY SG JP MX BR DE ES FR IT NL IE PL",
    "[write] commands only print the request; add --yes to send it after the user confirms",
    "Run `boost <command> --help` for per-command flags and examples",
]


def bin_path() -> str:
    found = shutil.which("boost")
    path = found or sys.argv[0] or "boost"
    home = str(Path.home())
    if path.startswith(home):
        path = "~" + path[len(home):]
    return path


def auth_line(cfg: Config) -> str:
    if cfg.authed:
        return f"auth: ok (key …{cfg.api_key[-4:]})" if len(cfg.api_key) > 4 else "auth: ok"
    return "auth: not configured — no query will run until a key is set (see setup below)"


def home_text(cfg: Config) -> str:
    lines = [
        f"bin: {bin_path()} (boost {__version__})",
        f"description: {DESCRIPTION}",
        auth_line(cfg),
    ]
    env = "" if cfg.base_url == DEFAULT_BASE_URL else f" · endpoint {cfg.base_url}"
    lines.append(f"defaults: shop {cfg.shop or '(none — pass --shop)'}{env}")
    if not cfg.authed:
        lines.append("")
        lines.append(f"setup[{len(onboarding.SETUP_LINES)}]:")
        lines.extend(f"  {ln}" for ln in onboarding.SETUP_LINES)
    lines += [
        "",
        toon.tabular("commands", [{"command": c, "what": w} for c, w in COMMAND_TABLE], ["command", "what"]),
        "",
        f"help[{len(CONVENTIONS)}]:",
    ]
    lines.extend(f"  {c}" for c in CONVENTIONS)
    return "\n".join(lines)

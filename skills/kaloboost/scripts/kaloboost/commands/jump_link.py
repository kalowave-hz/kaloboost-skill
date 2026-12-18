"""`boost jump-link` — a short-lived link that opens the Kaloboost website signed in as this key's account.

For accounts the OpenAPI won't serve yet (no Kaloboost account, not on a paid Enterprise plan): the user
opens the link in their own browser, lands in Kaloboost without a password (an account is created on first
use), and binds a shop there. Served by the Kalodata gateway itself, outside /openapi/v1.
"""

from __future__ import annotations

import dataclasses
import urllib.parse

from .. import api, render
from ..core import Command
from ..errors import BoostError
from . import common

JUMP_LINKS_BASE = "/api/sso/kaloboost"

# Shown in the MCP tool description too (MCP returns raw JSON, so the CLI's help lines never reach it).
SUMMARY = (
    "Link that opens the Kaloboost website signed in as this key's account, no password (account created on "
    "first use) — for accounts the API won't serve yet (ACCOUNT_NOT_ELIGIBLE); the user binds a shop there. "
    "It is a login credential for ~15 minutes and can be opened repeatedly: send it only to the account owner "
    "in a private chat, never to a group; if their browser shows a different Kaloboost account, they sign out "
    "and reopen it before binding"
)

RATE_LIMIT_HINT = ("At most 20 links per hour for this account — resend the link you already gave the user "
                   "(valid until its expires_at) instead of making a new one")


def _gateway_cfg(cfg):
    """Same host as the OpenAPI base URL, but the gateway's own path instead of /openapi/v1."""
    parts = urllib.parse.urlsplit(cfg.base_url)
    return dataclasses.replace(cfg, base_url=f"{parts.scheme}://{parts.netloc}{JUMP_LINKS_BASE}")


def create(cfg, opts, args):
    try:
        # never resent on a timeout / 5xx: a lost response may already have issued a valid login link
        env = api.request(_gateway_cfg(cfg), "POST", "/jump-links", retry=False)
    except BoostError as e:
        if str(e).startswith("RATE_LIMITED"):
            e.help_lines = [RATE_LIMIT_HINT]
        elif e.kind == "network":
            # the shared client's 5xx / timeout hints are about shops and TikTok — not this endpoint
            e.help_lines = ["Not retried automatically (a lost answer may still have made a link) — run it once "
                            "more after a few seconds; an unused link simply expires"]
        raise
    data = env.get("data")
    if not isinstance(data, dict) or not all(
            isinstance(data.get(k), str) and data[k].strip() for k in ("url", "expires_at")):
        raise BoostError("Kaloboost answered without a link (missing url / expires_at)", kind="api",
                         help_lines=["Retry once shortly; if it repeats, tell the user and stop"])
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("jump_link", {"url": data.get("url"), "expires_at": data.get("expires_at")})
    render.emit_help([
        "Send the link to the user: they open it in their own browser (phone or computer) and land in Kaloboost "
        "signed in as this key's account — no password; a Kaloboost account is created on first use",
        "No shop bound yet: a bind-shop window opens on that page — they pick the market and authorize there. "
        "Shops already bound: they add more under shop management",
        "If the page shows a different Kaloboost account (the browser was already signed in), they sign out "
        "and open the link again before binding — otherwise the shop lands in the wrong account",
        "Valid until expires_at and can be opened more than once until then; it signs in as this account, so "
        "send it only to the account owner in a private chat, never to a group chat",
        "After they say the shop is bound, run `boost shops`. If it answers ACCOUNT_NOT_ELIGIBLE, the API can't "
        "confirm the binding: follow the failing item it names and ask the user to check the shop list on the "
        "website; don't loop",
    ])
    return 0


COMMANDS = [
    Command(
        path="jump-link",
        summary=SUMMARY,
        handler=create,
        examples=["boost jump-link"],
    ),
]

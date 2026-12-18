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
from . import common

JUMP_LINKS_BASE = "/api/sso/kaloboost"


def _gateway_cfg(cfg):
    """Same host as the OpenAPI base URL, but the gateway's own path instead of /openapi/v1."""
    parts = urllib.parse.urlsplit(cfg.base_url)
    return dataclasses.replace(cfg, base_url=f"{parts.scheme}://{parts.netloc}{JUMP_LINKS_BASE}")


def create(cfg, opts, args):
    env = api.request(_gateway_cfg(cfg), "POST", "/jump-links")
    data = env.get("data") or {}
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
        "and open the link again",
        "Valid until expires_at and can be opened more than once until then; it signs in as this account, so "
        "send it only to the account owner, never to a group chat",
        "After they say the shop is bound, run `boost shops`. If it still answers ACCOUNT_NOT_ELIGIBLE, the "
        "shop is bound on the website but this API needs a paid Enterprise plan — tell the user; don't loop",
    ])
    return 0


COMMANDS = [
    Command(
        path="jump-link",
        summary="Link that opens the Kaloboost website signed in as this key's account (bind a shop there; "
                "for accounts the API won't serve yet)",
        handler=create,
        examples=["boost jump-link"],
    ),
]

"""Command registry: every noun module contributes Command objects."""

from __future__ import annotations

from ..core import Command
from . import (
    account, attribution, campaign, chat, collab, content, creator, creator_search, event, invite_merge, jump_link, mail, meta, order, outreach, resolve_job,
    sample, shop_analytics, shop_auth, shop_order, shop_promotion, webhook,
)

COMMANDS: list[Command] = []
for _mod in (
    account, creator, creator_search, resolve_job, outreach, invite_merge, mail, chat, collab, sample, content, order, shop_order, shop_auth, jump_link, shop_promotion, campaign, shop_analytics, attribution,
    event, webhook, meta,
):
    COMMANDS.extend(_mod.COMMANDS)

# noun -> default subcommand when invoked bare (content first: `boost sample` == list)
DEFAULT_SUB = {
    "outreach": "list",
    "invite-group": "list",
    "invite-merge": "list",
    "mail-sender": "list",
    "mail-template": "list",
    "mail-task": "list",
    "chat": "list",
    "collab": "list",
    "sample": "list",
    "content": "list",
    "order": "list",
    "shop-order": "list",
    "shop-return": "list",
    "shop-auth": "create",
    "coupon": "list",
    "promotion": "list",
    "campaign": "groups",
    "open-collab": "settings",
    "attribution": "list",
    "event": "list",
    "webhook": "list",
    "config": "show",
    "youtube-creator": "search",
    "instagram-creator": "search",
    "shopee-creator": "search",
}

ALIASES = {
    "caps": "capabilities",
    "shop": "shops",
    "creators": "creator",
    "chats": "chat",
    "collaboration": "collab",
    "collaborations": "collab",
    "samples": "sample",
    "contents": "content",
    "orders": "order",
    "shop-orders": "shop-order",
    "shop-returns": "shop-return",
    "coupons": "coupon",
    "promotions": "promotion",
    "campaigns": "campaign",
    "open-collaboration": "open-collab",
    "attributions": "attribution",
    "events": "event",
    "webhooks": "webhook",
    "mail-senders": "mail-sender",
    "mail-attachments": "mail-attachment",
    "mail-templates": "mail-template",
    "mail-tasks": "mail-task",
    "invite-groups": "invite-group",
    "invitation-group": "invite-group",
    "invitation-groups": "invite-group",
    "invite-merges": "invite-merge",
    "invitation-group-merge": "invite-merge",
    "invitation-group-merges": "invite-merge",
    "youtube-creators": "youtube-creator",
    "yt-creator": "youtube-creator",
    "yt-creators": "youtube-creator",
    "instagram-creators": "instagram-creator",
    "ig-creator": "instagram-creator",
    "ig-creators": "instagram-creator",
    "shopee-creators": "shopee-creator",
}

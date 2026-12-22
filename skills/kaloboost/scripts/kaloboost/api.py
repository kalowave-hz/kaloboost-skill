"""HTTP client for the Kaloboost OpenAPI: retries, envelope handling, error translation.

Success bodies are `{"data": ..., "page": {...}, "request_id": ...}`; failures are
`{"error": {"code", "message", "details": [{"field", "reason"}]}, "request_id"}`.
Requests go through KaloData's gateway (data-service), which rejects a bad key
itself with a flat `{"code", "message", "request_id"}` body, and may answer in
the KaloData `{"success", "code", "message", "data"}` envelope — all are
accepted. Never leaks raw upstream errors to stdout — everything becomes a
BoostError with an actionable suggestion.
"""

from __future__ import annotations

import json
import random
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from . import __version__
from .config import Config
from .errors import BoostError
from .onboarding import NO_KEY_MESSAGE, SETUP_LINES

_RETRIES = 3
_MAX_RETRY_AFTER = 10.0  # seconds; longer waits are surfaced instead of slept through

AUTH_HELP = SETUP_LINES


class _Retryable(Exception):
    def __init__(self, message: str, wait: float | None = None):
        super().__init__(message)
        self.wait = wait


def _require_auth(cfg: Config) -> None:
    if not cfg.api_key:
        raise BoostError(NO_KEY_MESSAGE, kind="auth", help_lines=AUTH_HELP)


def _headers(cfg: Config, has_body: bool) -> dict:
    h = {
        # kaloboost.com's Cloudflare answers 403 / error 1010 to urllib's default UA
        "User-Agent": f"boost/{__version__}",
        "Accept": "application/json",
        "secret-key": cfg.api_key,
        "source-type": "SKILL",
        "skill-version": __version__,
    }
    if has_body:
        h["Content-Type"] = "application/json;charset=UTF-8"
    return h


def _do_request(url: str, data: bytes | None, headers: dict, timeout: float, method: str):
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(), resp.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError) as e:
        raise _Retryable(str(e)) from e


def _parse(raw: bytes):
    try:
        body = json.loads(raw) if raw else None
    except json.JSONDecodeError:
        return None
    return body if isinstance(body, dict) else None


def _retry_after(headers) -> float:
    try:
        return max(1.0, float(headers.get("Retry-After") or 1))
    except (TypeError, ValueError):
        return 1.0


def _gateway_error(body: dict) -> dict:
    """KaloData-envelope failure -> Boost error shape."""
    return {"code": str(body.get("code") or "GATEWAY_ERROR"), "message": body.get("message"), "details": []}


def _unwrap(body: dict) -> dict:
    """Normalize a success body to the Boost envelope {data, page, request_id}."""
    if "success" in body and "error" not in body:
        inner = body.get("data")
        if isinstance(inner, dict) and "data" in inner and ("page" in inner or "request_id" in inner):
            return inner
        return {"data": inner}
    return body


def _submission(err: dict) -> str | None:
    """Chat writes say whether TikTok got the request: NOT_SUBMITTED / OUTCOME_UNKNOWN."""
    for d in err.get("details") or []:
        if isinstance(d, dict) and d.get("field") == "submission":
            return d.get("reason")
    return None


def multipart(fields: dict[str, str], file_field: str, file_name: str, data: bytes, content_type: str) -> tuple[bytes, str]:
    """-> (body, Content-Type header) for one file plus plain form fields."""
    boundary = "boost-" + uuid.uuid4().hex
    parts = []
    for name, value in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    safe = file_name.replace('"', "_").replace("\r", "_").replace("\n", "_")
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{safe}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n".encode() + data + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _reason(err: dict) -> tuple[str | None, str | None]:
    details = err.get("details") or []
    first = details[0] if details and isinstance(details[0], dict) else {}
    return first.get("field"), first.get("reason")


_CURSOR_HELP = (
    "Drop --cursor and start again from the first page. A cursor only works with the exact "
    "filters it was issued with (the `More:` hint repeats them), and expires after 24h"
)

_SHOP_HINTS = {
    "COMPANY_NOT_BOUND": "The company this key belongs to has no Kaloboost account — Kaloboost data is unavailable for it",
    "OPERATOR_NOT_FOUND": "No member with this account in the company — without --operator the key's own account is used; "
    "ask the user which member (login email or '+CC NUMBER') should run it",
    "OPERATOR_DISABLED": "This --operator member is disabled in Kaloboost; pick another member",
    "SHOP_NOT_ASSIGNED_TO_USER": "This --operator member is not assigned to --shop; pick a member who manages the shop",
}

_CHANNEL_HINTS = {
    "SHOP_NOT_API_AUTHORIZED": "Ask the merchant to (re)authorize TikTok Shop Open API for this shop: "
    "`boost shop-auth create --shop <SHOP_ID>` gives a link for the shop owner; don't retry until they have",
    "MSG_TYPE_NOT_AVAILABLE": "This shop can't send this kind of chat message — send text or another card instead, "
    "don't retry the same type",
    "SHOP_NOT_CONNECTED": "The shop's TikTok authorization is not usable — reauthorize it in Kaloboost; don't retry",
    "SHOP_CREDENTIAL_UNAVAILABLE": "The shop has neither a usable cookie session nor an active TikTok API "
    "authorization — ask the merchant to re-authorize it in Kaloboost (`boost shop-auth create --shop <SHOP_ID>` "
    "gives the link); retry once authorization is back",
    "SHOP_NOT_IN_COMPANY": "The shop is no longer bound to this company — check `boost shops`",
    "SUBSCRIPTION_PATH_DENIED": "The company's Kaloboost plan does not include outreach via API — a Kaloboost "
    "Enterprise plan is required; contact Kaloboost",
    "PACKAGE_LIMIT_REACHED": "Outreach quota for this period is used up — send to fewer creators or wait for the next period",
    "NO_ELIGIBLE_RECIPIENTS": "Every creator was already invited (duplicates removed) — nothing to send; pick other creators",
    "PRODUCT_NOT_IN_SHOP": "A --products id does not belong to --shop",
    "PRODUCT_NOT_FOUND": "A --products id is unknown to the shop's product data; check it, or retry later for new products",
    "UNSUPPORTED": "Use --method TIKTOK_DM or TIKTOK_TARGET_COLLABORATION",
    "PRODUCTS_UNAVAILABLE": "The shop can't list products for this channel now — send a text-only DM, or ask the merchant "
    "to check the shop's authorization in Kaloboost",
    "REGION_NOT_SUPPORTED": "This shop's market is not supported for this API — the merchant handles it in TikTok Seller "
    "Center; don't retry",
    "SCOPE_MISSING": "This shop's authorization lacks a permission this needs — ask the shop owner to re-authorize: "
    "`boost shop-auth create --shop <SHOP_ID>` gives the link; don't retry until they have",
    "SHOP_QUOTA_EXCEEDED": "The company's plan has reached its shop limit, so no new shop can be bound — to re-authorize "
    "an already bound shop, pass --shop <SHOP_ID> instead of --region",
    "NO_CHANNEL_APPLY_ID": "This sample record has no TikTok application id — it can only be handled in TikTok Seller Center",
    "AGENCY_APPLICATION": "An agency applied on the creator's behalf — sellers can't review those through the API; "
    "handle it in TikTok Seller Center",
    "NOT_APPROVABLE": "TikTok won't let this application be approved (e.g. sample stock quota used up) — reject it "
    "or top up stock; tell the user",
    "IMAGE_REQUIRES_COOKIE": "Images need the merchant to re-authorize the shop in the Kaloboost console — send text only "
    "for now; never ask the user for cookies or tokens",
}

_CONTENT_HINTS = {
    "PLACEHOLDER_INVALID": "Write the creator placeholder as ${handle} (no @ in front); invite names can't hold any placeholder",
    "CONTACT_INVALID": "Ask the user for the merchant's real contact of a type this market accepts — never make one up",
    "PRODUCT_NOT_AVAILABLE": "Use only selectable=true ids from `boost outreach products --shop <SHOP_ID> --method <METHOD>`",
    "COMMISSION_INVALID": "Commission is a ratio from 0.01 to 0.80 with at most 4 decimals: 15% is 0.15",
    "SENSITIVE_WORD": "The text hits a TikTok sensitive word — reword it",
    "INVITE_NAME_INVALID": "Invite name: 1-26 characters, no placeholder",
    "INVITE_MESSAGE_INVALID": "Invite message: 1-500 characters, no emoji",
    "SEGMENT_TOO_LONG": "DM text: at most 1950 characters per --text (sync DM: 2000)",
    "SEGMENT_COUNT_EXCEEDED": "DM: at most 5 segments (--text, --image, --card together)",
    "IMAGE_COUNT_EXCEEDED": "DM: at most 3 --image",
    "CONTENT_REQUIRED": "Give at least one non-blank --text",
    "IMAGE_REQUIRES_COOKIE": _CHANNEL_HINTS["IMAGE_REQUIRES_COOKIE"],
    "EXPIRE_AT_INVALID": "The invitation expiry is no longer valid — use --expire 7d",
}

_CONTENT_ROOTS = ("content", "dm", "invitation.invite", "invitation.contacts", "invitation.sync_dm", "products")

_CONFLICT_HINTS = {
    "DIFFERENT_REQUEST_BODY": "This key was already used for a different request — drop --idempotency-key "
    "(or use a new --external-id) to start a new operation",
    "IN_PROGRESS": "The first attempt with this key is still running (large outreach tasks take 1-3 minutes) — "
    "rerun the same command with the same key every 15-30s, for up to ~6.5 minutes; a new key could run it twice",
    "EXTERNAL_ID_IN_USE": "This --external-id already created a task — it exists: look for it with "
    "`boost outreach list --shop <SHOP_ID> --since 1d`; for a new task use a new --external-id",
}


# Why TikTok refused a text-with-image / text-with-products chat card (some shops say why). Each needs a different next step.
_CHAT_CARD_REJECTIONS = {
    "MESSAGE_QUOTA_EXCEEDED": "The shop has used up today's allowance for this kind of card — try again tomorrow; "
                              "don't retry now",
    "CONTENT_RISK": "TikTok's content check refused the text or image — change the content before sending again",
    "CREATOR_NOT_REPLIED": "The shop already sent this creator several messages without a reply — wait for the creator "
                           "to reply; don't resend",
    "CREATOR_BLOCKED_SHOP": "This creator has blocked the shop — no message can reach them; don't retry",
    "SHOP_BLOCKED_CREATOR": "The shop has blocked this creator — unblock them in TikTok Shop first; don't retry",
    "CREATOR_NOT_ELIGIBLE": "This creator doesn't meet the shop's own conditions for receiving messages; don't retry",
    "CREATOR_FOLLOWERS_OVER_LIMIT": "This creator has more followers than the shop may message; don't retry",
    "CREATOR_NOT_REACHABLE": "TikTok couldn't deliver to this creator and gave no reason — tell the user; don't loop",
}


# Failing items the website can fix without the API: `boost jump-link` signs the user in (creating the
# account if needed) so they can bind a shop there.
_JUMP_LINK_FIELDS = ("kaloboost_account", "enterprise_subscription")
_JUMP_LINK_HINT = ("To bind a shop or open Kaloboost now: run `boost jump-link` and send the user that link — "
                   "it signs them in as this key's account (creating it if needed), no password")


# 403 ACCOUNT_NOT_ELIGIBLE with a single item naming a capability: the account itself is fine, one feature is not
# open to it. reason -> (what it means, what to do next).
_CAPABILITY_BLOCKS = {
    "PLAN_NOT_INCLUDED": (
        "the company's current Kaloboost plan does not include this feature — a Kaloboost Enterprise plan is "
        "required to call it; other features still work",
        "Don't retry. Tell the user clearly that this feature requires a Kaloboost Enterprise plan to call "
        "(unless the server's action line below specifies another plan); `boost capabilities` shows what this "
        "account can use (features outside the plan show as UNAVAILABLE)",
    ),
    "SHOP_BINDING_REQUIRED": (
        "this feature opens once the company has bound at least one shop, and it has none yet",
        "Bind a shop first — see *No shop bound yet* in SKILL.md. If `boost capabilities` shows `shop_authorization` "
        "as AVAILABLE/PILOT: ask the operating country, run `boost shop-auth create --region <CC>` and send that "
        "link. Otherwise the shop is bound on the Kaloboost website (`boost jump-link` signs the account owner in — "
        "it is a login, send it only to them in a private chat). Once `boost shops` lists the shop, rerun the "
        "original command",
    ),
}


def _not_eligible(text: str, err: dict) -> BoostError:
    """403 ACCOUNT_NOT_ELIGIBLE: details is a 3-item checklist (act on the first failing item), or a single
    item naming one capability (PLAN_NOT_INCLUDED / SHOP_BINDING_REQUIRED)."""
    for d in err.get("details") or []:
        if isinstance(d, dict) and d.get("reason") not in ("OK", "NOT_CHECKED"):
            block = _CAPABILITY_BLOCKS.get(str(d.get("reason")))
            if block:
                lines = [f"Blocked at {d.get('field')}: {d.get('reason')} — {block[0]}", block[1]]
            else:
                lines = [f"Blocked at {d.get('field')}: {d.get('reason')} — a new key will not help"]
            # only REQUIRED is something the user can fix on the website; DISABLED / CONTACT_SUPPORT need
            # Kaloboost support, and a sign-in link would contradict the server's own advice
            if d.get("field") in _JUMP_LINK_FIELDS and d.get("reason") == "REQUIRED":
                lines.append(_JUMP_LINK_HINT)
            if d.get("action"):
                lines.append(str(d["action"]))
            if d.get("url"):
                lines.append(f"Link: {d['url']}")
            return BoostError(text, kind="auth", help_lines=lines)
    return BoostError(text, kind="auth", help_lines=["The account behind this key is not eligible for Kaloboost OpenAPI yet"])


_SUBMISSION_HINTS = {
    "NOT_SUBMITTED": "Not sent to TikTok — once the cause is fixed, rerun the identical command with the same "
    "--idempotency-key",
    "OUTCOME_UNKNOWN": "It may already have been sent — don't retry; check `boost chat messages <conversation_id>` "
    "first, and never rerun it with a new --idempotency-key",
}


def _translate(status: int, err: dict, request_id: str | None, retry_after: float | None = None) -> BoostError:
    e = _translate_code(status, err, request_id, retry_after)
    e.submission = _submission(err)
    hint = _SUBMISSION_HINTS.get(e.submission)
    if hint:
        # OUTCOME_UNKNOWN overrides generic "retry shortly" advice: the message may be out already
        e.help_lines = [hint] if e.submission == "OUTCOME_UNKNOWN" else [hint, *e.help_lines]
    return e


def _translate_code(status: int, err: dict, request_id: str | None, retry_after: float | None = None) -> BoostError:
    code = str(err.get("code") or f"HTTP_{status}")
    message = str(err.get("message") or "").strip()
    field, reason = _reason(err)
    where = f" [{field}/{reason}]" if (field or reason) and code != "ACCOUNT_NOT_ELIGIBLE" else ""
    rid = f" (request_id {request_id})" if request_id else ""
    text = f"{code}{where}: {message or 'request failed'}{rid}"

    if code == "ACCOUNT_NOT_ELIGIBLE":
        return _not_eligible(text, err)
    if code == "INVALID_API_KEY" or (status == 401 and code.startswith(("HTTP_", "GATEWAY"))):
        return BoostError(
            text,
            kind="auth",
            help_lines=["The key is missing, wrong, expired, or disabled", *AUTH_HELP[:2]],
        )
    if code == "SHOP_NOT_AUTHORIZED":
        hint = _SHOP_HINTS.get(reason) or "Run `boost shops` for the shop ids this key can access (only ACTIVE, BOUND shops count)"
        return BoostError(text, kind="access", help_lines=[hint])
    if code == "RESOURCE_NOT_FOUND":
        return BoostError(
            text, kind="parameter",
            help_lines=["Check the id; shop data ids only exist within their own --shop, creator ids within their --region"],
        )
    if code == "PLATFORM_REJECTED" and reason == "CREATOR_LIMIT_EXCEEDED":
        return BoostError(
            text, kind="parameter",
            help_lines=["The merged group would exceed TikTok's per-group creator limit — precheck first with "
                        "`boost invite-merge precheck <invite_id...> --shop <SHOP_ID>` and merge fewer groups at a time"],
        )
    if code == "PLATFORM_REJECTED" and field == "channel_code" and reason == "NO_EFFECT":
        return BoostError(
            text, kind="parameter",
            help_lines=["TikTok took the review but reported it as not applied. Next step: rerun the same command ONCE "
                        "with a NEW idempotency key — the application's live TikTok state is read first, so a review "
                        "that did take effect is normally answered from that state (replayed=true / "
                        "SAMPLE_NOT_REVIEWABLE); the same decision sent again to an already handled application "
                        "changes nothing on TikTok",
                        "`boost sample get` can't confirm it sooner on this shop (it catches up only on the next "
                        "sync). NO_EFFECT again → stop and report the request_id"],
        )
    if code == "PLATFORM_REJECTED" and reason == "INVITE_STATUS_NOT_ONGOING":
        return BoostError(
            text, kind="parameter",
            help_lines=["A selected group is completed or canceling, so it cannot merge — check `can_merge` with "
                        "`boost invite-group list --shop <SHOP_ID>` and precheck a revised selection; don't retry the same set"],
        )
    if code == "PLATFORM_REJECTED" and reason in _CHAT_CARD_REJECTIONS:
        return BoostError(text, kind="parameter", help_lines=[_CHAT_CARD_REJECTIONS[reason] + " (nothing was sent)"])
    if code == "INVALID_ARGUMENT" and reason == "INVALID_PRODUCT":
        return BoostError(
            text, kind="parameter",
            help_lines=["TikTok doesn't accept one of these products for a card from this shop (nothing was sent) — "
                        "use products that are live in this shop; don't retry the same ids"],
        )
    if code == "PLATFORM_REJECTED":
        lines = ["TikTok refused it (quota, risk control or content) — don't resend the same thing; tell the user"]
        if field == "channel_code":
            lines.append("For a sample review: if this follows a timeout / 503, it may have taken effect — "
                         "check `boost sample get <id> --shop <SHOP_ID>` before anything else")
        return BoostError(text, kind="parameter", help_lines=lines)
    if code == "SAMPLE_NOT_REVIEWABLE":
        details = err.get("details") or []
        state = next((d.get("reason") for d in details[1:] if isinstance(d, dict) and d.get("field") == "platform_status"),
                     None)
        if reason == "CHANNEL_RECORD_NOT_FOUND":
            hint = "TikTok has no such application any more — check the id; trust `boost sample get`"
        elif state:
            hint = f"Not pending on TikTok any more (now {state}) — someone already handled it; don't retry with a new key"
        else:
            hint = ("Not pending on TikTok any more, current state unknown — if this follows a timeout / 503 your "
                    "decision may already be in effect: check `boost sample get <id> --shop <SHOP_ID>` in a minute; "
                    "don't retry with a new key")
        return BoostError(text, kind="parameter", help_lines=[hint])
    if code == "CURSOR_EXPIRED" or reason == "CURSOR_INVALID":
        return BoostError(text, kind="parameter", help_lines=[_CURSOR_HELP])
    if code == "INVALID_ARGUMENT" and reason == "NOT_FOUND" and str(field).startswith("recipients"):
        return BoostError(
            text, kind="parameter",
            help_lines=["Recipients must be creators of the shop's own market — resolve them with "
                        "`boost creator resolve @handle --region <shop region>` (see `boost shops`)"],
        )
    if code == "INVALID_ARGUMENT" and reason == "UNSUPPORTED" and field in ("status", "type"):
        return BoostError(
            text, kind="parameter",
            help_lines=[f"Unsupported {field} value; see SKILL.md (or this command's --help) for the current list"],
        )
    if code == "INVALID_ARGUMENT" and reason == "SAMPLE_NOT_OF_CREATOR":
        return BoostError(
            text, kind="parameter",
            help_lines=["That sample application is not from the creator of this conversation, so its card can't be "
                        "sent here (nothing was sent) — use this creator's own `channel_apply_id` "
                        "(`boost sample list --shop <SHOP_ID>`); don't retry the same one"],
        )
    if code == "INVALID_ARGUMENT" and reason == "CREATOR_NOT_IN_COLLABORATION":
        return BoostError(
            text, kind="parameter",
            help_lines=["The creator of this conversation is not one of that invitation's creators, so its card can't be "
                        "sent here (nothing was sent) — use an invitation this creator is in (`boost collab get`); "
                        "don't retry the same one"],
        )
    if code == "INVALID_ARGUMENT":
        return BoostError(
            text, kind="parameter",
            help_lines=[f"Fix the value behind `{field}` and retry (see `--help` of this command)"],
        )
    if code == "IDEMPOTENCY_CONFLICT":
        return BoostError(text, kind="parameter", help_lines=[_CONFLICT_HINTS.get(reason, "Use a new --idempotency-key")])
    if code == "RESOURCE_VERSION_CONFLICT":
        if reason == "SHOP_HAS_EXECUTING_TASK":
            hint = ("Another invitation management task is still queued or running on this shop — only one runs "
                    "at a time; look for it with `boost invite-merge list --shop <SHOP_ID> --status INIT` and "
                    "`--status DOING` (the blocker can also be a non-merge invitation task in the Kaloboost web "
                    "console), wait for it to finish, then retry")
        else:
            hint = "Changed meanwhile — read it again, then retry the change"
        return BoostError(text, kind="parameter", help_lines=[hint])
    if code == "CHANNEL_NOT_AVAILABLE":
        if field == "platform" and reason == "PLATFORM_UNAVAILABLE":
            hint = "Creator search for this platform is switched off on the server right now — try again later; don't loop"
        elif field == "shop_region" and reason == "REGION_NOT_SUPPORTED":
            hint = "Authorization links aren't available for this market — bind the shop in the Kaloboost web console"
        else:
            hint = _CHANNEL_HINTS.get(reason) or "This shop's market does not support this feature; authorizing won't help, don't retry"
        return BoostError(text, kind="access", help_lines=[hint])
    if code == "TEMPLATE_NOT_APPROVED":
        if str(field or "").startswith(_CONTENT_ROOTS) or reason in _CONTENT_HINTS:
            hint = _CONTENT_HINTS.get(reason) or "Fix the inline content the message points at, then send again"
            return BoostError(text, kind="parameter", help_lines=[hint, "Nothing was created — fix it and rerun"])
        return BoostError(
            text, kind="parameter",
            help_lines=[
                "List usable ids with `boost outreach templates --shop <SHOP_ID> --method <METHOD>` — templates belong "
                "to a member, so pass the same --operator (default: the key's own account) as for create",
                "Or skip templates: send the content inline (`boost outreach create --help`)",
            ],
        )
    if code == "CAPABILITY_UNAVAILABLE":
        if field == "creator_search":
            hint = ("YouTube / Instagram / Shopee creator search is not open for this key yet (it is rolling out as a "
                    "pilot) — tell the user to ask Kaloboost to enable `creator_search`; retrying won't help")
        elif field == "shop_id":
            hint = "Events are not enabled for this shop yet — ask Kaloboost to enable it; retrying won't help"
        elif reason == "NOT_IMPLEMENTED" and field == "content":
            hint = ("Inline content is not open in this environment (the test env) — use --template here, or the "
                    "production endpoint; don't retry or work around it")
        elif reason == "NOT_IMPLEMENTED" and field == "outreach":
            hint = ("Products, image upload and template creation are not open in this environment (the test env) — "
                    "use the production endpoint; don't retry or work around it")
        elif reason == "NOT_IMPLEMENTED":
            hint = "This endpoint is not live on the server yet — retrying won't help"
        else:
            hint = "Not open for this key yet (PLANNED/UNAVAILABLE) — retrying won't help"
        return BoostError(
            text, kind="access",
            help_lines=[hint, "Run `boost capabilities` for what is open, `boost shops` for per-shop capabilities"],
        )
    if code == "RATE_LIMITED":
        if field == "server_capacity":
            hint = "Kaloboost is at capacity for this kind of request — wait a few seconds, then run one at a time, not in parallel"
        elif field in ("concurrent_jobs", "concurrent_replays"):
            hint = "Too many running at once — wait for the previous one to finish (about a minute), slowing down won't help"
        elif reason == "CHANNEL_RATE_LIMITED":
            hint = "TikTok's per-shop limit — wait a few seconds; query one shop at a time"
        else:
            hint = "Rate limited — wait a few seconds; page through one shop at a time, not in parallel"
        return BoostError(text, kind="network", help_lines=[hint])
    if (code == "UPSTREAM_UNAVAILABLE" or status >= 500) and retry_after and retry_after > _MAX_RETRY_AFTER:
        return BoostError(
            text, kind="network",
            help_lines=[f"TikTok wants this shop to pass a verification — wait at least {int(retry_after)}s before "
                        "trying again (don't retry now); the merchant may need to act in the Kaloboost console"],
        )
    if code == "UPSTREAM_UNAVAILABLE" or status >= 500:
        return BoostError(text, kind="network", help_lines=["Kaloboost is temporarily unavailable; retry shortly"])
    return BoostError(text)


def request(
    cfg: Config,
    method: str,
    path: str,
    *,
    params: dict | None = None,
    body: dict | None = None,
    raw_body: tuple[bytes, str] | None = None,
    headers: dict | None = None,
    timeout: float = 30.0,
    retry: bool = True,
) -> dict:
    """Call base_url+path; return the success envelope {data, page?, request_id?}.

    Retries (network errors, 429, 5xx) resend the identical request, so write
    calls must carry their Idempotency-Key in `headers`. Writes that can't
    (template creation) pass retry=False: only a 429, which was never
    processed, is retried then. `raw_body` is (bytes, Content-Type), for multipart
    uploads. A chat write whose error says `submission: OUTCOME_UNKNOWN` is never
    retried — it may have reached TikTok.
    """
    _require_auth(cfg)
    url = cfg.base_url.rstrip("/") + path
    if params:
        query = {k: v for k, v in params.items() if v not in (None, "")}
        if query:
            url += "?" + urllib.parse.urlencode(query)
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {**_headers(cfg, payload is not None), **(headers or {})}
    if raw_body is not None:
        payload, headers["Content-Type"] = raw_body

    last = "unknown error"
    for attempt in range(_RETRIES):
        try:
            status, raw, resp_headers = _do_request(url, payload, headers, timeout, method)
            parsed = _parse(raw)
            if parsed is not None and parsed.get("success") is False:
                err, rid = _gateway_error(parsed), None
            elif 200 <= status < 300:
                if parsed is None:
                    raise _Retryable("malformed JSON from upstream")
                return _unwrap(parsed)
            else:
                parsed = parsed or {}
                err = parsed.get("error")
                if not isinstance(err, dict):
                    # the gateway itself answers flat: {"code", "message", "request_id"}
                    err = parsed if "code" in parsed else {"message": str(err or "")}
                rid = parsed.get("request_id")
            code = err.get("code")
            submission = _submission(err)
            # never resend what may have reached TikTok; on the last try keep what the server said
            if submission == "OUTCOME_UNKNOWN" or (submission and attempt == _RETRIES - 1):
                raise _translate(status, err, rid)
            if status == 429:
                wait = _retry_after(resp_headers)
                # still limited on the last try: surface the server's code and its hint, not "unreachable"
                if wait <= _MAX_RETRY_AFTER and attempt < _RETRIES - 1:
                    raise _Retryable(f"HTTP 429 {code or ''}".strip(), wait=wait)
            elif status >= 500 and code != "CAPABILITY_UNAVAILABLE":
                wait = _retry_after(resp_headers) if resp_headers.get("Retry-After") else None
                if retry and not (wait and wait > _MAX_RETRY_AFTER):
                    raise _Retryable(f"HTTP {status} {code or ''}".strip())
                raise _translate(status, err, rid, wait)
            raise _translate(status, err, rid)
        except _Retryable as e:
            last = str(e)
            if not retry and e.wait is None:
                raise BoostError(f"Kaloboost did not answer ({last})", kind="network", help_lines=[]) from None
            if attempt < _RETRIES - 1:
                time.sleep(e.wait if e.wait else 0.3 * (attempt + 1) + random.uniform(0, 0.2))
    raise BoostError(
        f"Kaloboost unreachable after {_RETRIES} attempts ({last})",
        kind="network",
        help_lines=["Retry shortly; check network access to " + urllib.parse.urlsplit(cfg.base_url).netloc],
    )

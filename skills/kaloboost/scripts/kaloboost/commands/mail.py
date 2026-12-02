"""`boost mail-sender`, `mail-attachment`, `mail-template`, `mail-task` — company-scoped email outreach (WP-25)."""

from __future__ import annotations

import json
import mimetypes
import uuid
from pathlib import Path

from .. import api, render
from ..core import Command, Flag
from ..errors import UsageError
from . import common

PLATFORMS = ("TIKTOK", "YOUTUBE", "INSTAGRAM")
ATT_KINDS = ("FILE", "IMAGE")
TASK_STATUSES = ("INIT", "QUEUING", "PENDING", "DOING", "PAUSE", "COMPLETED", "CANCELED")
RECORD_STATES = ("PENDING", "SUBMITTED", "SENT", "BOUNCED", "FAILED", "UNCERTAIN", "CANCELLED", "EXPIRED")
MAX_FILE_BYTES = 10_000_000
MAX_IMAGE_BYTES = 10_000_000


def _operator_flag() -> Flag:
    return Flag("--operator", "company member email or mobile (default: current account)", metavar="ACCOUNT")


def _body_flags() -> list[Flag]:
    return [
        Flag("--body-text", "plain-text email body (provide exactly one of --body-text/--body-html/--body-slate)", metavar="TEXT"),
        Flag("--body-html", "safe HTML email body (p/h1/h2/blockquote/ul/ol/li/a/b/i/u/s/br/img)", metavar="HTML"),
        Flag("--body-slate", "Slate node array JSON string", metavar="JSON"),
    ]


def _parse_body_fields(opts) -> dict:
    text = opts.get("body_text")
    html = opts.get("body_html")
    slate_raw = opts.get("body_slate")
    given = sum(1 for v in (text, html, slate_raw) if v is not None)
    if given != 1:
        raise UsageError("provide exactly one of --body-text, --body-html, or --body-slate")
    if text is not None:
        return {"body_text": text}
    if html is not None:
        return {"body_html": html}
    try:
        parsed = json.loads(slate_raw)
    except json.JSONDecodeError as e:
        raise UsageError(f"--body-slate must be valid JSON array ({e})") from None
    if not isinstance(parsed, list):
        raise UsageError("--body-slate must be a JSON array of Slate node objects")
    return {"body_slate": parsed}


def _redacted_body(body: dict) -> dict:
    """Never echo plaintext SMTP secret in dry-run previews."""
    out = dict(body)
    if "secret" in out and out["secret"]:
        out["secret"] = "<redacted>"
    return out


def _dry_run_no_secret(opts, method: str, path: str, body: dict | None = None,
                       params: dict | None = None) -> bool:
    """Print dry-run preview (with secret redacted) and return True when --yes is not set."""
    if opts.get("yes"):
        return False
    preview: dict = {"method": method, "path": path}
    if params:
        preview["params"] = params
    if body is not None:
        preview["body"] = _redacted_body(body)
    if opts.get("json"):
        common.dump_json({"dry_run": preview})
    else:
        render.emit_detail("dry_run", preview)
        render.emit_help(["Nothing was sent. Re-run with --yes after the user confirms."])
    return True


def _server_node(opts, prefix: str) -> dict | None:
    host = opts.get(f"{prefix}_host")
    port = opts.get(f"{prefix}_port")
    tls = opts.get(f"{prefix}_tls")
    if host is None and port is None and tls is None:
        return None
    if not host or port is None or not tls:
        raise UsageError(f"--{prefix}-host, --{prefix}-port, and --{prefix}-tls must all be provided together")
    return {"host": host.strip(), "port": int(port), "tls": tls.strip()}


def _delay(opts) -> dict | None:
    lo = opts.get("delay_min")
    hi = opts.get("delay_max")
    if lo is None and hi is None:
        return None
    if lo is None or hi is None:
        raise UsageError("--delay-min and --delay-max must be provided together")
    return {"min_sec": int(lo), "max_sec": int(hi)}


def _creator_group(opts) -> list[dict]:
    platform = (opts.get("platform") or "").strip().upper()
    if platform not in PLATFORMS:
        raise UsageError(f"--platform must be one of {', '.join(PLATFORMS)}")
    region = (opts.get("region") or "").strip().upper() or None
    if platform == "TIKTOK" and not region:
        raise UsageError("--region is required when --platform is TIKTOK")
    if platform != "TIKTOK" and region:
        raise UsageError("--region is only allowed for TIKTOK")
    creators = [c.strip() for c in (opts.get("creator") or []) if c and c.strip()]
    if not creators:
        raise UsageError("at least one --creator <id> is required")
    group: dict = {"platform": platform, "creator_ids": creators}
    if region:
        group["region"] = region
    return [group]


def _page_wrapped(cfg, opts, path: str, params: dict, items_key: str) -> tuple[list, str | None, int, dict]:
    """Cursor paging for endpoints whose data is an object `{<items_key>: [...], next_cursor: ...}`."""
    limit = common.limit(opts)
    cursor = opts.get("cursor")
    rows: list = []
    pages = 0
    meta: dict = {}
    while True:
        env = api.request(cfg, "GET", path, params={**params, "limit": limit, "cursor": cursor})
        data = env.get("data") or {}
        if not meta:
            meta = {k: v for k, v in data.items() if k not in (items_key, "next_cursor")}
        batch = data.get(items_key) or []
        rows.extend(batch)
        pages += 1
        cursor = data.get("next_cursor")
        if not opts.get("all") or not cursor or pages >= common.ALL_MAX_PAGES:
            break
    return rows, cursor, pages, meta


def _multipart_mail_attachment(fields: list[tuple[str, str]], file_name: str, data: bytes, content_type: str) -> tuple[bytes, str]:
    boundary = "boost-mail-" + uuid.uuid4().hex
    parts: list[bytes] = []
    for name, value in fields:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    safe = file_name.replace('"', "_").replace("\r", "_").replace("\n", "_")
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{safe}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n".encode() + data + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


# ====================================================================== Mail Senders


def sender_providers(cfg, opts, args):
    env = api.request(cfg, "GET", "/mail-providers")
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    rows = data.get("providers") or []
    render.emit_table("mail_providers", rows, ["provider_code", "display_name", "daily_limit_default", "delay_default_min_sec", "delay_default_max_sec", "guide_url"])
    return 0


def sender_list(cfg, opts, args):
    params = {"keyword": opts.get("keyword"), "provider_code": opts.get("provider")}
    rows, cursor, pages, meta = _page_wrapped(cfg, opts, "/mail-senders", params, "senders")
    if opts.get("json"):
        common.dump_json({**meta, "senders": rows, "next_cursor": cursor})
        return 0
    render.emit_table(
        "mail_senders", rows,
        ["mail_sender_id", "email", "display_name", "provider_code", "send_status", "today_sent", "daily_send_limit"],
    )
    extra = []
    if meta:
        extra.append(f"Company quota: used {meta.get('used_count')} / {meta.get('email_count_limit')} (total {meta.get('total_count')})")
    base = common.again("mail-sender list", *common.flag_pairs(keyword=opts.get("keyword"), provider=opts.get("provider"), limit=opts.get("limit")))
    render.emit_help(common.page_hints(rows, cursor, pages, base, opts, extra))
    return 0


def sender_get(cfg, opts, args):
    env = api.request(cfg, "GET", f"/mail-senders/{args[0]}")
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("mail_sender", data)
    return 0


def sender_running_tasks(cfg, opts, args):
    env = api.request(cfg, "GET", f"/mail-senders/{args[0]}/running-tasks")
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    rows = data.get("tasks") or []
    render.emit_table("running_tasks", rows, ["outreach_task_id", "task_name", "status"])
    return 0


def sender_verify(cfg, opts, args):
    provider = (opts.get("provider") or "").strip()
    email = (opts.get("email") or "").strip()
    secret = opts.get("secret")
    if not provider or not email or not secret:
        raise UsageError("--provider, --email, and --secret are required")
    body: dict = {"provider_code": provider, "email": email, "secret": secret}
    smtp = _server_node(opts, "smtp")
    imap = _server_node(opts, "imap")
    if smtp:
        body["smtp"] = smtp
    if imap:
        body["imap"] = imap
    if _dry_run_no_secret(opts, "POST", "/mail-senders:verify", body=body):
        return 0
    env = api.request(cfg, "POST", "/mail-senders:verify", body=body, retry=False)
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("mail_sender_verify", data)
    return 0


def sender_bind(cfg, opts, args):
    provider = (opts.get("provider") or "").strip()
    email = (opts.get("email") or "").strip()
    display_name = (opts.get("display_name") or "").strip()
    secret = opts.get("secret")
    if not provider or not email or not display_name or not secret:
        raise UsageError("--provider, --email, --display-name, and --secret are required")
    body: dict = {
        "provider_code": provider, "email": email, "display_name": display_name, "secret": secret,
    }
    if opts.get("operator"):
        body["operator_account"] = opts["operator"].strip()
    if opts.get("daily_limit") is not None:
        body["daily_send_limit"] = int(opts["daily_limit"])
    delay = _delay(opts)
    if delay:
        body["delay"] = delay
    smtp = _server_node(opts, "smtp")
    imap = _server_node(opts, "imap")
    if smtp:
        body["smtp"] = smtp
    if imap:
        body["imap"] = imap
    if _dry_run_no_secret(opts, "POST", "/mail-senders", body=body):
        return 0
    env = api.request(cfg, "POST", "/mail-senders", body=body, retry=False)
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("mail_sender", data)
    return 0


def sender_update(cfg, opts, args):
    body: dict = {}
    if opts.get("operator"):
        body["operator_account"] = opts["operator"].strip()
    if opts.get("display_name") is not None:
        body["display_name"] = opts["display_name"].strip()
    if opts.get("daily_limit") is not None:
        body["daily_send_limit"] = int(opts["daily_limit"])
    delay = _delay(opts)
    if delay:
        body["delay"] = delay
    if opts.get("secret"):
        body["secret"] = opts["secret"]
    if not any(k in body for k in ("display_name", "daily_send_limit", "delay", "secret")):
        raise UsageError("provide at least one of --display-name, --daily-limit, --delay-min/--delay-max, or --secret")
    path = f"/mail-senders/{args[0]}"
    if _dry_run_no_secret(opts, "PATCH", path, body=body):
        return 0
    env = api.request(cfg, "PATCH", path, body=body, retry=False)
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("mail_sender", data)
    return 0


def sender_unbind(cfg, opts, args):
    params = {"operator_account": opts.get("operator")}
    params = {k: v for k, v in params.items() if v}
    path = f"/mail-senders/{args[0]}"
    if _dry_run_no_secret(opts, "DELETE", path, params=params or None):
        return 0
    env = api.request(cfg, "DELETE", path, params=params or None, retry=False)
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("mail_sender_unbound", data)
    return 0


# ====================================================================== Mail Attachments


def attachment_upload(cfg, opts, args):
    kind = (opts.get("kind") or "FILE").strip().upper()
    if kind not in ATT_KINDS:
        raise UsageError("--kind must be FILE or IMAGE")
    p = Path(args[0]).expanduser()
    if not p.is_file():
        raise UsageError(f"file not found: {p}")
    raw = p.read_bytes()
    max_bytes = MAX_IMAGE_BYTES if kind == "IMAGE" else MAX_FILE_BYTES
    if not raw or len(raw) > max_bytes:
        raise UsageError(f"file size must be 1..{max_bytes} bytes for kind={kind} (got {len(raw)})")
    ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    fields: list[tuple[str, str]] = [("kind", kind)]
    if opts.get("operator"):
        fields.append(("operator_account", opts["operator"].strip()))
    for cid in opts.get("current_attachment") or []:
        if cid and cid.strip():
            fields.append(("current_attachment_ids", cid.strip()))
    raw_body = _multipart_mail_attachment(fields, p.name, raw, ctype)
    env = api.request(cfg, "POST", "/mail-attachments", raw_body=raw_body, timeout=30.0, retry=False)
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("mail_attachment", data)
    return 0


def attachment_download_url(cfg, opts, args):
    env = api.request(cfg, "GET", f"/mail-attachments/{args[0]}/download-url")
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("mail_attachment_download_url", data)
    return 0


def attachment_delete(cfg, opts, args):
    params = {"operator_account": opts.get("operator")}
    params = {k: v for k, v in params.items() if v}
    path = f"/mail-attachments/{args[0]}"
    if _dry_run_no_secret(opts, "DELETE", path, params=params or None):
        return 0
    env = api.request(cfg, "DELETE", path, params=params or None, retry=False)
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("mail_attachment_deleted", data)
    return 0


# ====================================================================== Mail Templates


def template_list(cfg, opts, args):
    params = {"name": opts.get("name")}
    rows, cursor, pages, meta = _page_wrapped(cfg, opts, "/mail-templates", params, "templates")
    if opts.get("json"):
        common.dump_json({**meta, "templates": rows, "next_cursor": cursor})
        return 0
    render.emit_table("mail_templates", rows, ["template_id", "name", "subject", "attachment_count", "updated_at"])
    base = common.again("mail-template list", *common.flag_pairs(name=opts.get("name"), limit=opts.get("limit")))
    render.emit_help(common.page_hints(rows, cursor, pages, base, opts))
    return 0


def template_get(cfg, opts, args):
    env = api.request(cfg, "GET", f"/mail-templates/{args[0]}")
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("mail_template", data)
    return 0


def template_create(cfg, opts, args):
    name = (opts.get("name") or "").strip()
    subject = (opts.get("subject") or "").strip()
    if not name or not subject:
        raise UsageError("--name and --subject are required")
    body: dict = {"name": name, "subject": subject, **_parse_body_fields(opts)}
    if opts.get("operator"):
        body["operator_account"] = opts["operator"].strip()
    if opts.get("attachment"):
        body["attachment_ids"] = list(opts["attachment"])
    if _dry_run_no_secret(opts, "POST", "/mail-templates", body=body):
        return 0
    env = api.request(cfg, "POST", "/mail-templates", body=body, retry=False)
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("mail_template_saved", data)
    return 0


def template_update(cfg, opts, args):
    version = opts.get("version")
    name = (opts.get("name") or "").strip()
    subject = (opts.get("subject") or "").strip()
    if version is None or not name or not subject:
        raise UsageError("--version, --name, and --subject are required")
    body: dict = {"version": int(version), "name": name, "subject": subject, **_parse_body_fields(opts)}
    if opts.get("operator"):
        body["operator_account"] = opts["operator"].strip()
    if opts.get("attachment"):
        body["attachment_ids"] = list(opts["attachment"])
    path = f"/mail-templates/{args[0]}"
    if _dry_run_no_secret(opts, "PUT", path, body=body):
        return 0
    env = api.request(cfg, "PUT", path, body=body, retry=False)
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("mail_template_saved", data)
    return 0


def template_delete(cfg, opts, args):
    params = {"operator_account": opts.get("operator")}
    params = {k: v for k, v in params.items() if v}
    path = f"/mail-templates/{args[0]}"
    if _dry_run_no_secret(opts, "DELETE", path, params=params or None):
        return 0
    env = api.request(cfg, "DELETE", path, params=params or None, retry=False)
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("mail_template_deleted", data)
    return 0


# ====================================================================== Mail Outreach Tasks


def task_precheck(cfg, opts, args):
    senders = [s.strip() for s in (opts.get("sender") or []) if s and s.strip()]
    if not senders:
        raise UsageError("at least one --sender <mail_sender_id> is required")
    body = {"creator_groups": _creator_group(opts), "mail_sender_ids": senders}
    env = api.request(cfg, "POST", "/mail-outreach-tasks:precheck", body=body)
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("mail_task_precheck", data)
    return 0


def task_preview(cfg, opts, args):
    platform = (opts.get("platform") or "").strip().upper()
    if platform not in PLATFORMS:
        raise UsageError(f"--platform must be one of {', '.join(PLATFORMS)}")
    region = (opts.get("region") or "").strip().upper() or None
    if platform == "TIKTOK" and not region:
        raise UsageError("--region is required when --platform is TIKTOK")
    creator = (opts.get("creator") or "").strip()
    subject = (opts.get("subject") or "").strip()
    if not creator or not subject:
        raise UsageError("--creator and --subject are required")
    body: dict = {"platform": platform, "creator_id": creator, "subject": subject, **_parse_body_fields(opts)}
    if region:
        body["region"] = region
    if opts.get("attachment"):
        body["attachment_ids"] = list(opts["attachment"])
    env = api.request(cfg, "POST", "/mail-outreach-tasks:preview", body=body)
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("mail_task_preview", data)
    return 0


def task_create(cfg, opts, args):
    name = (opts.get("name") or "").strip()
    subject = (opts.get("subject") or "").strip()
    senders = [s.strip() for s in (opts.get("sender") or []) if s and s.strip()]
    if not name or not subject or not senders:
        raise UsageError("--name, --subject, and at least one --sender are required")
    body: dict = {
        "task_name": name,
        "creator_groups": _creator_group(opts),
        "mail_sender_ids": senders,
        "subject": subject,
        **_parse_body_fields(opts),
    }
    if opts.get("operator"):
        body["operator_account"] = opts["operator"].strip()
    if opts.get("attachment"):
        body["attachment_ids"] = list(opts["attachment"])
    if opts.get("template"):
        body["template_id"] = opts["template"].strip()
    if opts.get("scheduled_time"):
        body["scheduled_time"] = opts["scheduled_time"].strip()
    if opts.get("start_time"):
        body["scheduled_start_time"] = opts["start_time"].strip()
    if opts.get("end_time"):
        body["scheduled_end_time"] = opts["end_time"].strip()
    if opts.get("timezone"):
        body["scheduled_timezone"] = opts["timezone"].strip()
    env = common.send(cfg, opts, "POST", "/mail-outreach-tasks", body=body, idempotent=True)
    if env is None:
        return 0
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("mail_task_created", data)
    return 0


def task_list(cfg, opts, args):
    params: dict = {}
    if opts.get("status"):
        params["status"] = opts["status"]
    if opts.get("since"):
        params["updated_from"] = common.parse_time(opts["since"], "--since")
    rows, cursor, pages = common.fetch_pages(cfg, "/mail-outreach-tasks", params, opts)
    if opts.get("json"):
        common.dump_json({"data": rows, "next_cursor": cursor})
        return 0
    render.emit_table("mail_tasks", rows, ["outreach_task_id", "task_name", "status", "run_mode", "total_count", "updated_at"])
    base = common.again("mail-task list", *common.flag_pairs(status=opts.get("status"), since=opts.get("since"), limit=opts.get("limit")))
    render.emit_help(common.page_hints(rows, cursor, pages, base, opts))
    return 0


def task_get(cfg, opts, args):
    env = api.request(cfg, "GET", f"/mail-outreach-tasks/{args[0]}")
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("mail_task", data)
    return 0


def task_recipients(cfg, opts, args):
    params = {"state": opts.get("state")}
    rows, cursor, pages = common.fetch_pages(cfg, f"/mail-outreach-tasks/{args[0]}/recipients", params, opts)
    if opts.get("json"):
        common.dump_json({"data": rows, "next_cursor": cursor})
        return 0
    render.emit_table(
        "mail_recipients", rows,
        ["mail_record_id", "platform", "creator_handle", "recipient_email", "state", "error_code", "sent_at"],
    )
    base = common.again("mail-task recipients", args[0], *common.flag_pairs(state=opts.get("state"), limit=opts.get("limit")))
    render.emit_help(common.page_hints(rows, cursor, pages, base, opts))
    return 0


def task_content(cfg, opts, args):
    record_id = (opts.get("record") or "").strip()
    if not record_id:
        raise UsageError("--record <mail_record_id> is required")
    env = api.request(cfg, "GET", f"/mail-outreach-tasks/{args[0]}/recipients/{record_id}/content")
    data = env.get("data") or {}
    if opts.get("json"):
        common.dump_json(data)
        return 0
    render.emit_detail("mail_record_content", data)
    return 0


def _task_control(action: str):
    def handler(cfg, opts, args):
        params = {"operator_account": opts.get("operator")}
        params = {k: v for k, v in params.items() if v}
        path = f"/mail-outreach-tasks/{args[0]}:{action}"
        if _dry_run_no_secret(opts, "POST", path, params=params or None):
            return 0
        env = api.request(cfg, "POST", path, params=params or None, retry=False)
        data = env.get("data") or {}
        if opts.get("json"):
            common.dump_json(data)
            return 0
        render.emit_detail(f"mail_task_{action}", data)
        return 0
    return handler


def _smtp_imap_flags() -> list[Flag]:
    return [
        Flag("--smtp-host", "custom SMTP host (only for custom provider)", metavar="HOST"),
        Flag("--smtp-port", "custom SMTP port", kind="int", min=1, max=65535),
        Flag("--smtp-tls", "custom SMTP TLS mode: SSL | STARTTLS | NONE", metavar="MODE"),
        Flag("--imap-host", "custom IMAP host (optional sent-copy sync)", metavar="HOST"),
        Flag("--imap-port", "custom IMAP port", kind="int", min=1, max=65535),
        Flag("--imap-tls", "custom IMAP TLS mode: SSL | STARTTLS | NONE", metavar="MODE"),
    ]


COMMANDS = [
    # --- Mail Senders ---
    Command(path="mail-sender providers", summary="Supported email providers and default send intervals", handler=sender_providers),
    Command(
        path="mail-sender list", summary="Company email sender accounts, quota, and daily send counts", handler=sender_list,
        flags=[
            Flag("--keyword", "filter by email or display name", metavar="TEXT"),
            Flag("--provider", "filter by provider_code", metavar="CODE"),
            *common.page_flags(),
        ],
    ),
    Command(path="mail-sender get", summary="Email sender detail (never returns credentials)", handler=sender_get,
            positional="mail_sender_id", pos_min=1, pos_max=1),
    Command(path="mail-sender running-tasks", summary="Running email tasks using this sender (check before unbind)",
            handler=sender_running_tasks, positional="mail_sender_id", pos_min=1, pos_max=1),
    Command(
        path="mail-sender verify", summary="Test SMTP/IMAP connection without binding [write, --yes]", handler=sender_verify,
        flags=[
            Flag("--provider", "provider_code from `boost mail-sender providers`", metavar="CODE"),
            Flag("--email", "sender email address", metavar="EMAIL"),
            Flag("--secret", "SMTP app password / authorization code (never echoed in dry-run)", metavar="SECRET"),
            *_smtp_imap_flags(), common.yes_flag(),
        ],
    ),
    Command(
        path="mail-sender bind", summary="Verify and bind a company email sender account [write, --yes]", handler=sender_bind,
        flags=[
            Flag("--provider", "provider_code from `boost mail-sender providers`", metavar="CODE"),
            Flag("--email", "sender email address", metavar="EMAIL"),
            Flag("--display-name", "sender display name shown to recipients", metavar="NAME"),
            Flag("--secret", "SMTP app password / authorization code (never echoed in dry-run)", metavar="SECRET"),
            Flag("--daily-limit", "daily send cap", kind="int", min=1, max=10000),
            Flag("--delay-min", "minimum seconds between emails", kind="int", min=1, max=3600),
            Flag("--delay-max", "maximum seconds between emails", kind="int", min=1, max=3600),
            *_smtp_imap_flags(), _operator_flag(), common.yes_flag(),
        ],
    ),
    Command(
        path="mail-sender update", summary="Update sender display name, limits, delay, or secret [write, --yes]",
        handler=sender_update, positional="mail_sender_id", pos_min=1, pos_max=1,
        flags=[
            Flag("--display-name", "new display name", metavar="NAME"),
            Flag("--daily-limit", "new daily send cap", kind="int", min=1, max=10000),
            Flag("--delay-min", "minimum seconds between emails", kind="int", min=1, max=3600),
            Flag("--delay-max", "maximum seconds between emails", kind="int", min=1, max=3600),
            Flag("--secret", "new SMTP secret (re-verified before saving)", metavar="SECRET"),
            _operator_flag(), common.yes_flag(),
        ],
    ),
    Command(
        path="mail-sender unbind", summary="Unbind a sender and cancel its unsent queued emails [write, --yes]",
        handler=sender_unbind, positional="mail_sender_id", pos_min=1, pos_max=1,
        flags=[_operator_flag(), common.yes_flag()],
    ),
    # --- Mail Attachments ---
    Command(
        path="mail-attachment upload", summary="Upload an email FILE (<=10MB) or inline body IMAGE (<=10MB)",
        handler=attachment_upload, positional="path", pos_min=1, pos_max=1,
        flags=[
            Flag("--kind", "FILE (attachment) or IMAGE (inline body image)", choices=ATT_KINDS, default="FILE"),
            Flag("--current-attachment", "already selected FILE attachment_id for total-size check (repeatable)", kind="multi", default=[], metavar="ID"),
            _operator_flag(),
        ],
    ),
    Command(path="mail-attachment download-url", summary="Get a 5-minute signed download URL for an attachment",
            handler=attachment_download_url, positional="attachment_id", pos_min=1, pos_max=1),
    Command(path="mail-attachment delete", summary="Delete an unused email attachment [write, --yes]",
            handler=attachment_delete, positional="attachment_id", pos_min=1, pos_max=1,
            flags=[_operator_flag(), common.yes_flag()]),
    # --- Mail Templates ---
    Command(
        path="mail-template list", summary="List company email templates", handler=template_list,
        flags=[Flag("--name", "filter by template name keyword", metavar="TEXT"), *common.page_flags()],
    ),
    Command(path="mail-template get", summary="Get email template detail (body_html + body_slate + version)",
            handler=template_get, positional="template_id", pos_min=1, pos_max=1),
    Command(
        path="mail-template create", summary="Create a company email template [write, --yes]", handler=template_create,
        flags=[
            Flag("--name", "unique template name", metavar="NAME"),
            Flag("--subject", "email subject (${handle} supported)", metavar="SUBJECT"),
            *_body_flags(),
            Flag("--attachment", "FILE attachment_id (repeatable, <=10)", kind="multi", default=[], metavar="ID"),
            _operator_flag(), common.yes_flag(),
        ],
    ),
    Command(
        path="mail-template update", summary="Update an email template with optimistic version lock [write, --yes]",
        handler=template_update, positional="template_id", pos_min=1, pos_max=1,
        flags=[
            Flag("--version", "current template version from `mail-template get`", kind="int", min=0),
            Flag("--name", "template name", metavar="NAME"),
            Flag("--subject", "email subject (${handle} supported)", metavar="SUBJECT"),
            *_body_flags(),
            Flag("--attachment", "FILE attachment_id (repeatable, <=10)", kind="multi", default=[], metavar="ID"),
            _operator_flag(), common.yes_flag(),
        ],
    ),
    Command(path="mail-template delete", summary="Delete an email template [write, --yes]", handler=template_delete,
            positional="template_id", pos_min=1, pos_max=1, flags=[_operator_flag(), common.yes_flag()]),
    # --- Mail Outreach Tasks ---
    Command(
        path="mail-task precheck", summary="Precheck creators (email availability) and sender daily remaining quota",
        handler=task_precheck,
        flags=[
            Flag("--platform", "creator platform: TIKTOK | YOUTUBE | INSTAGRAM", choices=PLATFORMS),
            Flag("--region", "creator market (required for TIKTOK only)", metavar="REGION"),
            Flag("--creator", "creator_oecuid (repeatable)", kind="multi", default=[], metavar="ID"),
            Flag("--sender", "mail_sender_id (repeatable; currently max 1)", kind="multi", default=[], metavar="ID"),
        ],
    ),
    Command(
        path="mail-task preview", summary="Render ${handle} subject and HTML preview for one creator",
        handler=task_preview,
        flags=[
            Flag("--platform", "creator platform: TIKTOK | YOUTUBE | INSTAGRAM", choices=PLATFORMS),
            Flag("--region", "creator market (required for TIKTOK only)", metavar="REGION"),
            Flag("--creator", "creator_oecuid", metavar="ID"),
            Flag("--subject", "email subject (${handle} supported)", metavar="SUBJECT"),
            *_body_flags(),
            Flag("--attachment", "FILE attachment_id (repeatable)", kind="multi", default=[], metavar="ID"),
        ],
    ),
    Command(
        path="mail-task create", summary="Create an email outreach task (multi-platform, company-scoped) [write, --yes]",
        handler=task_create,
        flags=[
            Flag("--name", "task name", metavar="NAME"),
            Flag("--platform", "creator platform: TIKTOK | YOUTUBE | INSTAGRAM", choices=PLATFORMS),
            Flag("--region", "creator market (required for TIKTOK only)", metavar="REGION"),
            Flag("--creator", "creator_oecuid (repeatable)", kind="multi", default=[], metavar="ID"),
            Flag("--sender", "mail_sender_id (repeatable; currently max 1)", kind="multi", default=[], metavar="ID"),
            Flag("--subject", "email subject (${handle} supported)", metavar="SUBJECT"),
            *_body_flags(),
            Flag("--attachment", "FILE attachment_id (repeatable, <=10)", kind="multi", default=[], metavar="ID"),
            Flag("--template", "optional template_id for reference", metavar="ID"),
            Flag("--scheduled-time", "optional ISO 8601 start timestamp", metavar="ISO"),
            Flag("--start-time", "daily send window start HH:mm", metavar="HH:MM"),
            Flag("--end-time", "daily send window end HH:mm", metavar="HH:MM"),
            Flag("--timezone", "IANA timezone (e.g. America/Los_Angeles)", metavar="TZ"),
            _operator_flag(), common.key_flag(), common.yes_flag(),
        ],
    ),
    Command(
        path="mail-task list", summary="List company email outreach tasks", handler=task_list,
        flags=[
            Flag("--status", "filter by task status", choices=TASK_STATUSES),
            common.since_flag("updated"),
            *common.page_flags(),
        ],
    ),
    Command(path="mail-task get", summary="Get email outreach task detail, body, sender, and raw state counts",
            handler=task_get, positional="outreach_task_id", pos_min=1, pos_max=1),
    Command(
        path="mail-task recipients", summary="List recipients, recipient_email, send state, and error codes",
        handler=task_recipients, positional="outreach_task_id", pos_min=1, pos_max=1,
        flags=[Flag("--state", "filter by MailRecordState", choices=RECORD_STATES), *common.page_flags()],
    ),
    Command(
        path="mail-task content", summary="Get actual sent email subject and body for one recipient record",
        handler=task_content, positional="outreach_task_id", pos_min=1, pos_max=1,
        flags=[Flag("--record", "mail_record_id from `mail-task recipients`", metavar="RECORD_ID")],
    ),
    Command(path="mail-task pause", summary="Pause an active email outreach task [write, --yes]",
            handler=_task_control("pause"), positional="outreach_task_id", pos_min=1, pos_max=1,
            flags=[_operator_flag(), common.yes_flag()]),
    Command(path="mail-task resume", summary="Resume a paused email outreach task [write, --yes]",
            handler=_task_control("resume"), positional="outreach_task_id", pos_min=1, pos_max=1,
            flags=[_operator_flag(), common.yes_flag()]),
    Command(path="mail-task cancel", summary="Cancel an email outreach task and its pending emails [write, --yes]",
            handler=_task_control("cancel"), positional="outreach_task_id", pos_min=1, pos_max=1,
            flags=[_operator_flag(), common.yes_flag()]),
]

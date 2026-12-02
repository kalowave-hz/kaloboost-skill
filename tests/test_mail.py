"""Tests for WP-25 email outreach CLI commands and MCP annotations."""

from __future__ import annotations

import json
import pytest

from conftest import page
from kaloboost.cli import main


def test_mail_sender_reads_and_redacted_dry_run(env, capsys):
    env.responses["/mail-providers"] = {"data": {"providers": [
        {"provider_code": "gmail_smtp", "display_name": "Gmail", "daily_limit_default": 200, "delay_default_min_sec": 30, "delay_default_max_sec": 60, "guide_url": "https://example.com"}
    ]}}
    assert main(["mail-sender", "providers"]) == 0
    assert "gmail_smtp" in capsys.readouterr().out

    env.responses["/mail-senders"] = {"data": {
        "email_count_limit": 5, "used_count": 1, "total_count": 1,
        "senders": [{"mail_sender_id": "s1", "email": "a@b.com", "display_name": "Sales", "provider_code": "gmail_smtp", "send_status": "ACTIVE", "today_sent": 2, "daily_send_limit": 200}],
        "next_cursor": None,
    }}
    assert main(["mail-senders", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["used_count"] == 1 and out["senders"][0]["mail_sender_id"] == "s1"

    # Dry-run MUST NOT echo secret
    assert main(["mail-sender", "bind", "--provider", "gmail_smtp", "--email", "a@b.com",
                 "--display-name", "Sales", "--secret", "super-secret-pw", "--json"]) == 0
    dry = json.loads(capsys.readouterr().out)
    assert dry["dry_run"]["body"]["secret"] == "<redacted>"
    assert "super-secret-pw" not in json.dumps(dry)
    assert env.requests[-1][1] != "/mail-senders" or env.requests[-1][0] != "POST"

    env.responses["/mail-senders"] = {"data": {"mail_sender_id": "s_new", "email": "a@b.com"}}
    assert main(["mail-sender", "bind", "--provider", "gmail_smtp", "--email", "a@b.com",
                 "--display-name", "Sales", "--secret", "super-secret-pw", "--yes", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["mail_sender_id"] == "s_new"
    method, path, _, _, body = env.requests[-1]
    assert (method, path) == ("POST", "/mail-senders")
    assert body["secret"] == "super-secret-pw"


def test_mail_attachment_and_template_flows(env, capsys, tmp_path):
    f = tmp_path / "catalog.pdf"
    f.write_bytes(b"%PDF-1.4\nhello")
    env.responses["/mail-attachments"] = {"data": {
        "attachment_id": "att_1", "kind": "FILE", "file_name": "catalog.pdf", "size_bytes": 14,
        "content_type": "application/pdf", "url": "https://cdn.example.com/mail/1/a.pdf",
    }}
    assert main(["mail-attachment", "upload", str(f), "--kind", "FILE", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["attachment_id"] == "att_1"

    big = tmp_path / "too_big.pdf"
    big.write_bytes(b"x" * 10_000_001)
    assert main(["mail-attachment", "upload", str(big), "--kind", "FILE"]) == 2
    capsys.readouterr()

    env.responses["/mail-attachments/att_1/download-url"] = {"data": {
        "download_url": "https://oss.example.com/signed", "expires_at": "2026-12-02T08:05:00Z",
    }}
    assert main(["mail-attachment", "download-url", "att_1", "--json"]) == 0
    assert "signed" in capsys.readouterr().out

    # Body format mutually exclusive
    assert main(["mail-template", "create", "--name", "Q4", "--subject", "Hi",
                 "--body-text", "a", "--body-html", "<p>b</p>"]) == 2
    capsys.readouterr()

    env.responses["/mail-templates"] = {"data": {"template_id": "tpl_1", "version": 0}}
    assert main(["mail-template", "create", "--name", "Q4", "--subject", "Hi ${handle}",
                 "--body-html", "<p>Hello ${handle}</p>", "--attachment", "att_1", "--yes", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["template_id"] == "tpl_1"


def test_mail_task_full_lifecycle(env, capsys):
    env.responses["/mail-outreach-tasks:precheck"] = {"data": {
        "max_creator_count": 200, "selected_count": 1, "email_count": 1, "eligible_count": 1,
        "platform_groups": [], "senders": [{"mail_sender_id": "s1", "email": "a@b.com", "daily_limit": 200, "remaining_today": 199}],
    }}
    assert main(["mail-task", "precheck", "--platform", "TIKTOK", "--region", "US",
                 "--creator", "c1", "--sender", "s1", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["eligible_count"] == 1

    # Create dry-run emits Idempotency-Key
    assert main(["mail-task", "create", "--name", "Q4", "--platform", "YOUTUBE", "--creator", "yt1",
                 "--sender", "s1", "--subject", "Hi ${handle}", "--body-text", "Hello", "--json"]) == 0
    dry = json.loads(capsys.readouterr().out)["dry_run"]
    key = dry["idempotency_key"]
    assert len(key) >= 8

    env.responses["/mail-outreach-tasks"] = {"data": {"outreach_task_id": "t1", "total_count": 1}}
    assert main(["mail-task", "create", "--name", "Q4", "--platform", "YOUTUBE", "--creator", "yt1",
                 "--sender", "s1", "--subject", "Hi ${handle}", "--body-text", "Hello",
                 "--idempotency-key", key, "--yes", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["outreach_task_id"] == "t1"
    method, path, _, headers, _ = env.requests[-1]
    assert (method, path) == ("POST", "/mail-outreach-tasks")
    assert headers["idempotency-key"] == key

    env.responses["/mail-outreach-tasks/t1/recipients"] = page([
        {"mail_record_id": "r1", "platform": "YOUTUBE", "creator_handle": "yt1",
         "recipient_email": "yt1@creator.com", "state": "SENT", "error_code": None, "sent_at": "2026-12-02T07:06:00Z"}
    ])
    assert main(["mail-task", "recipients", "t1", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"][0]["recipient_email"] == "yt1@creator.com"

    env.responses["/mail-outreach-tasks/t1:cancel"] = {"data": {"outreach_task_id": "t1", "status": "CANCELED"}}
    assert main(["mail-task", "cancel", "t1", "--yes", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "CANCELED"


def test_mail_mcp_annotations():
    pytest.importorskip("mcp")
    import anyio
    from mcp import Client
    from kaloboost.mcp_server import create_server

    async def check():
        async with Client(create_server()) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            assert tools["mail_sender_list"].annotations.read_only_hint
            assert not tools["mail_sender_bind"].annotations.read_only_hint
            assert tools["mail_sender_bind"].annotations.destructive_hint
            assert tools["mail_sender_unbind"].annotations.destructive_hint
            assert not tools["mail_attachment_upload"].annotations.read_only_hint
            assert tools["mail_attachment_delete"].annotations.destructive_hint
            assert tools["mail_template_delete"].annotations.destructive_hint
            assert tools["mail_task_precheck"].annotations.read_only_hint
            assert tools["mail_task_create"].annotations.destructive_hint
            assert tools["mail_task_cancel"].annotations.destructive_hint

    anyio.run(check)

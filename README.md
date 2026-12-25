# kaloboost-skill

Agent skill for [Kaloboost](https://www.kaloboost.com) — a TikTok Shop seller's creator outreach and shop operations: bound shops, shop authorization links, creator lookup, YouTube / Instagram / Shopee creator search, sending and canceling TikTok DMs / target invitations, per-creator results, chatting with creators, collaborations, free samples (including approving / rejecting sample applications) and the content posted for them, affiliate orders and attribution, full shop orders and returns, product details, change events and webhooks.

The skill bundles a zero-dependency CLI (`boost`, Python 3.11+ stdlib only). Installing the skill is all it takes: the agent runs the CLI straight from the skill directory. It covers every endpoint of the Kaloboost OpenAPI v1.

Write commands (`outreach create/create-template/cancel`, `mail-sender verify/bind/update/unbind`, `mail-attachment delete`, `mail-template create/update/delete`, `mail-task create/pause/resume/cancel`, `chat send`, `sample review`, `webhook create/update/rotate-secret/test/replay`, `open-collab settings set` / `sample-rule set` / `add` / `remove`) only print the request until you add `--yes`.

## Install

```sh
npx skills add kalowave-hz/kaloboost-skill               # project-level
npx skills add kalowave-hz/kaloboost-skill -g            # global
```

The repository is public — installing and the upgrade check do not require GitHub authentication.

## Configure

`boost` uses the **KaloData OpenAPI key** — the same key as the [kalodata skill](https://github.com/kalowave-hz/kalodata-skill)'s `kalo` CLI, read from the same place. If `kalo` already works on the machine, there is nothing to do.

Otherwise get a key at [open-center/account](https://www.kalodata.com/open-center/account) → *generate key*, then:

```sh
export KALODATA_API_KEY=<token>
# or persist it (shared with kalo): ~/.config/kalodata/config.toml
boost config set --key <token>
```

Data is scoped to the key's company, which needs a Kaloboost account with shops bound in Kaloboost; `boost shops` lists what the key can see.

Optional settings:

| setting | env | `boost config set` |
|---|---|---|
| default shop for `--shop` | `KALOBOOST_SHOP` | `--shop <SHOP_ID>` |
| endpoint (default `https://open.kaloboost.com/openapi/v1`) | `KALOBOOST_BASE_URL` | `--env prod\|test` or `--base-url <URL>` |
| upgrade notice | `KALOBOOST_NO_UPDATE_CHECK=1` | `--update-check off` |

The upgrade notice compares the CLI version with the newest tag on GitHub (`git ls-remote`) in a detached background process and prints a one-line hint to stderr at most once an hour.

## Usage

```sh
alias boost="python3 skills/kaloboost/scripts/boost.py"

boost                                         # command map + auth status
boost shops                                   # shop ids for --shop
boost outreach list --shop <SHOP_ID> --since 7d
boost sample list --shop <SHOP_ID> --all --status CONTENT_PENDING
boost creator resolve @demo_creator --region US
boost order list --shop <SHOP_ID> --from 30d --all
boost outreach create <CREATOR_OECUID> --shop <SHOP_ID> --text 'Hi ${handle}! Free sample?'   # dry run; add --yes to send
```

Output is token-efficient TOON; add `--json` for raw JSON. Lists are cursor-paged: follow the `More:` hint (it repeats the flags the cursor is bound to) or add `--all`.

## Commands

| Command | Description |
|---|---|
| `boost capabilities` | Features open for this key, creator regions, rate limits |
| `boost shops` | Bound shops (ids for `--shop`) and per-shop capabilities |
| `boost creator resolve` / `get` / `changes` | Match creators, read profile and contact, region change feed |
| `boost resolve-job create` / `get` / `results` | Async resolve of up to 10,000 creators |
| `boost youtube-creator search` / `filter-options` | Find YouTube creators by filters (followers, views, engagement, audience, contact channels); `--region`, no `--shop` |
| `boost instagram-creator search` / `filter-options` | Find Instagram creators by hashtags, followers, engagement, contact channels; no `--region` |
| `boost shopee-creator search` / `filter-options` | Find Shopee creators by category, GMV, orders, clicks, orange tick; `--region` |
| `boost outreach list` / `get` / `recipients` / `templates` | Outreach tasks, progress, per-creator results, templates |
| `boost outreach products` / `upload-image` | Products usable in DMs / invitations, image upload for DM images |
| `boost outreach create` / `cancel` | Send a DM / target invitation (content inline or from a template), stop unsent parts (`--yes`) |
| `boost outreach create-template` | Save a DM / invitation template in Kaloboost (`--yes`) |
| `boost invite-group list` / `get` | Targeted invitation groups of a shop (status, `can_merge`, products) |
| `boost invite-merge precheck` / `create` / `list` / `get` / `skipped` / `cancel` | Precheck & merge invitation groups into `--target`, track per-group/skipped creators, cancel (`--yes`) |
| `boost mail-sender providers` / `list` / `get` / `running-tasks` | Company email sender accounts, quota, and in-flight tasks (no `--shop`) |
| `boost mail-sender verify` / `bind` / `update` / `unbind` | Verify, bind, edit, or unbind SMTP sender accounts (`--yes`, secret redacted in dry run) |
| `boost mail-attachment upload` / `download-url` / `delete` | Upload email FILE / IMAGE (≤10 MB via public gateway), get 5m signed download URL, delete (`--yes`) |
| `boost mail-template list` / `get` / `create` / `update` / `delete` | Company email templates (`body_text` / `body_html` / `body_slate`, optimistic version lock) |
| `boost mail-task precheck` / `preview` / `create` | Email outreach precheck, `${handle}` preview, create multi-platform task (`--yes`, idempotent) |
| `boost mail-task list` / `get` / `recipients` / `content` / `pause` / `resume` / `cancel` | Email tasks, per-recipient status & `recipient_email`, actual sent email, lifecycle control |
| `boost chat list` / `counts` / `open` / `messages` | Creator chat conversations, unread counts, message history |
| `boost chat send` / `upload-image` | Reply with text, image, product / invitation / sample cards (`--yes` to send) |
| `boost chat read` / `status` | Mark conversations read, star / unstar / archive |
| `boost collab list` / `get` | Collaboration records |
| `boost sample list` / `get` / `contents` | Sample requests, fulfillment, posted videos/lives |
| `boost sample review` | Approve / reject a pending sample application on TikTok (`--yes`) |
| `boost content list` / `get` | Creator videos/lives of a shop with metrics |
| `boost order list` | Affiliate orders by order time (≤90-day window) |
| `boost shop-order list` | All orders of a shop with SLA deadlines and payment totals (≤90-day window) |
| `boost shop-return list` | Shop returns, refunds, replacements, and seller to-dos (`--limit 10-50`) |
| `boost product get` | One product of a shop: title, status, category, package, attributes, SKUs (price, sellable stock) |
| `boost shop-auth create` | Generate a one-time TikTok Shop authorization link (`--region` or `--shop`) |
| `boost jump-link` | Link that opens the Kaloboost website signed in as this key's account (for accounts the API won't serve yet; bind a shop there) |
| `boost attribution list` / `get` | Affiliate attribution per order line |
| `boost event list` | Change events of a shop (kept 30 days) |
| `boost webhook list` / `create` / `update` / `rotate-secret` / `test` / `replay` | Event push endpoints (`--yes` for changes) |
| `boost config [set]` | Show or save key, default shop, endpoint |

Exit codes: `0` success, `1` error, `2` usage error.

## Local MCP server

The repository also includes a stdio MCP server exposing every command except `config`
as a tool, e.g. `shops`, `creator_resolve`, `outreach_list`, `sample_list`,
`outreach_create`, `youtube_creator_search` and `webhook_rotate_secret`. It shares the CLI's API client,
configuration and validation. The CLI remains usable with Python's standard library only;
MCP dependencies are installed separately through the `mcp` extra.

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then add this
configuration to your MCP client. This installs directly from GitHub; no PyPI release or
manual clone is required:

```json
{
  "mcpServers": {
    "kaloboost": {
      "command": "uvx",
      "args": [
        "--python", ">=3.11",
        "--from",
        "kaloboost-mcp[mcp] @ git+https://github.com/kalowave-hz/kaloboost-skill",
        "kaloboost-mcp"
      ],
      "env": {
        "KALODATA_API_KEY": "YOUR_API_KEY",
        "KALOBOOST_SHOP": "OPTIONAL_DEFAULT_SHOP_ID"
      }
    }
  }
}
```

For a local checkout, use this configuration (replace the absolute path):

```json
{
  "mcpServers": {
    "kaloboost": {
      "command": "uv",
      "args": [
        "run", "--directory", "/absolute/path/to/kaloboost-skill",
        "--extra", "mcp", "kaloboost-mcp"
      ],
      "env": {
        "KALODATA_API_KEY": "YOUR_API_KEY"
      }
    }
  }
}
```

The client launches and manages the server process. `--python ">=3.11"` lets uv fetch a
suitable Python when the system one is older. If your desktop client cannot find
`uv`/`uvx`, use the executable's absolute path. Existing `boost config set ...` / `kalo`
configuration also works; environment variables take precedence.

Tool names are the command path with `_`, e.g. `resolve-job create` → `resolve_job_create`.
Arguments use flag names without `--` and with `_` for `-`, e.g.
`outreach_list({"shop":"<SHOP_ID>","since":"7d","limit":50})`. Commands that take several
ids use a string array, e.g. `creator_get({"ids":["<CREATOR_OECUID>"]})`; single-id
commands take a named argument, e.g. `outreach_get({"outreach_task_id":"<ID>"})`.
Tools return raw JSON under `data`, matching the CLI's `--json` mode; `json` and `file`
(local file input) are not exposed. Lists return `next_cursor`; pass it back as `cursor`,
or set `all: true`. Creator search tools (`youtube_creator_search`, `instagram_creator_search`,
`shopee_creator_search`, and the matching `*_filter_options`) are read-only and company-scoped; list
filters take string arrays, e.g. `youtube_creator_search({"region":"US","contact":["EMAIL"],"follower_count_min":10000})`.

Write tools (`outreach_create`, `outreach_create_template`, `outreach_cancel`, `chat_send`, `sample_review`,
`webhook_create/update/rotate_secret/test/replay`) send nothing without `yes: true`: they return
a `dry_run` preview plus a `next` hint naming the `idempotency_key` (or `external_id` for
`outreach_create`) to pass along when the user confirms, so a retried call runs at most once.
`outreach_create_template` has no key: a retry after a timeout can leave a duplicate template.
`outreach_upload_image` reads a local JPG/PNG (anything else is refused before upload).
`chat_upload_image` (JPG/PNG/GIF/WebP), `chat_open`, `chat_read` and `chat_status` act at once —
they send nothing to the creator, and take an `idempotency_key` for safe retries.

To run the server manually from a checkout:

```sh
uv run --extra mcp kaloboost-mcp
```

This starts the protocol on stdin/stdout and waits for a client. It does not start an
HTTP server.

## Development

```sh
uv run --with pytest pytest -q     # tests run against a local mock server, no credentials needed
uv run --extra mcp --with pytest pytest -q  # includes MCP protocol and subprocess tests
uv build                          # build an installable wheel and source archive
```

## License

MIT

## KaloPilot skill releases

For managed KaloPilot installations, publish a stable GitHub Release tagged `vX.Y.Z` using the [release notes template](.github/skill-release.md). Summarize user-visible changes under `## What's New` in 1–2,000 characters. Keep developer and standalone upgrade instructions under separate level-two headings. Commits, drafts and prereleases do not prompt managed users. Publish corrections under a new version.

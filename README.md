# actorio-cli

A command-line client and MCP server for Actorio's product search. It wraps the
same search endpoints the web UI uses (products, favorites, Amazon) and
exposes them both as interactive CLI commands and as tools for AI
assistants via the Model Context Protocol.

## Install

Install from PyPI — pipx is recommended so the `actorio` entry point gets an
isolated environment:

```bash
pipx install actorio-cli
# or, if you prefer a plain pip install into your environment:
pip install actorio-cli
```

For development against a local checkout:

```bash
pip install -e ".[test]"
```

Both methods install the `actorio` entry point on your `PATH`.

## Updates

The CLI checks PyPI for a newer release once a day (in the background, so it
never slows a command down) and prints an upgrade notice to stderr:

```
A new version of actorio-cli is available: 0.2.0 (installed: 0.1.0).
Run `pipx upgrade actorio-cli` to update.
```

The notice never touches stdout, so `--json` pipelines stay clean, and it is
disabled while running `actorio mcp`. Skip the check entirely with
`ACTORIO_NO_VERSION_CHECK=1` (useful in CI). `actorio --version` shows the
installed version.

## Authentication

> **Logged in to the old test address before December 2026?** Upgrade (`pipx upgrade actorio-cli`), then log in again. Your
> account, credits and usage are the same.

Log in once per machine using the device-code flow:

```bash
actorio login
```

The CLI prints a short user code and a verification URL. Open the URL in a
browser where you are already signed in to Actorio and approve the request.
The CLI polls until the approval lands, then writes a token to
`~/.actorio/config.json` with file mode `0600`.

To revoke a token, use the Actorio account settings page (coming soon — for
now, contact Actorio support or run `actorio logout` locally to forget the
token on this machine).

## Commands

Every search command accepts `--limit` (server default 20; max 100), `--offset` (default 0) and `--json`.
Without `--json`, results render as a Rich table mirroring the webapp
product table: identifiers (ASIN/EAN/SKU), Amazon + supplier titles,
VAT-aware supplier price (net/gross with EUR equivalents), and
per-marketplace rows (DE/ES/FR/GB/IT) for Amazon price, sellers (with FBA
count), unit profit, unit ROI, monthly sales and monthly profit, plus the
monthly totals. With `--price-reference avg30` the table switches to the
30-day-average price/profit columns, like the webapp toggle. `--json`
returns every field the backend has for each row.

- `actorio login [--label LABEL] [--base-url URL]` — start the device-code
  login flow and store the issued token. Connects to `https://ai.actorio.com`
  unless you pass `--base-url`.
  ```bash
  actorio login --label laptop
  ```
- `actorio logout` — delete the local config file.
  ```bash
  actorio logout
  ```
- `actorio whoami` — print the base URL, your username and email, the token label, and which searches your account can run.
  ```bash
  actorio whoami
  ```
- `actorio products search [QUERY] [filters...] [--limit 20] [--offset 0] [--json]`
  — search the product catalog with the full webapp filter set.
  ```bash
  actorio products search "lego star wars" --country DE --price-max 50
  actorio products search --roi-min 30 --profit-month-min 200 --marketplace DE --missing-fba
  ```
- `actorio favorites search [QUERY] [filters...] [--limit] [--offset] [--json]`
  — search your saved favorites (same filters as products).
  ```bash
  actorio favorites search headphones --json
  ```
- `actorio amazon search [QUERY] [filters...] [--limit] [--offset] [--json]`
  — Amazon Flip: cross-marketplace Amazon-to-Amazon arbitrage. `--store` is
  the source marketplace you buy from; `--marketplace` the target you compare
  against.
  ```bash
  actorio amazon search --store amazon.es --marketplace DE --roi-min 20
  ```
- `actorio products|favorites|amazon export [filters...] [--format csv|xlsx] [--output FILE]`
  — download the full filtered result set (up to 2500 rows), matching the
  web UI's export buttons. Costs 1 credit per 500 rows (rounded up), at most
  5; the same export again within 24 hours is free.
  ```bash
  actorio amazon export --marketplace DE --roi-min 20 --format xlsx -o flips.xlsx
  ```
- `actorio usage` — show your credit balance, allowance and reset date.
- `actorio buy-credits [--no-open]` — open the credit-pack purchase page
  (billing happens in the Actorio web app).
- `actorio mcp` — start the MCP server on stdio. Intended to be launched by
  an MCP-capable client, not run interactively.

### Advanced filters

Every filter the web UI offers is available as a flag on
`products`/`favorites` (and most on `amazon`) search/export commands:

`--country`, `--type` (RTL/WHL/UPL/EXC), `--store` (repeatable),
`--upc-list`, `--asin-list`, `--price-min/max` (supplier price VAT
incl., i.e. the web UI's "Supplier Price" filter), `--marketplace`
(DE/ES/FR/GB/IT), `--price-reference avg30`, `--last-update 24|48`,
`--missing-fba` (keep only complete-FBA listings), `--exclude-multipack`,
`--exclude-variations`, `--exclude-hazmat`, `--exclude-suppressed-buybox`,
`--size` (repeatable), `--category` (repeatable),
`--similarity 0-3`, `--competitive-price-min/max`, `--profit-min/max`,
`--roi-min/max`, `--profit-month-min/max`, `--sales-month-min/max`
(each range has a `--*-logic all` variant: blank = ANY marketplace,
`all` = ALL marketplaces), and `--sort` (e.g. `profit`, `-profit`,
`identifiers`, `price`, `last_scan`, `last_update`).

Plan limits apply exactly as on the web: e.g. filters your plan doesn't
include are ignored/forced server-side, and product exports require the
full-search permission.

## Output formats

By default, results print as a human-friendly Rich table. Pass `--json` for
machine-readable output — this is the format MCP tools and any scripting use.
JSON output includes both `results` and `pagination` (with `total`, `page`,
`per_page`, and `has_more`).

## Connect to Claude (claude.ai, Claude Desktop, Cowork)

> **Connected to the old test address before December 2026?** Remove that
> connector and add the URL below. Your account and credits are the same.

The easiest way to use Actorio from Claude is the hosted remote connector. You
don't need to install anything, and it works in claude.ai, the Claude Desktop
app, **Cowork** and the mobile apps:

1. In Claude, open **Settings → Connectors** and choose **Add custom connector**.
2. Name it `Actorio` and set the URL to:
   ```
   https://ai.actorio.com/mcp
   ```
   Leave the OAuth Client ID/Secret fields under *Advanced settings* empty.
   Claude registers itself automatically.
3. Click **Connect**. Actorio's login page opens. Sign in, review the access
   request and choose **Approve**.
4. In a chat or Cowork task, enable **Actorio** from the tools/connectors menu.

On Team and Enterprise plans, an organization owner may need to add the
custom connector first (Organization settings → Connectors) before members
can connect it. You can revoke access at any time from the Connected Apps page in your
Actorio account, or by removing the connector in Claude.

The remote connector bills against your own Actorio plan and credits. It
needs no `actorio login`.

Search results open as an interactive sheet inside the chat, with up to 2,500
products. Each new search costs 1 credit, charged automatically. Searches with
no matches are free, and so is repeating a search within 24 hours. Sorting,
filtering and follow-up questions are always free. A CSV/Excel download costs
1 credit per 500 rows (rounded up), at most 5, and is free again within 24
hours. Remote tools: `search_products`, `search_favorites`, `search_amazon`, `query_sheet`,
`download_sheet`, `get_usage`.

## Local MCP server (Claude Code, Claude Desktop config, other agents)

To run the server locally over stdio, log in with `actorio login` first and
then point your client at `actorio mcp`.

**Claude Code:**

```bash
claude mcp add actorio --scope user -- actorio mcp
```

**Claude Desktop** (`~/Library/Application Support/Claude/claude_desktop_config.json`
on macOS, `%APPDATA%\Claude\claude_desktop_config.json` on Windows). Desktop
apps don't inherit your shell `PATH`, so use the absolute path from
`which actorio` (with pipx this is usually `~/.local/bin/actorio`):

```json
{
  "mcpServers": {
    "actorio": {
      "command": "/Users/you/.local/bin/actorio",
      "args": ["mcp"]
    }
  }
}
```

Restart Claude Desktop after editing the file. For Cowork, use the remote
connector described above.

The local MCP server exposes these tools, each mirroring the parameters of the
matching CLI command (including all advanced filters):

- `search_products`
- `search_favorites`
- `search_amazon` — Amazon Flip arbitrage search
- `export_results` — saves a CSV/XLSX export to a local path
- `get_usage` — credit balance and reset date

Search responses include `_meta.credits` (cost, remaining, reset) so agents
can track spend. You must `actorio login` on the same machine first. The MCP
server reads the same `~/.actorio/config.json` the CLI writes.

## Config file

Location: `~/.actorio/config.json`, mode `0600`.

Fields:

- `base_url` — the Actorio instance this token was issued for.
- `token` — the bearer token (`act_...`).
- `token_label` — the label supplied at `login` time.

Delete it with `actorio logout`.

## Pagination

Search commands take `--limit` (results per request; server default 20,
max 100) and `--offset` (skip
this many results, default 0). When using `--json`, check
`pagination.has_more` to decide whether to fetch more by increasing
`--offset` by `--limit`.

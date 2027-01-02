# Grocy MCP Server

An [MCP (Model Context Protocol)](https://modelcontextprotocol.io) server that lets AI agents manage a [Grocy](https://grocy.info) instance through natural language: pantry stock, expiry dates, shopping lists, recipes and meal plans. Ships as a **Home Assistant add-on** and also runs standalone.

> **Status:** experimental (0.x). Expect breaking changes.

## Features

- **Inventory** — view stock by location, find expiring items, log purchases, consumption, opening and transfers
- **Shopping list** — view, add products or free text, remove, clear what is ticked, add a recipe's missing ingredients
- **Recipes** — search, check fulfillment against stock, create and edit, add ingredients, upload images, consume a cooked recipe
- **Meal plan** — view, add and remove entries
- **Receipt import** — book a store receipt (e.g. a REWE eBon) as purchases, with sum check, remembered receipt texts and shopping list update
- **Product database** — create and update products, barcodes (look up, add, remove), quantity-unit conversions, Open Food Facts lookup

Tools accept human-readable names and resolve them to Grocy IDs. Ambiguous matches are surfaced instead of guessed.

## Installation

### Home Assistant add-on

1. In Home Assistant go to **Settings → Add-ons → Add-on Store → ⋮ → Repositories** and add:
   ```
   https://github.com/rabefabi/grocy-mcp
   ```
2. Install **Grocy MCP Server**, set `grocy_url` and `grocy_api_token`, start it.

| Option            | Required | Description                                                          |
|-------------------|----------|----------------------------------------------------------------------|
| `grocy_url`       | yes      | Base URL of your Grocy instance, e.g. `http://a0d7b954-grocy` ([DOCS.md](DOCS.md#configuration)) |
| `grocy_api_token` | yes      | API key from Grocy (**Settings → Manage API keys**)                  |
| `log_level`       | no       | `debug`, `info`, `warning`, `error` (default `info`)                 |

The add-on publishes no port by default, because the MCP endpoint has no authentication. [DOCS.md](DOCS.md#connecting-an-mcp-client) describes how to connect a client: by enabling port **8001** or through nginx with TLS and a token.

### Docker (standalone)

```bash
cp .env.example .env   # set GROCY_URL, GROCY_API_TOKEN and MCP_BEARER_TOKEN
docker compose -f docker-compose.grocy-mcp-standalone.yml --env-file .env up -d --build
```

The MCP server has no authentication of its own, so the compose file puts
[Caddy](https://caddyserver.com) in front of it ([`Caddyfile.standalone`](Caddyfile.standalone)).
Only Caddy's HTTPS port is published; the MCP server's port stays inside the
Docker network. Caddy

- terminates TLS. By default the certificate comes from Caddy's own CA, so a
  client either trusts that CA (`docker compose -f docker-compose.grocy-mcp-standalone.yml cp caddy:/data/caddy/pki/authorities/local/root.crt .`)
  or skips certificate verification. With `MCP_TLS` set to an email address and
  `MCP_SITE_ADDRESS` to a public domain that points at the host, Caddy gets a
  public certificate instead; this needs `MCP_HTTPS_PORT=443`.
- rejects clients outside private networks with `403`. `MCP_ALLOWED_IPS` takes
  other ranges, separated by spaces, in Caddy's `remote_ip` syntax.
- rejects requests without `Authorization: Bearer <MCP_BEARER_TOKEN>` with `401`.
  The token has no default; generate one with `openssl rand -hex 32`. Only the
  scanner page works without it, see [Who can open the page](#who-can-open-the-page).

The endpoint is `https://<MCP_SITE_ADDRESS>:<MCP_HTTPS_PORT>/mcp`, by default
`https://localhost:8443/mcp`; the [scanner page](#scanner-page) is at `/scan`.

### Local (development)

```bash
cp .env.example .env
uv sync
just grocy-mcp-run staging     # runs against the Grocy in .env
```

| Variable          | Required | Description                                          |
|-------------------|----------|------------------------------------------------------|
| `GROCY_URL`       | yes      | Base URL of your Grocy instance (no trailing slash)  |
| `GROCY_API_TOKEN` | yes      | API key from Grocy                                   |
| `LOG_LEVEL`       | no       | `debug`, `info`, `warning`, `error` (default `info`) |
| `MCP_PORT`        | no       | Port the server listens on (default `8000`)          |
| `DATA_DIR`        | no       | Directory for the scan list and document uploads (default `data`) |

## Connecting an MCP client

The server speaks **Streamable HTTP** at `http://<host>:<port>/mcp`. `/health` answers `200` as long as the server runs; the body says whether Grocy is `reachable` or `unreachable`.


Example client config for the standalone Docker setup:

```json
{
  "mcpServers": {
    "grocy": {
      "type": "http",
      "url": "https://<host>:8443/mcp",
      "headers": { "Authorization": "Bearer <MCP_BEARER_TOKEN>" }
    }
  }
}
```

The server itself has no client authentication: put it behind a proxy that checks a token (Caddy in the standalone setup, nginx for the add-on, see [DOCS.md](DOCS.md#connecting-an-mcp-client)) or only expose it inside a trusted network.

## Scanner page

`/scan` on the server is a small page, built for a phone. It opens on the *Scan list* with the camera running; the ☰ menu leads to *Upload*.

**Scan signals.** Each camera scan beeps, vibrates and flashes once its result is clear: one high beep and green for a product Grocy knows; two rising beeps and amber for a new code that Open Food Facts knows; a low buzz and red for a code neither knows (also when Open Food Facts is unreachable).

**Scan list.** Scan products as you use them; scanning a code again counts it up. For an opened package, tap the number and pick ¼, ½ or ¾. Products without a barcode go in the same field by name, or scan their Grocycode: the DataMatrix or Code 128 label Grocy makes for a product (`grcy:p:<id>`). It counts one purchase unit of the product, like a product added by name. Then, per product:

- swipe right to **open** it, swipe left to **consume** it in Grocy, or tap it for the buttons *Consume*, *Open*, *Remove* and − / +.

The bar at the bottom does the same for all products: *Consume* or *Open*. Each line shows its package size (`× = 500 g`) and the stock per location. Consume takes the started package first (the rest of an opened one, else the fraction left in stock), then full ones, never more than is there; open takes unopened stock. The swipe and the buttons show what will be booked before you let go, and *All* lists it before asking. A booked product leaves the list, and *Undo* in the message that follows puts back both the stock and the line. A product without a known package size (bought in g, say, such as spices in a jar) asks for the amount in its stock unit when you consume or open it by itself; the bar at the bottom leaves it out. Products Grocy does not know stay for your assistant. The assistant reads the list with `get_scan_list` ("what is this", "put these together": products with their stock per location, unknown codes with the Open Food Facts hint) and changes lines with `update_scan_list` (a typed name is an existing product, a count, a line to drop); it stays until you choose *Empty the scan list* in the menu or the assistant clears it.

**Inventory.** Scan every package of one location onto the scan list (an opened one as ¼, ½ or ¾; products without a barcode by name) and tell your assistant it is the inventory of that location. With the `grocy-inventory-count` skill it previews the booking (`book_scan_list_as_inventory`: scans times package size in the stock unit, compared to the stock there, plus what Grocy has there that you did not scan), resolves unknown items with you and books after you confirm. Booked products leave the list.

**Document upload.** If your chat client does not pass attachments on to the assistant, choose *Upload* in the menu and then *Choose PDF or photos* (a receipt such as a REWE eBon, a page from a cookbook; up to 10 MB per file) and tell your assistant. The server keeps the text of a PDF or a smaller copy of a photo, for 3 days; the list on that screen shows what is stored, tap a PDF to preview its text, ✕ deletes an entry. Photos (JPEG, PNG, WebP) need an assistant that can see images: the server does no text recognition, and a PDF without text is refused, so photograph the page instead. Take several photos of a long receipt, top to bottom. The assistant reads it with `list_document_uploads` and `get_document_upload`; the `grocy-receipt-import` skill books a receipt from it with `purchase_receipt(document_id=...)`, which deletes the upload, and `grocy-recipe-import` imports a recipe from it.

In Home Assistant the add-on shows the page as the sidebar panel *Grocy Scanner* (see [DOCS.md](DOCS.md#scanner-in-the-sidebar)); inside a frame the menu offers *Open in new tab* in case the camera is blocked there.

The camera needs Chrome on Android and HTTPS; other browsers can type the barcode digits. The scan list and document uploads are kept in `DATA_DIR`.

### Who can open the page

The page and its API have no authentication of their own, so serve them only behind a reverse proxy in a trusted network.

In the [standalone setup](#docker-standalone) the page needs no token, because a browser cannot send one. **Anyone in the networks that `MCP_ALLOWED_IPS` allows (by default all private networks) can open it, see products, stock and uploaded documents, and book stock in Grocy.** Everyone else gets `403`.

To narrow this, list devices or ranges in `.env`, for example `MCP_ALLOWED_IPS=192.168.1.20 192.168.1.32/28`. The list also applies to `/mcp`, so include your MCP client's machine; a client on the Docker host itself must then use the host's LAN address, not `localhost`. Do narrow it if the port is reachable from the internet: by default Docker passes IPv6 connections on with a private address of its own, which the default list allows.

## Skills

[`skills/`](skills/) contains skill documents (`SKILL.md`) that teach an AI agent the right tool sequences for each workflow: inventory, inventory count (with the scanner page), receipt import, shopping list, recipe discovery, recipe import, meal planning, product management and a household profile. Load them into your MCP client alongside the server.

## Development

Requires Docker, [just](https://just.systems/) and [uv](https://docs.astral.sh/uv/) with Python 3.13+. Run `just` to list all recipes.

```bash
just grocy-up      # start a local Grocy test instance (http://localhost:9283, admin/admin)
just grocy-token   # write an API key to .env.grocy.test
just grocy-seed    # load representative test data
just grocy-test    # run the test suite (extra args are passed to pytest)
just grocy-down    # remove the test instance
just typecheck     # type-check src/ with pyright
```

See [CLAUDE.md](CLAUDE.md) for project structure and conventions, and [docs/adr/](docs/adr/) for architecture decisions.

## License

Apache License 2.0 — see [LICENSE](LICENSE) and [NOTICE](NOTICE).

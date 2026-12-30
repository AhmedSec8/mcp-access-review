# `run` on real servers

Everything on this page was made with MCP servers this project did not write,
as published on npm and PyPI, on 30 December 2026. Listing their tools needs no
account; no tool was called.

## Fourteen servers in one run

An ordinary `.mcp.json` with 16 servers, then `init` and `run`. Fourteen
answered, with 253 tools:

| Server | Version | Tools |
|---|---|---|
| @modelcontextprotocol/server-everything | 2.5.1 | 16 |
| @modelcontextprotocol/server-filesystem | 2.6.0 | 18 |
| @modelcontextprotocol/server-memory | 2.2.4 | 9 |
| @modelcontextprotocol/server-sequential-thinking | 2.2.2 | 1 |
| @playwright/mcp | 0.0.88 | 25 |
| @upstash/context7-mcp | 4.9.21 | 2 |
| firecrawl-mcp | 3.47.0 | 41 |
| @notionhq/notion-mcp-server | 2.7.0 | 24 |
| @supabase/mcp-server-supabase | 0.23.0 | 37 |
| chrome-devtools-mcp | 1.17.0 | 38 |
| mcp-server-kubernetes | 4.2.5 | 23 |
| mcp-server-time | 2026.12.25 | 3 |
| mcp-server-fetch | 2026.12.25 | 1 |
| mcp-server-git | 2026.12.25 | 15 |

The other two were reported as not read, each with its own words, and the
command ended with 2:

- @stripe/mcp 0.3.4 passes its key on to Stripe, which refused the made-up one;
  the server then never answered.
- mcp-server-sqlite 2025.4.25 stops at the start with an `AttributeError`: it
  names no upper version for the MCP library, and today's library no longer has
  what it uses.

What the text checks said about the 253 tools: no invisible characters, and no
text that speaks to the model instead of describing the tool. So on this set
they raised no false alarm; whether they would find a real case is shown only
by the unit tests. Twelve tools take an address, which the report names because
such a tool reaches whatever its server can reach.

## Two months of changes

[`examples/published-servers`](../examples/published-servers) has eight of
these servers with fixed versions, a classification of all 110 tools and the
reviewed list. For this comparison the reviewed list was written with the
versions of late October 2026 and `run` was then started with those of
December:

| Server | October | December | New tools | Changed |
|---|---|---|---|---|
| filesystem | 2.1.0 | 2.6.0 | 4: `append_file`, `copy_file`, `delete_file`, `delete_directory` | 14 |
| memory | 2.0.1 | 2.2.4 | - | 9 |
| everything | 2.1.0 | 2.5.1 | - | 2, one of them the server's instructions |
| playwright | 0.0.84 | 0.0.88 | - | 5 |
| kubernetes | 4.2.1 | 4.2.5 | - | 2 |
| git | 2026.10.28 | 2026.12.25 | 3: `git_diff_summary`, `git_merge`, `git_remote` | 11 |
| fetch | 2026.10.28 | 2026.12.25 | - | 1 |
| time | 2026.10.28 | 2026.12.25 | 1: `get_time_ago` | 2 |

Eight new tools and 45 changed ones, plus one change of a server's
instructions. The two new tools that matter most here are `delete_file` and
`delete_directory`: an assistant that was set up in October with a file server
that could not delete anything can do so after the update, if the version was
not fixed. The report:
[English](evidence/published-servers/review.en.html),
[Arabic](evidence/published-servers/review.ar.html).

These are ordinary updates by the servers' authors, not attacks. The point is
that a client which starts `...@latest` takes them without anybody looking.

## Repeat it

```sh
git clone https://github.com/AhmedSec8/mcp-access-review
cd mcp-access-review
uv run mcp-access-review run --config examples/published-servers/mar.toml
```

It ends with "nothing is open". Put the October versions from the table into
`mar.toml`, run it with `--write-lock`, put the December ones back and run it
again to see the comparison. GitHub runs the first command on every push.

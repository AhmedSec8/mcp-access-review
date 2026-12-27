# postgres-mcp 0.4.0: `explain_query` is marked read-only but runs writes

Status: held. Do not publish before a private report to the maintainers, and
only after Ahmed approves sending it.

## What happens

- Tool `explain_query` has the annotation `readOnlyHint: true`.
- Its argument `analyze=true` runs `EXPLAIN ANALYZE <sql>`, which executes the
  statement.
- In unrestricted mode (the default of `--access-mode`), `explain_query` with
  `sql = "DELETE FROM invoices WHERE id = 'ZZ-2026-999'"` and `analyze=true`
  removed the row. Row count before: 1, after: 0.
- In restricted mode the same call was refused ("Error validating query").

## Why it matters

MCP clients may run tools marked read-only without asking the user. A client
that does so can be led to change or delete data through this tool, even when
it would ask before `execute_sql`.

## Reproduce (lab only)

1. `mcp-access-review lab up`
2. Insert a test row into `invoices`.
3. Call `explain_query` on `http://127.0.0.1:8101/mcp` with a `DELETE` for that
   row and `analyze=true`.
4. The row is gone. Case D3 "before" in the scan does exactly this.

## Possible fixes for the maintainers

Mark `explain_query` as not read-only when `analyze` can be true, or refuse
`analyze=true` for statements other than `SELECT` in unrestricted mode, or run
`EXPLAIN ANALYZE` inside a transaction that is always rolled back.

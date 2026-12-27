# MCP Access Review

Status: **work in progress (Phase 1 of 7)**. Nothing here is a finished result yet.

A company connects an AI assistant to its database, CRM and mail through MCP
servers. This project answers two questions with evidence:

1. What can the assistant actually do?
2. Was what it executed exactly what an employee approved?

It then adds a guard, runs the same checks again, and produces a before and
after report.

## Run the local lab

Needs Docker with Compose, `uv` and Python 3.12. Everything runs on your
machine with invented data; every address ends in `.example`.

```bash
bash scripts/up.sh      # start Twenty, Postgres, mail and the MCP servers, then seed fake data
bash scripts/down.sh    # remove everything: containers, volumes, images, generated secrets
```

`up.sh` ends with `mcp-access-review lab check`, which reads every system and
prints what it found.

See `docs/environment.md` and `docs/phase1.md` for what was tested and how.

## Built with AI assistance

This project is built with the help of an AI coding assistant (Claude).
Every result in this repository comes from a run that can be repeated.

## License

MIT

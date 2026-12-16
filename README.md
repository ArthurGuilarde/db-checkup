# DB-Checkup

**A friendly health check for PostgreSQL and MySQL: it finds what is slow or wrong, explains it in plain language, and tells you what to do, matched to your database version.**

🇧🇷 [Leia em português](README.pt-BR.md)

DB-Checkup is a portable desktop app for DBAs, including beginners. Connect to a database, run the diagnostics, and for every finding you get the technical name, a simple explanation, and a suggested fix with the exact command and links to the official docs. It starts **read-only**: nothing changes in your database unless you turn safe mode off, on that connection, and confirm.

![A diagnostic run on MySQL 8.4: findings with technical term and plain explanation](docs/img/diagnostico-mysql.png)

## Download

Grab the latest release from the [releases page](https://github.com/ArthurGuilarde/db-checkup/releases):

- `DB-Checkup.exe`: portable Windows build, no installer. Double-click and go.
- `dbcheckup-rules-<version>.json`: the rules package, with its SHA-256. The app already ships with one; import a newer one to update the rules without updating the app.

> The executable is not code-signed yet, so Windows SmartScreen may show a warning the first time. Choose *More info* → *Run anyway*.

## What it does

- **Diagnostics by database version.** 24 rules for PostgreSQL 17 and MySQL 8.4 across five areas: indexes, tables, locks, connected clients, and access logs. Each rule is written for the version it targets.
- **Findings a beginner can act on.** Technical term and plain-language explanation side by side, a suggested command (copy it, or run it from the finding), and the official documentation for that version.
- **Safe by default.** Every connection starts in read-only safe mode. Acting on the database needs safe mode turned off for that connection, a look at the exact command, and a confirmation.
- **Connected clients with history.** Who is connected, doing what, for how long, plus a 7-day history sampled every 30 seconds while the app is open.
- **Lock chains.** See who blocks whom, on which object, and since when.
- **SQL editor.** Run queries per connection, edit results directly in the grid with a SQL preview before saving (`Ctrl+S`).
- **ER diagram.** Crow's-foot notation read from the live schema, with search, filters, an inspection panel, and a neighbourhood mode for databases with hundreds of tables.
- **Compare.** The same action side by side across databases and versions: the query, the suggested command, the explanation.
- **Reports.** Export any diagnostic tab to Markdown or PDF.
- **Portuguese and English** interface.
- **Passwords in your OS keychain**, never in a file.

![ER diagram in crow's-foot notation, with search, filters and the inspection panel](docs/img/diagrama-er.png)

![Compare: the same action on PostgreSQL 17 and MySQL 8.4, side by side](docs/img/comparativa.png)

![Lock chain on PostgreSQL 17: blocker, waiter, and the finding that explains it](docs/img/bloqueios-pg.png)

![Connected clients with problems column, history and filters](docs/img/clientes-pg.png)

![Access logs on PostgreSQL 17: who connected, from where, with which program](docs/img/logs-de-acesso-pg.png)

![Finding on MySQL 8.4, English interface](docs/img/diagnostico-achado-mysql-en.png)

## Supported databases

| Database | Version | Status |
| --- | --- | --- |
| PostgreSQL | 17 | Supported |
| MySQL | 8.4 | Supported |

Other versions, MariaDB and managed cloud services are planned. Version support comes from the rules package: the app reads the server version and picks the closest matching set of rules. Today it connects to servers reachable from your machine (no SSH tunnel or SSL options yet).

## User guide

[English](docs/guia/GUIA-en.md) · [Português](docs/guia/GUIA-pt.md)

## Run from source

Requires [uv](https://docs.astral.sh/uv/) (it downloads Python 3.12 if needed) and Node 22.

```bash
# 1. Build the UI into src/dbcheckup/web/
cd ui && npm ci && npm run build && cd ..

# 2. Create the venv and run the app
uv sync
uv run dbcheckup

# Lint, types and tests
uv run python scripts/check.py

# Portable executable (produces dist/DB-Checkup.exe, on Windows)
uv run --group build python scripts/build_exe.py
```

Built with Python 3.12, pywebview, psycopg 3 and PyMySQL; the UI is TypeScript with Vite and CodeMirror 6. App data lives in a local SQLite file.

## License

Copyright (C) 2026 Arthur Guilarde. DB-Checkup is free software under the [GNU General Public License v3.0 or later](LICENSE): you can use, study, modify and share it, and any distributed derivative must stay under the same license, with the source available.

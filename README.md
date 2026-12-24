# DB-Checkup

**A friendly health check for PostgreSQL and MySQL: it finds what is slow or wrong, explains it in plain language, and tells you what to do, matched to your database version.**

🇧🇷 [Leia em português](README.pt-BR.md)

DB-Checkup is a portable desktop app for DBAs, including beginners. Connect to a database, run the diagnostics, and for every finding you get the technical name, a simple explanation, and a suggested fix with the exact command and links to the official docs. It starts **read-only**: nothing changes in your database unless you turn safe mode off, on that connection, and confirm.

![Findings on MySQL 8.0: a duplicate index with the technical term, plain explanation, suggested command and 8.0 documentation](docs/img/en/achados-mysql.png)

## Download

Grab the latest release from the [releases page](https://github.com/ArthurGuilarde/db-checkup/releases):

- `DB-Checkup.exe`: portable Windows build, no installer. Double-click and go.
- `dbcheckup-rules-<version>.json`: the rules package, with its SHA-256. The app already ships with one; import a newer one to update the rules without updating the app.

> The executable is not code-signed yet, so Windows SmartScreen may show a warning the first time. Choose *More info* → *Run anyway*.

## What it does

- **Diagnostics by database version.** More than 50 rules for PostgreSQL 15 to 19 and MySQL 8.0, 8.4, 9.7 and 26.10 across indexes, tables, locks, connected clients, access logs, and audit readiness, with a counters-context banner that says how old the server statistics are. Each rule is written for the version it targets, and the documentation links point to that version.
- **Findings a beginner can act on.** Technical term and plain-language explanation side by side, a suggested command (copy it, or run it from the finding), and the official documentation for that version. Progress per rule, a time limit per query, and grouped findings keep big databases readable.
- **Safe by default.** Every connection starts in read-only safe mode. Acting on the database needs safe mode turned off for that connection, a look at the exact command, and a confirmation.
- **Inventory and table maintenance.** Every table and index with size, recent use (active, idle, inactive), fragmentation and statistics age, with `OPTIMIZE TABLE` / `ANALYZE TABLE` on MySQL and `VACUUM` / `ANALYZE` on PostgreSQL, showing the before and after. Filter by use and export the list to CSV or xlsx.
- **Sessions with history.** Who is connected, doing what, for how long, with a master-detail inspection panel. Filter by several states at once, mark sessions and cancel their queries or end them in a batch, and see Duration against the server's own time limit. A 7-day history, grouped per client and easy to read, keeps rollbacks and the rows and tables each session locked, and you can open the history of any database user, even one with no session open right now, with the IP and program each session came from. Long queries come whole, ready to copy; when the server itself only keeps the beginning, the app says so and names the setting to raise.
- **Locks.** Who blocks whom, on which object, and since when, plus the open transactions already holding locks before anyone is waiting.
- **Server and users.** Session and connection limits with their peak, user activity over the last two months, and limit changes as confirmed actions.
- **Heaviest queries.** Top N overall, for a whole database or schema, or for one table, with local snapshots to compare two moments.
- **Track a query.** Mark a query, from Heaviest queries or from a session, and the app keeps every run of it (duration, rows read and rows locked) while it is open. When you change the query, it compares the previous version with the current one: how many times faster or slower, and the change in rows read and locked, in a chart of every run with one colour per version, plus the text that changed. Runs the app could not see one by one are counted as a batch, with the average. Works on PostgreSQL and MySQL, with nothing installed on the server.
- **Access logs.** Who connected, from where, with which program, and the refused attempts (PostgreSQL stderr, csvlog and jsonlog).
- **SQL editor.** Run queries per connection, see how long the current one has been running and stop it, set your own time limit (or none), and edit results directly in the grid with a SQL preview before saving (`Ctrl+S`).
- **ER diagram.** Crow's-foot notation read from the live schema. It opens blank with the database > schema > table tree in view and reads the database only on Refresh, with the tables you ticked. Then search, filter, inspect, and follow the lineage: change Hops or Direction and the diagram redraws on its own with the tables within N foreign-key hops of any table, upstream, downstream, or both. The table's inspection panel shows a sample of its rows and lets you change column types, nulls and defaults or create indexes: the app writes the SQL, says whether each command locks the table, copies it or can lose data, and checks everything again before it runs.
- **Users and Access.** One tab for every account: whether it can log in, whether it is in use, its groups and password, with filters. Users and Groups on side-by-side sub-tabs, with each user's permissions and where they come from (direct, inherited from a group, inheritance off). In the inspection panel, what a user or group already has is kept apart from the area to grant and revoke. Create, deactivate, reactivate or remove users, one by one or several at once, reset passwords and their expiry, create groups, grant or revoke by database, schema or many tables at once (with default privileges), reconcile a group's permissions on PostgreSQL, and clone the permissions of one user or group onto another in a single preview with every GRANT and REVOKE. Every change is a confirmed action with the exact command; passwords are never stored.
- **Table listening.** Choose a set of tables and the app records, while it is open, who uses them, who holds locks and who waits, with I/O per table, the heaviest queries that touch them, a timeline, and a report of the period. Everything stays on your computer.
- **Audit.** Readiness: how well each database can answer who, when, from where, what and with which result (the five questions behind LGPD art. 37), and what is missing. Guided rollout: the audit trail table and triggers as a confirmed action, with step-by-step instructions for what needs a server restart. Trail: search who did what, with the before and after of each change.
- **Compare.** The same action side by side across databases and versions: the query, the suggested command, the explanation.
- **Action history.** Every action the app ran on a database, with the exact command, result and duration; passwords never appear.
- **Know what your database user can do.** When you create a connection the app shows the recommended permissions by category (Read, Monitoring, Operation, Administration) with an example script for each, and checks the privileges when it connects. Parts of the app the user cannot use are greyed out, with the reason.
- **Settings and reports.** Adjustable thresholds, global or per connection; export any diagnostic tab to Markdown or PDF, and any grid to CSV or xlsx, with the module and table written in the file.
- **One consistent interface.** The same grid on every screen (sort, move, resize and choose columns, paginate), the same loading indicator, a copy button on every SQL block, an inspection panel you can resize, and each screen keeps its state while the app is open. Grids, the inspection panel and Compare fit the space left, not the window width. Dialogs are native (Tab stays inside, Esc closes), menus and tabs work with the keyboard (arrows, Home and End), tips reach the keyboard too, and row selection is announced to screen readers.
- **Keeps working while you do.** The active connection is kept alive while idle and reconnects on its own if the server or the network drops it. Long actions can be minimized to a tray in the corner, and the result opens when you ask for it.
- **Portuguese and English** interface, collapsible side menu, window or full-screen layout.
- **Passwords in your OS keychain**, never in a file.

## Screenshots

All screenshots are from DB-Checkup v1.4.0, running against the bundled test databases (PostgreSQL and MySQL 8.0 with the load scenarios), never real data. The interface is shown in English here; the Portuguese set is in [`docs/img/pt/`](docs/img/pt/) and the [Portuguese README](README.pt-BR.md).

![Findings on MySQL 8.0: a duplicate index with the technical term, plain explanation, suggested command and 8.0 documentation](docs/img/en/achados-mysql.png)

![Findings on PostgreSQL: tables without a primary key, with the fix and the version's documentation](docs/img/en/achados-pg.png)

![Inventory on MySQL 8.0: size, recent use, free space, statistics age, use filter and CSV / xlsx export](docs/img/en/inventario-mysql.png)

![Heaviest queries on PostgreSQL, by total time, with snapshots and a Track button on each query](docs/img/en/consultas-pg.png)

![Heaviest queries on MySQL 8.0 filtered by a whole database, with the note that explains what the filter includes](docs/img/en/consultas-schema-mysql.png)

![Track a query on MySQL 8.0: the current version, a previous one as baseline, and how to recognise the next runs](docs/img/en/acompanhar-dialogo-mysql.png)

![Track tab on MySQL 8.0: previous and current version side by side, how many times faster, and a chart of every run with one colour per version](docs/img/en/acompanhar-mysql.png)

![Lock chain on PostgreSQL: blocker, waiter, and the finding that explains it](docs/img/en/bloqueios-pg.png)

![Sessions on PostgreSQL: several states at once, batch cancel or end, the problems column and idle-in-transaction sessions](docs/img/en/sessoes-pg.png)

![Session history of a database user, with the IP each session came from: a timeline coloured by the worst state and the latest points with the query that was running](docs/img/en/historico-sessoes-usuario-pg.png)

![Access logs on PostgreSQL: connections and refused attempts](docs/img/en/logs-de-acesso-pg.png)

![Server on PostgreSQL: connection limit, peak and time limits with what each one means](docs/img/en/servidor-pg.png)

![Server on MySQL 8.0: connections, peak, and timeouts](docs/img/en/servidor-mysql.png)

![Users and Access on PostgreSQL: every account on one row, with its state, activity, groups, password and filters](docs/img/en/usuarios-pg.png)

![Users and Access on PostgreSQL: one user in the inspection panel, with the actions and the permissions inherited from a group](docs/img/en/acessos-usuario-pg.png)

![Granting on many tables at once on PostgreSQL: the schema and table tree, with a whole schema and four more tables ticked](docs/img/en/conceder-tabelas-pg.png)

![Groups on PostgreSQL: a group's permissions by schema, with the table the group cannot read](docs/img/en/acessos-grupo-pg.png)

![Reconcile on PostgreSQL: the objects missing the permission the model expects, each fixed with a confirmed command](docs/img/en/acessos-reconciliar-pg.png)

![Several users at once on MySQL 8.0: four accounts ticked and the actions that apply to all of them](docs/img/en/usuarios-em-lote-mysql.png)

![Table listening on PostgreSQL: timeline of accesses, locks and waits, and what was recorded for the table set](docs/img/en/escuta-pg.png)

![Table listening on MySQL 8.0: sessions using and locking the tables, with metadata locks](docs/img/en/escuta-mysql.png)

![Audit readiness on PostgreSQL: who, when, from where, what and with which result, and what is still missing](docs/img/en/auditoria-prontidao-pg.png)

![Guided audit rollout on MySQL 8.0: the exact commands the app can apply, as a confirmed action](docs/img/en/auditoria-implantacao-mysql.png)

![Audit trail on PostgreSQL: who changed what, when and from where, with the before and after of one change](docs/img/en/auditoria-rastro-pg.png)

![ER diagram in crow's-foot notation, with the database > schema > table tree to choose what to load](docs/img/en/diagrama-er.png)

![ER diagram lineage: tables within two foreign-key hops of order_items, with the distance on each table](docs/img/en/diagrama-er-linhagem.png)

![ER diagram inspection on PostgreSQL: the Data tab with a sample of the table's rows, and the buttons to alter the table or create an index](docs/img/en/er-dados-pg.png)

![Altering a table from the ER diagram on MySQL 8.0: the column's new type, the SQL written by the app and the warning that it blocks writes](docs/img/en/er-alterar-tabela-mysql.png)

![Creating an index from the ER diagram on PostgreSQL without blocking writes, with a warning about a similar index](docs/img/en/er-criar-indice-pg.png)

![SQL editor on PostgreSQL with the result in the grid](docs/img/en/editor-sql-pg.png)

![SQL editor on PostgreSQL with a long query running: elapsed time and the Stop button](docs/img/en/editor-consulta-longa-pg.png)

![The same query minimized to the tray in the corner while another tab is in use](docs/img/en/bandeja-pg.png)

![Compare: the same action on PostgreSQL and MySQL 8.0, side by side](docs/img/en/comparativa.png)

![New connection on PostgreSQL: the recommended permissions by category, each with an example script](docs/img/en/nova-conexao-pg.png)

![Action history: every intervention with the exact command, result and duration](docs/img/en/historico-de-acoes.png)

![Settings: diagnostic thresholds, global or per connection](docs/img/en/configuracoes.png)

## Supported databases

| Database | Version | Status |
| --- | --- | --- |
| PostgreSQL | 15, 16, 17, 18, 19 | Supported |
| MySQL | 8.0, 8.4 (LTS), 9.7 (LTS), 26.10 (current Innovation) | Supported |

Each version has its own rules and is tested against a real server. Other versions (PostgreSQL 14, MySQL Innovation releases 9.0 to 9.6 and 26.7) still connect, use the rules of the closest version and show a notice. MariaDB and managed cloud services are planned. Version support comes from the rules package: the app reads the server version and picks the closest matching set of rules. Today it connects to servers reachable from your machine (no SSH tunnel or SSL options yet).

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

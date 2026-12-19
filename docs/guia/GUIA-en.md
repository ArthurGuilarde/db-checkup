# DB-Checkup user guide

> Português: [GUIA-pt.md](GUIA-pt.md)

DB-Checkup shows, in plain language, what is wrong or slow in your PostgreSQL (15 to 19) or MySQL (8.0, 8.4, 9.7 or 26.10). It runs on your computer, with no installation, and **starts read-only**: nothing changes in the database while safe mode is on.

## 1. Open it and pick a language

Download `DB-Checkup.exe` from the [releases page](https://github.com/ArthurGuilarde/db-checkup/releases) and double-click it. The first time, the app asks for a language (Portuguese or English). You can switch any time in the top right corner.

## 2. Connect to a database

1. In **Connections**, create a connection: name, database (PostgreSQL or MySQL), host, port, user and password. For PostgreSQL, also give the database name.
2. Click **Test**: the app shows the detected version and which part of the rules package it will use.
3. **Save**. The password goes to the system vault (Windows), never to an app file.
4. **Connect**: the connection stays open while the app is open and takes you straight to Diagnostics.

## 3. Diagnostics

In **Diagnostics**, the tabs show findings by area: overview, indexes and tables, locks, connected clients and access logs. Each finding shows the **technical name** and a **plain explanation** side by side, plus a suggestion from the rules.

- **Clients:** who is connected, with the last 7 days of history (one reading every 30 s while the app is open).
- **Locks:** who blocks whom.
- **Indexes and tables:** duplicate, redundant or unused indexes, and tables without a primary key.

## 4. Safe mode

Every connection starts with **safe mode on**: the app only reads, and buttons that change the database are blocked. To act (end a session, drop an index, turn on logs), turn safe mode off **for that connection**, confirm, check the exact command that will run and confirm again. Afterwards the app shows what happened in the database.

## 5. SQL editor

In **SQL editor**, write and run commands on the chosen connection. `Ctrl+Enter` runs the selection or the command under the cursor. The text is kept per connection. With safe mode on the editor is read-only. With it off, commands that change the database ask for confirmation first. Table results can be edited in the grid itself, with a SQL preview before saving (`Ctrl+S`).

## 6. ER diagram

**ER diagram** draws the tables and relations read from the database, in crow's foot notation. Drag, zoom, and use the sidebar to search tables and columns. On databases with more than 150 tables the diagram opens with only the neighborhood of one table (and says how many of how many are shown); pick another table in the list or click **Show all**.

## 7. Compare

**Compare** shows the same action side by side in two databases or versions (for example, "idle session with an open transaction" on PostgreSQL 17 and MySQL 8.4): the query, the suggested command and the explanation. Each command has a **Copy** button.

## 8. Updating the rules

The rules live in a **package** separate from the app, with its own version (the app ships one built in).

1. Download `dbcheckup-rules-<version>.json` and the SHA-256 published next to it, on the releases page.
2. In **Diagnostics**, **Rules package** panel, click **Import package…** and choose the file.
3. Check that the SHA-256 shown matches the published one.

The app only accepts a package **newer** than the one in use and rejects invalid files without changing anything.

## 9. Export a report

Each **Diagnostics** tab has the **Export report (.md)** and **Print / save as PDF** buttons. The report covers only the open tab (there is no all-in-one report) and has the date and time, the connection (no password), the database and rules package versions, the findings with explanation and suggested command, and the tab data.

- **.md:** opens the system "Save as" dialog; pick the folder and name.
- **PDF:** opens the print window; choose **Save as PDF**.
- **Without admin rights:** the report only has what your user was able to read, and a **What could not be read** section lists what was left out. You can hand the document to whoever administers the server.

## Common problems

- **Password asked again:** the system vault was not available; the app asks for the password on every connection.
- **Empty diagnostics on PostgreSQL:** give the database name in the connection.
- **Missing permission:** some findings need a user that can read the statistics tables; the app says which.

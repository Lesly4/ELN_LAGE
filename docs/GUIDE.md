# How the ELN MVP was built, step by step

This guide explains what each part does and why. Points marked **[Guess]** are
design choices I made without your confirmation: review them and change them
if they do not fit how you or your lab work.

---

## Step 1. Virtual environment and Django

**Concept.** A virtual environment (`.venv/`) is a private folder of Python
packages for one project. It keeps this project's Django version separate from
other projects and from the system Python.

**Why.** Reproducibility: `requirements.txt` pins exact versions, so the same
code installs the same way on another machine.

**Commands.**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install django
pip freeze > requirements.txt
```

Django 6.1.4 was the latest release when this was built (Dec 2026).
**[Guess]** I chose the newest version over the 5.2 LTS (long-term support)
release. For a new learning project the newest is fine; if you later deploy for
a lab that wants fewer upgrades, LTS is worth considering.

**Common error.** `ModuleNotFoundError: No module named 'django'` usually means
you forgot `source .venv/bin/activate` in this terminal.

---

## Step 2. Project and apps

**Concept.** A Django *project* is the whole website (settings, URLs). An *app*
is one feature module with its own models, views and templates.

```bash
django-admin startproject config .   # the "." puts manage.py in this folder
python manage.py startapp experiments
python manage.py startapp accounts
```

Naming the project package `config` is a common convention: it makes clear
that the folder only holds configuration.

**Which apps for the MVP?** Your brief lists 8 candidate apps. I started with
only two:

| App | Why now |
|---|---|
| `accounts` | A custom User model must exist before the first migration (see Step 3). |
| `experiments` | The core: experiments, samples and the log of entries. |

Postponed: Projects, Protocols, Equipment, Files, Audit. Each is a natural next
step (see "Next steps"). Starting small means every part is understood and tested.

---

## Step 3. Settings (`config/settings.py`)

What changed from the generated file:

1. **Secrets from environment variables.** `SECRET_KEY`, `DEBUG` and
   `ALLOWED_HOSTS` are read with `os.environ.get(...)`. Code goes on GitHub;
   secrets must not.
2. **SQLite now, PostgreSQL later.** If `DB_ENGINE=postgresql` is set, Django
   connects to PostgreSQL; otherwise it uses the file `db.sqlite3`. Your models
   do not change. To switch: install PostgreSQL, create a database and user,
   `pip install "psycopg[binary]"`, set the `DB_*` variables, run `migrate`.
3. **`AUTH_USER_MODEL = "accounts.User"`.** Django's documentation strongly
   recommends a custom user model at project start, because changing it after
   the first migration is very hard. It only adds an optional ORCID iD for now.
4. **`TIME_ZONE = "Europe/Rome"`** **[Guess]**, for a lab in Italy. Change it to your lab's time zone.
   Times are still *stored* in UTC (`USE_TZ = True`) and only displayed in local time.
5. **Login settings.** Every page requires login (see Step 6).

---

## Step 4. The data model (`experiments/models.py`)

This is the most important design step. Each Python class becomes a database table.

```
Experiment 1 ──< Sample        an experiment studies several samples
Experiment 1 ──< Entry         and has a dated log of entries
Entry      >──< Sample         an entry can concern some samples only
Entry      0..1 ──< Entry      an entry can amend (correct) an earlier one
```

### Experiment
General information (section A of your brief): `title`, `summary`,
`objective`, `hypothesis`, `status`, `start_date`, `end_date`, `location`,
`responsible`. Plus provenance fields filled automatically: `created_by`,
`created_at`, `updated_at`.

- `identifier` is generated in `save()` as `EXP-<year>-<number>`, e.g.
  `EXP-2026-0001`. **[Guess]** on the format. The counter is simple and fine for
  one lab; with many simultaneous users two experiments could try to take the
  same number. The `unique=True` constraint then makes the second save fail
  instead of creating a duplicate. A database sequence would fix this later.
- `on_delete=PROTECT` on users: you cannot delete a user who owns experiments.
  Deleting people should never silently delete scientific records.

### Sample
`label`, `sample_type`, `condition`, `description`. A `UniqueConstraint`
makes labels unique *within* one experiment (two experiments can both have `S1`).
Example: the 4 conditions of a treatment study (control / treated, 1 h / 7 h).

### Entry: the heart of the notebook
- `entry_type` separates **raw observation**, **measured result** and
  **interpretation** (your brief asks for this distinction), plus protocol
  step, deviation and note. **[Guess]** on the list of types.
- Two timestamps: `occurred_at` (when it happened at the bench, editable) and
  `recorded_at` (when it was typed, automatic). In a paper notebook these are
  the same; in an ELN people often write things down later, and knowing the
  difference matters for traceability.
- **Corrections.** *(Updated in Step 10: entries can now be edited and
  deleted, with history.)* A correction can still be written as a new entry
  with `amends` pointing to the old one, so both stay visible side by side.
  Typical case: a later note discovering that a concentration was miscalculated.

**Limitation.** This is an *application rule*, not tamper-proof storage.
Someone with database access can still change rows. Real audit trails
(history tables, hashes, signatures) are a later phase.

**What is NOT modelled yet:** structured parameters with units (e.g.
`concentration = 800 µM`), protocols, equipment, files. For now these go in
entry text. That is a deliberate MVP trade-off.

### Migrations
```bash
python manage.py makemigrations   # Python models -> migration files (a recipe)
python manage.py migrate          # apply the recipe to the database
```
Migration files are code: commit them to Git. Never edit the database by hand.

---

## Step 5. Admin (`experiments/admin.py`)

The admin gives you a full data-management interface for free at `/admin/`.
I configured list columns, filters, search, samples shown inside the
experiment page (`SampleInline`), and `save_model()` to fill `created_by` /
`author` with the logged-in user. Use it to inspect data; researchers should
use the normal pages.

---

## Step 6. Forms, views, URLs, templates

The request cycle: **URL → view → (form, model) → template → HTML**.

- **`forms.py`.** `ModelForm` builds a form from a model. We list only the
  fields the user may type; `created_by`, `author` and `identifier` are set by
  the code, never by the user. `ExperimentForm.clean()` rejects an end date
  before the start date. `EntryForm` only offers samples and entries of the
  current experiment.
- **`views.py`.** Generic class-based views: `ListView` (list + search +
  status filter + pagination), `DetailView`, `CreateView`, `UpdateView`.
  `LoginRequiredMixin` sends anonymous visitors to the login page.
  `ExperimentChildCreateView` holds the shared logic for creating an entry or a
  sample inside an experiment.
- **`urls.py`.** `/` list, `/new/`, `/<id>/`, `/<id>/edit/`,
  `/<id>/entries/new/`, `/<id>/samples/new/`, plus Django's login/logout under
  `/accounts/`.
- **Templates.** `templates/base.html` is the shared layout (Bootstrap 5 from a
  CDN, so no build tools). Each page `{% extends %}` it. The detail page shows
  the experiment, its samples, its entries in time order, and quick forms to
  add a sample or an entry without leaving the page.

**Security points already handled by Django:** `{% csrf_token %}` in every
form, auto-escaping of user text in templates (protects against XSS), ORM
queries (protect against SQL injection), logout by POST only.

**Not handled yet:** project-level permissions. Any logged-in user can see and
edit every experiment. Fine for testing alone; must change before real lab use.

---

## Step 7. Tests (`experiments/tests.py`)

```bash
python manage.py test
```
12 tests check: identifier generation and yearly reset, unique sample labels,
amendments, sample filtering in the entry form, login required, creator
recorded, date validation, adding entries/samples through the pages, search.
Django creates a temporary empty database for tests, so your data is never touched.

Try it yourself: change `"EXP-"` to `"XP-"` in `models.py`, run the tests, and
read which ones fail and why. Then change it back.

---

## Next steps (suggested order)

1. Run it, re-enter a real paper lab-book experiment, and note what
   feels awkward. That feedback should drive the next features.
2. `projects` app: Project model, experiments belong to a project, membership
   decides who can see what (fixes the permission gap).
3. Files: upload with size, format and SHA-256 checksum.
4. Structured parameters (name, value, unit), protocols and equipment.
5. History of changes to experiments (e.g. `django-simple-history`), JSON export,
   then RO-Crate export.
6. Git + GitHub, then PostgreSQL.

---

## Step 8. Interface redesign (static files, template structure)

**Static files.** CSS, JavaScript and fonts are "static files". They live in
`static/` and are linked in templates with `{% load static %}` and
`{% static 'css/eln.css' %}`. `STATICFILES_DIRS` in settings tells Django
where to find them.

- `static/vendor/` holds Bootstrap 5.3.3 and Bootstrap Icons 1.11.3, copied
  locally (with their MIT licences) instead of loaded from a CDN, so the ELN
  also works on a lab network without internet access.
- `static/css/eln.css` holds our own styles: one colour per entry type, status
  pills, the timeline layout. Changing a colour there changes it everywhere.

**Template pieces.**
- `templates/field.html` renders one form field, so a template can arrange
  fields freely in sections and columns (see `experiment_form.html`).
- `experiments/templatetags/eln_extras.py` defines two small filters,
  `entry_icon` and `status_icon`, that map a type or status to an icon name.
  Custom filters keep presentation logic out of models and views.

**Experiment page.** Three tabs: *Notebook* (timeline of entries grouped by
day with `{% regroup %}`, filter chips by entry type, collapsible "New entry"
form), *Overview* (objective, hypothesis, record information), *Samples*
(table plus add form). The filter chips use a few lines of plain JavaScript
at the bottom of the template: no framework needed.

**Views changes.** The list annotates `entry_count` and `sample_count` with
`Count(...)`, so counts come from one SQL query instead of one per row.
After saving a sample you return to `#samples`; after an entry, to that entry.

---

## Step 9. Exporting an experiment (JSON and PDF)

On the experiment page, **Export** offers a PDF report and a JSON file.
URL: `/<id>/export/pdf/` or `/<id>/export/json/`.

**Two formats, two purposes.**
- **JSON** is for machines: other programs, scripts, archives, a future
  RO-Crate export. It contains every field, ISO 8601 dates with time-zone
  offset, and entry ids so that `"amends": 12` points to entry 12 in the same
  file. An `export` block records the format version, who exported it and when.
  If we change the structure later, we increase `format_version`.
- **PDF** is for humans: reading, printing, attaching to a report.

**Where the code is.** `experiments/export.py` holds two functions,
`experiment_to_dict()` and `experiment_to_pdf()`. They are separate from
the view so they can be reused later (command line, API, RO-Crate).
`ExperimentExportView` in `views.py` only chooses the format and adds the
header `Content-Disposition: attachment`, which tells the browser to download.

**Why ReportLab for PDF.** It is pure Python wheels: `pip install` works with no
system libraries. Alternatives like WeasyPrint render HTML/CSS more nicely but
need system packages (Pango). **[Guess]** ReportLab is the simpler start.

**Limitations.**
- The PDF uses the built-in Helvetica font: Latin characters and µ work, but
  rare symbols (≈, Greek letters other than µ, subscripts) may show as boxes.
  The fix is to register a TrueType font such as DejaVu Sans.
- The export is a snapshot. It is not signed, so it does not prove that
  the record was not changed. Signing / hashing is a later feature.
- JSON is not yet linked to a standard vocabulary (schema.org, RO-Crate).
  That is the next FAIR step.

New dependency, so after updating the code run:
```bash
pip install -r requirements.txt
```


---

## Step 10. Editing and deleting, with history

**Decision (2026-12-05):** experimentalists can edit or delete entries
and samples freely, but the ELN keeps a history. This replaces the earlier
"append-only" rule.

**Concept: revision history.** Before an entry is changed, its current values
are copied into a new table, `EntryRevision` (type, date, text, sample labels,
plus who replaced it, when, and an optional reason). The entry itself then
holds the new version. Reading all revisions of an entry gives its full story.

```python
old = Entry.objects.get(pk=self.object.pk)      # values still in the database
EntryRevision.snapshot(old, edited_by=request.user, reason=...)
```
Why read from the database again? Because after `form.is_valid()`, Django has
already copied the new values onto `form.instance`. The database row is the
only place the old version still exists.

`@transaction.atomic` makes the snapshot and the edit one unit: if saving the
edit fails, the revision is not saved either.

**Concept: soft delete.** Deleting an entry sets `is_deleted=True` (plus who,
when, why) instead of removing the row. A custom queryset method,
`Entry.objects.active()`, returns only non-deleted entries, and the notebook,
counts, "amends" choices and exports use it. Administrators still see deleted
entries in the admin (filter "is deleted"). **[Guess]** there is no "restore"
button yet.

**Samples** are edited and deleted for real, without history **[Guess]**: they
are short labels, and entries that mentioned a deleted sample are kept. If
sample changes need tracking too, the same revision pattern can be reused.

**URLs.** `/<id>/entries/<entry_id>/edit/`, `.../delete/`, and the same for
samples. The views only look for the child inside the experiment of the URL,
so a wrong combination gives "404 not found".

**Exports.** JSON `format_version` is now `1.1`: each entry has
`last_edited_at` and a `revisions` list. The PDF says "edited N times".

**Migration.** New fields and a new table, so on your computer run:
```bash
python manage.py migrate
```

**Limits.** Anyone logged in can edit anything (no permissions yet). The
history is kept by the application; someone with direct database access could
still change it. A real audit trail for regulated work needs more (see brief, section 8).

---

## Step 11. Uploading files and images

The experiment page has a **Files** tab. You can upload several files at once,
choose a category (raw data, processed data, image, protocol, analysis
script, other), add a description, and optionally link the files to a
notebook entry. Linked images appear as thumbnails inside that entry.

**Model: `Attachment`.** Besides the file itself it stores metadata computed
by the server at upload (in `fill_metadata()`):

| Field | Why |
|---|---|
| `original_name` | the name the researcher knows |
| `size` | storage planning, quick sanity check |
| `content_type` | guessed from the extension, not trusted from the browser |
| `sha256` | **checksum**: a fingerprint of the content. Any change to the file, even one byte, gives a different value. It lets you check later that a file is intact, which supports data integrity and FAIR reuse. |
| `uploaded_by`, `uploaded_at` | provenance |

The checksum is computed by reading the file in chunks, so a very large file
never has to fit in memory.

**Where files go.** On disk under `media/attachments/<experiment id>/`, with a
random prefix so two files called `image.png` never overwrite each other.
`media/` is in `.gitignore`: research data does not belong in Git. **Back up
`media/` together with `db.sqlite3`**; one without the other is incomplete.

**Security choices.**
- Files are *not* served as public URLs. `AttachmentDownloadView` checks the
  login, then streams the file with `FileResponse`.
- Only PNG, JPEG, GIF and WebP are displayed inside the page. Everything else,
  including SVG and HTML (which can contain JavaScript), is downloaded.
- Size limit per file: `ELN_MAX_UPLOAD_MB` (default 10 GB since Step 31,
  `0` = no limit, change with an environment variable).
- No restriction on file types **[Guess]**: labs use many formats (.nd2, .czi,
  .fcs...). An allow-list can be added if needed.

**Deleting** a file is a soft delete, like entries: it disappears from the
page and exports but stays in storage.

**Exports.** JSON `format_version` 1.2 adds a `files` list (name, category,
size, SHA-256, linked entry). The PDF lists files with their checksums. The
files themselves are not inside the export yet; a ZIP or RO-Crate package
containing them is a natural next step.

New migration, so run `python manage.py migrate`.

---

## Step 12. Editing file information

Each file in the Files tab has a pencil icon. You can change its **category**,
**description** and **linked entry**. The file itself, its name, size and
SHA-256 checksum cannot be changed: they describe the content, and the
checksum is only useful if it stays tied to the exact bytes uploaded. To
change the content, upload a new file and delete the old one.

Same pattern as entries (Step 10): before saving, the old information is
copied into `AttachmentRevision` (who, when). An "edited N×" badge opens
the history. JSON export `format_version` 1.3 adds these revisions.
Migration `0004_attachment_revisions`: run `python manage.py migrate`.

**Bug fixed on the way.** Entry names in drop-down lists (e.g. "Linked entry",
"Amends") showed the time in UTC, one hour off from Italian winter time.
`Entry.__str__` now uses `timezone.localtime()`. Lesson: Django stores
datetimes in UTC; convert with `localtime()` whenever you format one yourself
in Python. Templates (`|date`) do this automatically.

---

## Step 13. Formatting toolbar for entries (rich text)

Every entry, whatever its type, now has a toolbar: font, size, bold, italic,
underline, text colour, alignment, numbered and bullet lists, indentation,
quote, strikethrough, and "remove formatting".

**The editor: Quill 2.0.3** (BSD licence), stored locally in
`static/vendor/quill/` like Bootstrap. `static/js/richtext.js` finds every
`<textarea data-richtext>` and replaces it with the editor. The textarea stays
hidden in the form; on submit the script copies the editor's HTML into it. So
on the Django side, `content` is still a normal form field. To add the toolbar
to another field (e.g. the experiment objective), give its widget
`attrs={"data-richtext": "1"}` and display it with `|rich`.

**Storage.** `Entry.content` now holds HTML, e.g.
`<p><strong>800 µM</strong></p>`. No migration was needed: it is still a
`TextField`. Older plain-text entries keep working: they are converted to
paragraphs when displayed or edited.

**Security: cleaning HTML (very important).** Showing HTML written by users is
the classic way to attack a web app (XSS: a `<script>` in an entry would run
in every colleague's browser). `experiments/richtext.py` uses **nh3** to keep
only an allow-list: the tags, Quill CSS classes and the two styles (`color`,
`background-color`) the toolbar can produce. Everything else is removed.
Cleaning happens twice: when the form is saved (`EntryForm.clean_content`)
and when it is displayed (`|rich` filter). The tests feed it `<script>` and
`onerror=` and check they disappear.

**Plain text is still available.** `to_text()` turns the HTML back into
readable text with list numbers. It is used for the PDF (formatting such as
colours is not reproduced there **[Guess]**, only the text and list structure),
for delete previews, and for JSON. JSON `format_version` 1.4: `content` is
plain text, `content_html` keeps the formatting (also in revisions).

New dependency: `pip install -r requirements.txt`.

---

## Step 14. A professional page structure

**Application shell** (`templates/base.html`):
- a fixed **left sidebar** with "New experiment", navigation, the 5 most
  recently changed experiments (coloured dot = status), the admin link and the
  user at the bottom. On small screens it becomes a slide-in panel
  (Bootstrap `offcanvas-lg`), opened with the ☰ button;
- a slim **top bar** with breadcrumbs. Each page fills `{% block breadcrumbs %}`;
- the login page uses `{% block public_content %}` and has no sidebar.

**Context processor.** The sidebar appears on every page, so every view would
need to pass the recent experiments. Instead, `experiments/context_processors.py`
adds `sidebar_recent` to every template; it is registered in
`settings.TEMPLATES[...]["OPTIONS"]["context_processors"]`.

**Experiment page**: a header (ID, status, title, description, actions on the
right), then two columns: the tabs on the left (Notebook, Files, Samples,
Scientific context) and a sticky **summary panel** on the right (details and
counts). Forms for a new entry, an upload or a sample open in **modals**
(pop-up windows) instead of taking space on the page.

**Partial templates.** The page was split into smaller files in
`experiments/templates/experiments/partials/` (`_entry_card.html`,
`_files_table.html`, `_samples_table.html`, `_gallery.html`, `_modals.html`),
included with `{% include %}`. Shorter files are easier to read and change.

**Experiment list**: summary cards per status (click to filter) above the table.

Template tip learned on the way: `{# ... #}` comments must fit on **one line**;
for longer comments use `{% comment %} ... {% endcomment %}`.

## Step 15. A trash bin for experiments

**What it does.** "Move to trash" (red bin button on the experiment page) hides
an experiment. It appears on the **Trash** page (link at the bottom of the
sidebar, with a counter). From there you can **Restore** it, **Delete
permanently** one experiment, or **Empty trash**. Only those last two actions
really delete data, and both ask for confirmation.

**Two levels of deletion.**
1. *Move to trash* = soft delete: `is_deleted=True`, plus `deleted_at` and
   `deleted_by` (who and when). Nothing is lost. Migration `0005_experiment_trash`.
2. *Delete permanently* = hard delete: the experiment row is deleted, and the
   database **cascades** (`on_delete=CASCADE`) to its samples, entries,
   revisions and attachments. The files are removed from `media/` too.

**Two managers.** A manager is the `Experiment.objects` part of a query.
```python
objects = ActiveExperimentManager()        # hides trashed experiments
all_objects = ExperimentQuerySet.as_manager()  # everything
```
The first manager declared is the *default* one, so every existing view
(list, detail, export, sidebar, `get_object_or_404(Experiment, ...)`) ignores
trashed experiments without being changed. Only the trash views and the admin
use `all_objects`. Views reached through a child object (entry, sample, file)
add `experiment__is_deleted=False` to their query, so their URLs also give 404.

**Details worth knowing.**
- The ID counter uses `all_objects`, so a trashed experiment keeps its ID and
  no new experiment gets it. *Known limit:* after a **permanent** delete of the
  highest number of a year, that number can be given again. A counter table
  would fix this if it matters (guess: it will, for traceability).
- `Entry.amends` is `PROTECT`, which blocks the cascade. Before a permanent
  delete we set `amends=None` on the entries of these experiments only.
- Files are deleted with `transaction.on_commit`: if the database delete fails
  and is rolled back, the files are still there.
- Restore and delete change data, so they are **POST** forms, never links
  (a GET to restore returns 405).
- *Known gap:* any logged-in user can trash, restore or empty the trash.
  Project-level permissions are still to do.

## Step 16. Equipment and instrument settings

**Why.** To reproduce an experiment you need to know *which* instrument was
used and *how* it was set (objective, z-step, laser power, temperature...).

**A new app: `equipment`.** Equipment is not part of one experiment: the same
microscope is used by many experiments. So it gets its own Django app
(`python manage.py startapp equipment`, added to `INSTALLED_APPS`, URLs
included in `config/urls.py`). Migration `equipment/0001_initial`.

**Three models** (`equipment/models.py`):
- `Equipment`: the lab **catalogue**. Name, category, manufacturer, model,
  serial number, inventory ID, location, software and version, last calibration,
  `in_service`.
- `EquipmentUsage`: one instrument used in one experiment. Purpose, optional
  link to the notebook entry, software version actually used (if different),
  notes. This is a "link table with extra information".
- `EquipmentSetting`: one row per setting: `name`, `value`, `unit`.
  `value` is text on purpose: "60x oil" is a valid value. Turning values into
  numbers with checked units belongs to the future *parameters* feature.

**Why PROTECT on `EquipmentUsage.equipment`.** Deleting a catalogue item would
silently remove information from old experiments. So equipment that was ever
used cannot be deleted; you untick **In service** instead (it disappears from
the choices but stays in old records).

**Formsets.** The usage page edits one usage *and* several settings at once.
Django's `inlineformset_factory` creates a group of setting forms linked to
the usage. The view checks `form.is_valid() and formset.is_valid()` and saves
both inside `transaction.atomic()`. Empty rows are ignored. The "Add a
setting" button copies `formset.empty_form` and increases `TOTAL_FORMS`
(the hidden counter that tells Django how many rows were sent).

**Where to find it.**
- Sidebar → **Lab → Equipment**: catalogue with search, category filter and
  "show retired".
- Experiment page → **Equipment** tab: add, edit settings, remove.
- JSON export format **1.5** has an `equipment` list with settings; the PDF has
  an "Equipment and settings" section.

**Known gaps / next ideas (guesses):** no history when settings are edited
(like samples); units are free text; a "copy settings from the last use"
button would save typing for routine imaging.

## Step 17. Tables in entries

**Toolbar.** The table button opens a size picker (hover, then click). Click
inside a table to open its **menu**: insert/delete columns and rows, **Header
row**, **Merge cells** / **Split cell** (select several cells by dragging the
mouse first), table and cell properties (borders, background colour, size,
alignment), insert a paragraph before/after the table, delete the table.
Inside a cell, **Enter** starts a new line in the same cell.

**Why a plugin.** Quill 2's built-in table module cannot merge cells, has no
header row and allows only one line per cell. We tried it first, then switched
to **quill-table-better 1.2.3** (MIT licence, needs Quill >= 2.0), vendored in
`static/vendor/quill-table-better/` like Quill itself. It is registered in
`static/js/richtext.js` with `Quill.register({"modules/table-better": ...})`.
Its documentation asks to load saved content with `updateContents()` instead
of `setContents()`, which we do.

**Server side (`experiments/richtext.py`).** The allow-list now accepts
`thead`, `th`, `colgroup`, `col`, `colspan`, `rowspan`, `data-cell` and a few
CSS properties for table/cell properties (width, border, padding, alignment,
background-color). The `background` shorthand stays forbidden because it can
load an external image with `url()`. The plugin writes a non-standard
`<temporary>` element inside `<table>`; an HTML parser would move it out of the
table, so we remove it before cleaning (the same settings are on `<table>`).

**PDF (`experiments/export.py`).** Each table in an entry is parsed
(`_TableParser`) and drawn as a ReportLab `Table`: a grid that accounts for
`rowspan`/`colspan`, `SPAN` commands for merged cells, a grey bold header row.
The JSON keeps the HTML table in `content_html`; `content` (plain text) has one
line per row, cells separated by ` | ` and lines in a cell by ` / `.

**Good to know.** Merging keeps the text of all merged cells (delete the extra
copy by hand). Tables saved before this change keep working but have no header
row until you set one.

## Step 18. Copy, cut and paste tables

**In the notebook** (no need to open the editor): hover a table, click
**Copy table**. Open any entry of any experiment, put the cursor where the table
should go, press **Ctrl+V** (Cmd+V on Mac). Header row and merged cells are kept.

**In the editor** (new entry, entry edit, and the "New entry" pop-up): hover a
table, or put the cursor in it, and **Copy table** / **Cut table** buttons
appear above it, the same as in the notebook. These buttons are placed outside
the editable area, so they are never saved inside the entry.

The table's own menu (click inside a table) offers the same actions:
- **Copy table** (two-squares icon) copies the whole table;
- **Cut table** (scissors) copies it and removes it from this entry;
- to copy only some cells, select them by dragging and press Ctrl+C or Ctrl+X;
  pasting them into another table fills the cells from the cursor.

**How it works.** The clipboard holds two versions of the table:
`text/html` (pasting into the editor rebuilds the same table through the
plugin's clipboard *matchers*) and `text/plain` with tabs between cells
(pasting into Excel or LibreOffice Calc gives one value per cell).
`static/js/table-copy.js` adds the notebook buttons with
`navigator.clipboard.write()`; "Cut table" in `richtext.js` calls the plugin's
`copyTable()` then `deleteTable()`.

**Works on any server.** Browsers allow `navigator.clipboard.write()` only on
secure pages (https, or `localhost` / `127.0.0.1`). `static/js/clipboard.js`
(`ElnClipboard.copyRich`) uses it when it can, and otherwise a fallback: the
HTML is put in a hidden editable box, selected, and copied with
`document.execCommand("copy")`, while a `copy` event handler writes both the
HTML and the tab-separated text. The plugin's own `copyTable()` (modern API
only) is replaced by one that uses this helper. Tested on `localhost` and on
plain http with a non-local host name: copy, cut and paste work in both.
A cut table can be recovered with Ctrl+Z until the entry is saved; after
saving, the previous version is in the entry history.

## Step 19. Ready for HTTPS on a server

The ELN will be deployed, so production settings are now in `config/settings.py`,
all driven by environment variables (never by editing the code on the server):

| Variable | Example | Effect |
|---|---|---|
| `DJANGO_DEBUG` | `0` | production mode; switches on the HTTPS settings below |
| `DJANGO_SECRET_KEY` | long random string | required in production |
| `DJANGO_ALLOWED_HOSTS` | `eln.example.org` | host names the site answers to |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | `https://eln.example.org` | addresses allowed to send forms |
| `DJANGO_BEHIND_PROXY` | `1` | only if nginx/Apache handles HTTPS and sends `X-Forwarded-Proto` |
| `DJANGO_HSTS_SECONDS` | `3600`, later `31536000` | "always use https" memory in browsers |
| `DJANGO_SECURE_SSL_REDIRECT` / `DJANGO_SECURE_COOKIES` | `0` | escape hatch while testing without a certificate |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USER`, `EMAIL_PASSWORD` | your SMTP | real emails (password reset) |

With `DEBUG=0`: http is redirected to https, login and CSRF cookies are only
sent over https, HSTS is on, and pages cannot be framed by other sites.
Checked with `python manage.py check --deploy`: two warnings remain on purpose
(`SECURE_HSTS_INCLUDE_SUBDOMAINS`, `SECURE_HSTS_PRELOAD`). They would force
https on *every* subdomain of the institute's domain, which is not ours to decide.

**Why HTTPS matters here (facts):** without it, passwords and lab data cross the
network in clear text, and browsers disable some features (like the modern
clipboard API) on insecure pages. Free certificates exist (Let's Encrypt), and
institutes usually provide one.

## Step 20. Word-processor tools in the entry editor

Goal: give entries the everyday tools of a word processor such as LibreOffice
Writer, without leaving the browser.

**New toolbar** (defined in `static/js/editor-tools.js`, loaded before `richtext.js`):

| Group | Tools |
|---|---|
| Edit | undo, redo, cut, copy, paste, clone formatting (paintbrush) |
| Check | find and replace (Ctrl+F / Ctrl+H, match case, replace all), spell check on/off, formatting marks (¶) |
| Text | paragraph style (Normal, Heading 1-3), font (8 families), size in points (8-36 pt), bold, italic, underline, strikethrough, superscript, subscript, font colour, highlighting, clear formatting |
| Paragraph | align left/centre/right/justify, bulleted, numbered and checklist, indent, line spacing (1.0-3.0), right-to-left text |
| Insert | quotation, link, image, special characters (µ, °, ±, Greek letters, ², ₂, ⇌...), table |
| Keys | Ctrl+S saves the entry |

**How it works (the important ideas):**

1. *Quill formats.* Fonts and sizes are stored as CSS classes (`ql-font-arial`,
   `ql-size-14pt`); line spacing as `style="line-height: 1.5"`. The lists of
   allowed values exist twice: in `editor-tools.js` (what the editor offers) and in
   `experiments/richtext.py` (what the server accepts). **Keep them in sync.**
2. *The server still decides.* The sanitizer (nh3) keeps only known classes,
   styles and tags; links may only be http, https or mailto, and get
   `rel="noopener noreferrer"`.
3. *Images are files of the experiment.* The image button (or pasting / dropping a
   picture) sends it to `/<pk>/files/entry-image/`. The server checks size, type and
   that Pillow can read it, stores it as an `Attachment` (with SHA-256, visible in
   the Files tab) and returns its address. The sanitizer only accepts images from
   this address pattern, so an entry can never load pictures from another website
   (that would leak who reads the notebook) and never stores huge base64 pictures
   inside the text.
4. *Browser limits (facts):* a web page may *read* the clipboard only on https or
   localhost and only after the user allows it; elsewhere the Paste button says
   "press Ctrl+V", which always works. Spell check uses the browser's own
   dictionary, so the language depends on the browser settings.
5. *Export.* The PDF now shows headings, bold, italic, underline, strikethrough,
   sub- and superscript (H₂O, cm²) and the images; the plain text (JSON `content`)
   shows checklists as `[x]` / `[ ]` and images as `[image: name]`.

**Not included, on purpose:** comments and tracked changes (the entry history
already records every edit), page breaks, headers/footers, fields and print
layout (entries are not pages; the PDF export does that), charts and drawing
shapes (better as attached files from the analysis software). My suggestion, not
a rule: add them only if experimentalists ask for them.

**Tests:** `EditorToolsSanitizerTests` and `EntryImageUploadTests` in
`experiments/tests.py` (74 tests in total).

## Step 21. Experiment identifiers chosen by the experimentalist

Goal: the experimentalist can give an experiment any identifier (for example
`HuH7-H2O2-run3`, a lab-book number or a project code) instead of the
automatic `EXP-YYYY-NNNN`.

**Rules (decided in `ExperimentForm.clean_identifier`):**

| Case | Result |
|---|---|
| Field left empty when creating | automatic `EXP-YYYY-NNNN`, as before |
| Any text typed | kept as typed; only spaces at the ends and doubled inner spaces are removed |
| Same as an existing ID, even with other upper/lower case, even in the trash | refused, with the title of the experiment that uses it |
| Emptied while editing | the current ID is kept |
| Changed while editing | allowed, with a warning: PDFs and labels already printed still show the old ID |

**Details worth understanding:**

1. *Database:* `identifier` is still `unique=True`, now up to 50 characters and
   editable (migration `0006_flexible_identifier`).
2. *Why a custom uniqueness check?* Django's automatic check uses
   `Experiment.objects`, which hides trashed experiments. A trashed experiment can
   be restored, so its ID must stay reserved: the form checks `all_objects`.
3. *Counter:* only IDs of the exact form `EXP-YYYY-<digits>` count, so a custom ID
   like `EXP-2026-pilot` cannot break it, and an automatic ID that someone already
   typed by hand is skipped.
4. *Files and downloads:* an ID may contain spaces, `/` or quotes, which are not safe in
   folder or file names. `Experiment.safe_identifier` (`HuH7 H2O2 / run #3` becomes
   `HuH7_H2O2_run_3`) is used for the attachment folder and the export file name.
   Files uploaded earlier keep their old folder, because the stored path does not change.

**Point to discuss with your supervisor (my opinion):** free IDs are flexible but
can become inconsistent between people. A lab convention, such as
`<cell line>-<treatment>-<number>`, keeps them findable (the F in FAIR).

**Tests:** `CustomIdentifierTests` (80 tests in total).

## Step 22. Projects: experiments filed in folders

Goal: the experimentalist first creates a **project**, then creates as many
**experiments** as needed inside it. Decision (Lesly): every experiment must
belong to a project.

**Data model (one-to-many):**

```
Project 1 ──── N Experiment 1 ──── N Entry / Sample / File / Equipment used
```

`Experiment.project` is a `ForeignKey` to the new `projects.Project` model, with
`on_delete=PROTECT`: a project that still holds experiments cannot be deleted, so
deleting a project can never delete experiments as a side effect. An empty project
can be deleted. A finished one can be set to **Archived**, which hides it from the
list without losing anything.

**Project fields:** identifier (free, like experiments; left empty it becomes
`PRJ-YYYY-NNN`), title, description, aims, status (active, on hold, completed,
archived), responsible (PI), start/end dates, funding.

**Existing data:** migration `experiments/0007_experiment_project` works in three
steps:
1. add the column, allowing empty values;
2. file every existing experiment, trash included, in a project `PRJ-GENERAL`
   ("General");
3. make the column required.

Rename "General" or move its experiments to other projects. The migration also
runs backwards (`migrate experiments 0006`).

**Pages:**

| Page | Address |
|---|---|
| Projects (cards) | `/projects/` |
| One project and its experiments | `/projects/<pk>/` |
| New / edit / delete project | `/projects/new/`, `/projects/<pk>/edit/`, `/projects/<pk>/delete/` |
| New experiment in a project | `/new/?project=<pk>` (the project is pre-selected) |

The sidebar has **Project** and **Experiment** buttons, and a **Projects** link
above **All experiments**. Breadcrumbs now read Projects › project › experiment.
To move an experiment to another project, edit the experiment and change
**Project**. Experiment URLs (`/<pk>/`) did not change, so old links still work.

**Exports:** the JSON (format 1.6) has a `project` block, and the PDF shows the project.

**Pitfall found while testing (worth remembering):**
`project.experiments` uses the *default* manager of Experiment, which hides the
trash. To count trashed experiments of a project, use
`Experiment.all_objects.filter(project=project)`.

**Next step (not done):** permissions per project (members, read-only guests).
At the moment every logged-in user sees every project.

**Tests:** `projects/tests.py` (11 tests); `projects/testing.py` gives other test
suites a `default_project()` (92 tests in total).

## Step 23. A project tree in the sidebar

Goal: replace the flat "Recent" list (titles only, no context) with a tree like a
file explorer: **project folders that open to show their experiments**.

**What it shows:** every project that is not archived, ordered by identifier. Each
row shows the ID in small monospace above the title, plus the number of experiments.
Inside a folder, experiments are listed with a status dot, ID and title, most
recently changed first. A folder shows at most 8 experiments, then a link
"All N experiments". Trashed experiments are not listed.

**Behaviour:**
- The folder of the page you are on is open, and the current experiment is highlighted.
- Click the arrow to open or close a folder. Open folders are remembered in this
  browser (`localStorage`, key `eln.sidebar.openProjects`).
- The filter box searches project and experiment IDs and titles as you type.
  Esc clears it.
- `+` next to "Projects" creates a project. An empty project offers "Add an experiment".

**How it is built:**

| Piece | Role |
|---|---|
| `experiments/context_processors.py` | `sidebar_projects`: projects with their experiments loaded by `Prefetch(..., to_attr="sidebar_experiments")`, so the whole tree costs 2 SQL queries |
| `templates/partials/_sidebar_projects.html` | the tree markup, included by `base.html` |
| `static/js/sidebar-tree.js` | open/close, remember, filter |

**Django detail worth remembering:** `{# ... #}` comments are single-line only. A
multi-line comment needs `{% comment %} ... {% endcomment %}`, otherwise the text
shows on the page (this happened while building the tree).

**Limit (my estimate, not measured):** the tree loads every experiment of every
open project on each page. That is fine for a lab with a few hundred experiments.
With thousands, it should load folders on demand.

**Tests:** `SidebarTreeTests` in `projects/tests.py` (95 tests in total).

## Step 24. Project members and permissions

Goal: before deployment, people should only see the projects they work on, and
not everyone should be able to change everything.

**Roles** (model `projects.ProjectMembership`: project, user, role, added_by, added_at;
one membership per person and project):

| Role | Can do |
|---|---|
| Viewer | read the project and its experiments, download files, export PDF/JSON |
| Editor | everything a viewer can, plus create/change experiments, entries, samples, files and equipment used; move to trash and restore |
| Owner | everything an editor can, plus edit or delete the project, manage members, delete trashed experiments for good |

A Django **superuser** counts as owner of every project, so an administrator can
always repair access. Whoever creates a project becomes its owner, and so does
its responsible person. A project always keeps at least one owner: the last owner
cannot be removed or demoted.

**Existing data** (migration `projects/0003_initial_members`): the creator and the
responsible person of each project become owners. People who created or are
responsible for one of its experiments become editors. Everyone else must be added
on the project's **Members** page (people icon on the project page).

**How it is enforced (the important design idea): one place decides.**
`projects/permissions.py` holds the rules. Views only declare what they need:

```python
class EntryDeleteView(LoginRequiredMixin, ExperimentAccessMixin, View):
    required_role = Role.EDITOR
```

- `ExperimentAccessMixin` / `ProjectAccessMixin` read `<pk>` from the URL, find
  the project, and stop the request before the view runs.
- `visible(queryset, user, min_role)` filters lists: all experiments, projects,
  sidebar tree, trash, the equipment page's list of experiments.
- `projects_for(user, Role.EDITOR)` limits the Project choices in the experiment
  form, so nobody can create or move an experiment into a project they cannot write to.

**404 or 403?** A person who is not a member gets **404 Not found**, as if the
experiment did not exist: outsiders do not even learn that it exists. A member
whose role is too low gets **403 Forbidden**. The templates also hide the buttons
a viewer cannot use, and show a "Read only" badge. The server check is the real
protection; hiding buttons is only for comfort.

**Trash:** you see trashed experiments of projects where you are editor or owner.
"Empty trash" deletes only those of projects you own.

**Not covered yet:** the equipment catalogue is shared by the whole lab (by design).
User accounts are still created by an administrator; there is no sign-up page.

**Tests:** `PermissionTests` in `projects/tests.py` checks every page with four
people (owner, editor, viewer, outsider). 104 tests in total.

## Step 25. Adding people by email, and self sign-up

**Why:** at first, owners could only pick people who already had an account,
and on a fresh install nobody else has one. A first fix let administrators
create accounts for others, but that is not how modern tools work. Now:

1. **Owners add people by email + role** (Members page). If an account with
   that email exists, the person joins at once. If not, an *invitation* is
   stored (`ProjectInvitation`) and an email with the sign-up link is sent.
2. **Anyone can create their own account** from the login page
   ("Create an account", `/accounts/signup/`).
3. **The email address must be confirmed.** The account stays inactive
   (`is_active=False`) until the person opens the link we email them. Only
   then are their invitations turned into memberships (`accept_invitations`).

**Why confirm the email?** Invitations are matched on the address. Without
proof that you own it, anybody could sign up as `colleague@lab.org` and get
the colleague's projects. The link carries a token from Django's
`default_token_generator`: it works once and stops working when the account
changes (it is computed from the password hash, last login and email).

**Files:**
- `projects/models.py` – `ProjectInvitation` (email stored in lower case,
  one per project and email) and `accept_invitations(user)`. Migration 0004.
- `projects/forms.py` – `MemberAddForm` now has `email` and `role`.
- `projects/views.py` – `ProjectMembersView.add_by_email`, action
  `cancel_invitation`, `send_invitation_email` (a mail-server error does
  not break the page).
- `accounts/forms.py` (`SignUpForm`), `accounts/views.py` (`SignUpView`,
  `ActivateView`), `accounts/urls.py`, `accounts/context_processors.py`.
- Templates: `registration/signup.html`, `signup_done.html`,
  `activation_invalid.html`; link on `login.html`.
- `config/settings.py` – `ELN_ALLOW_SIGNUP` (env, default on). Set
  `ELN_ALLOW_SIGNUP=0` on a server where only administrators create accounts.

**In development** there is no mail server: Django prints emails in the
terminal running `runserver`. The "check your inbox" page also shows the
confirmation link, but only when `DEBUG` is on and the console backend is used.
On a real server set `EMAIL_HOST` etc. (see Step 19).

**Small details worth knowing:**
- Email comparison ignores case (`email__iexact`).
- An unconfirmed sign-up is replaced if someone signs up again with the same
  email, so nobody can "reserve" another person's address.
- People still log in with their **username** (Django's default). Logging in
  with the email is possible later with a custom authentication backend.
- Your own account needs an email address too, so others can add you:
  set it in Admin site > Users if it is empty.
- The key icon at the bottom of the sidebar opens "Change my password".

**Try it yourself:** as owner, add `someone@example.org` as Viewer. Log out,
click "Create an account", sign up with that address, open the confirmation
link (printed in the terminal), and check that the project appears.

**Tests:** `AddByEmailTests`, `SignUpTests`, `PasswordChangeTests` in
`projects/tests.py`. 115 tests in total.

## Step 26. Resizing images in entries

**Why:** a picture inserted in an entry was always shown as large as possible.
A small gel photo or a large confocal image could not be given a sensible size.

**How to use it:** in the entry editor, click an image. A frame appears with:
- buttons **25 %, 50 %, 75 %, 100 %** and **Original** (the picture's own size);
- a **handle** in the bottom-right corner: drag it to choose any size. The
  frame shows a preview and the percentage; the image takes the size when you
  release the mouse button.

Ctrl+Z undoes a resize like any other change. Click elsewhere or type to hide
the frame.

**How it works:**
- `static/js/image-resize.js` (`ElnImageResize.setUp(quill)`, called in
  `richtext.js`). The frame is added next to the editor text (`quill.container`),
  not inside it (`quill.root`), so it is never saved in the entry.
- The size is saved as a **percentage of the text width** in the image's
  `width` attribute, e.g. `<img src="..." width="50%">`. Why a percentage and
  not pixels? The notebook is read on laptops, large screens and in the PDF:
  "half the text width" means the same thing everywhere, 400 pixels does not.
- The change goes through `quill.formatText(index, 1, {width: "50%"})`.
  Quill's built-in Image format already knows the `width` attribute, so the
  size is part of the document, of undo/redo, and survives re-opening the entry.
- `experiments/richtext.py` (server cleaning) only keeps `width` values such as
  `50%` (1-100 %) or `320` (pixels); anything else is removed.
- `experiments/export.py` (`_pdf_image`): the PDF uses the same share of the
  page text width (a `width="50%"` image takes half the text width). Images
  without a chosen size keep the old rule (fit the width, at most 9 cm high).

**Follow-up (same day):**
- The edit-entry page now uses the full width (it used two thirds).
- With a picture taller than the screen, the size bar and the handle slide
  along the picture so they stay visible while you scroll.
- In the editor, images show a pointer and a dashed outline on hover: a hint
  that they can be clicked.
- *Browser cache.* After an update the browser may keep the old JavaScript,
  so a new feature seems missing until Ctrl+Shift+R. `base.html` now loads our
  own CSS/JS with `{% static_v 'js/...' %}` (in `eln_extras.py`), which adds
  `?v=<file modification time>`. When a file changes, its URL changes, and the
  browser downloads the new copy by itself.

**Try it yourself:** open an entry with the pencil icon, click an image in the
editor, choose 50 %, save. Open the
PDF export: the picture takes half of the text width there too.

**Tests:** `test_image_size_is_kept_and_checked` and
`test_pdf_uses_the_chosen_image_width` in `experiments/tests.py`.

## Step 27. Moving and positioning images

**Why:** an image stayed where it was inserted, always on the left. Researchers
want to place a picture next to the text that describes it.

**How to use it** (in the entry editor):
- **Move:** drag the image itself (or the four-arrow button in its tool bar)
  and drop it anywhere in the text. A blue vertical line shows where it will land.
- **Position:** click the image, then choose in the bar:
  left, centre, right, or one of the two **wrap** buttons
  (image on the left or right, text flowing beside it).
- Ctrl+Z undoes a move or a position change.

**How it works:**
- A rich-text entry is a flow of text, not a page with free coordinates
  (like Word's "in line with text" mode). So "moving" means choosing *where in
  the text* the image sits, and "position" means how it is aligned there.
  Free x/y placement would break on other screen widths and in the PDF.
- `static/js/image-resize.js`:
  - `ElnImage` extends Quill's Image format with a `position` format,
    stored as one CSS class on `<img>`: `img-align-center`, `img-align-right`,
    `img-wrap-left`, `img-wrap-right` (no class = left).
  - Drop position: `document.caretPositionFromPoint` (or
    `caretRangeFromPoint` in Chrome) gives the text position under the mouse;
    `Quill.find()` and `quill.getIndex()` turn it into a Quill index.
  - The move is ONE Delta (delete at the old index, insert at the new one),
    applied with `quill.updateContents`, so undo restores it in one step.
- `experiments/richtext.py`: only these four classes are allowed on `<img>`.
- `static/css/eln.css`: centre/right use `display:block` with auto margins;
  wrap uses `float`. Entries end with a "clearfix" so a floating image does
  not overflow into the next entry card.
- PDF (`_pdf_image`): centre and right are respected. ReportLab cannot flow
  text around a picture, so wrapped images are placed on their side between
  paragraphs (a known limitation).

**Tests:** `ImagePositionTests` in `experiments/tests.py`.

## Step 28. Figure boards: free placement like a slide

**Why:** Step 27 explained why images in the text cannot be placed at any
x/y point: the text reflows on every screen. Researchers still want
PowerPoint-style freedom, e.g. to build an annotated microscopy panel.
The solution is a box with a **fixed shape** inside the entry, where free
placement is safe.

**How to use it:**
1. In the entry editor, click the **easel** button ("Insert a figure board").
2. A window opens. Add **images** (pick one of the experiment's images or
   upload a new one), **text** labels and **arrows**.
3. Drag to move. Corner handle to resize (images keep their shape; hold
   Shift for a free shape). Drag an arrow's two dots to point it.
   Double-click a text to change it.
4. Selection tools: text size, colours, white background, arrow thickness,
   bring forward / send backward, duplicate, delete (or the Delete key).
5. Board shape: 16:9, 4:3, 1:1 or 3:4. Ctrl+Z undoes inside the window.
6. **Done** puts the board in the entry. Click it later to edit it again.

**How it works:**
- `experiments/figureboard.py`: a board is a JSON object, e.g.
  `{"ratio": "16:9", "items": [{"t": "img", "src": "...", "x": 0.1, "y": 0.2, "w": 0.4, "h": 0.5}, ...]}`.
  x, y, w, h are **fractions** of the board's width and height, so the
  layout is identical at any size. Item order = stacking order.
- In the entry HTML the board is `<div class="figure-board" data-board="{JSON}">`
  plus absolutely positioned children. Text size uses the CSS unit `cqw`
  (% of the board width, thanks to `container-type: inline-size`), so text
  scales with the board.
- **Security:** `sanitize()` ignores the board's HTML. It reads the JSON,
  `clean()` checks every value (numbers clamped, only this ELN's images,
  colours from a fixed palette, text escaped), and `render()` draws the
  board again. A tampered board cannot inject scripts or outside images.
- `static/js/figure-board.js`: a Quill **BlockEmbed** format named
  `figureboard` (value = the JSON) and the editor window. It draws the same
  HTML as `render()` (keep the two in sync).
- `/<pk>/files/images/` returns the experiment's images as JSON for the
  image picker (editors only).
- PDF: the board becomes a ReportLab **Drawing** (vector shapes): images,
  text and arrows at the same relative positions.
- Plain text / JSON export: `[figure: 2 images; labels: CTRL, H2O2 ...]`.

**Tests:** `FigureBoardTests` in `experiments/tests.py` (cleaning, attacks,
PDF, image list).

## Step 29. Moving and resizing a whole figure board

**Why:** after Step 28 a board always filled the full width of the entry
and stayed where it was inserted. Researchers want to place it like any
other picture: smaller, centred, or further down the text.

**How it works (in the editor):**
- One click on a board selects it with the same blue frame as images
  (Step 26). The bar under it has 25/50/75/100% buttons, left / centre /
  right alignment, an **Edit** button and a move grip.
- Drag the corner handle to resize, or drag the board (or the grip) to
  another place: a horizontal line shows the paragraph gap where it will
  land. Boards always land between paragraphs, never inside a sentence.
- Double-click (or **Edit**) opens the board editor from Step 28.
- Every change is a single Quill Delta, so Ctrl+Z undoes it.

**Data:** the board JSON gets two optional keys, `width` (0.1 to 1, share
of the text width) and `align` (`left`, `center`, `right`).
`experiments/figureboard.py` validates them and writes them as inline
`width` / `margin` styles; the PDF uses them for size and `hAlign`.
Items inside the board use percentages, so they scale with the board.

**Tests:** `test_board_size_and_alignment` in `FigureBoardTests`.

## Step 30. Analysis tab: converting .nd2 microscope files to TIFF

**Why:** after imaging, researchers converted every Nikon `.nd2` file to
TIFF by hand in NIS-Elements (File > Save/Export to TIFF, multipage, keep
bit depth, LUTs none, one mono image per channel), saved the result on a
shared drive, and wrote nothing down about it. That step is slow, easy to do
slightly differently each time, and leaves no trace of which TIFF came from
which raw file. The Analysis tab makes it one click and records it.

**What the researcher does:** Experiment > **Analysis** tab >
**Convert .nd2 to TIFF**. Tick .nd2 files already in the experiment (or
upload new ones), choose the outputs, describe steps done before (e.g.
Denoise.ai at the university), press **Convert**. In the Files tab, an .nd2
file also has a convert icon.

**What the ELN does:**
1. Reads the .nd2 with the `nd2` library (no NIS-Elements needed) and keeps
   its metadata: dimensions, channel names, pixel size, bit depth, objective.
2. Writes TIFFs with `tifffile` as ImageJ hyperstacks (axes TZCYX):
   one multipage file with all channels and/or one mono file per channel.
   Pixel values are copied unchanged (same bit depth, no LUT); the pixel size
   and z-step are written in µm, so Fiji shows real distances.
   A multi-point file (axis P) gives one set of files per position.
3. Saves each TIFF as a normal file of the experiment (category
   "Processed data", SHA-256 checksum).
4. Records an **AnalysisRun**: settings, input metadata, software versions
   (python, nd2, tifffile, numpy), who, when, how long, and a log.
   **AnalysisOutput** links each TIFF to the .nd2 it came from (provenance).
5. Optionally writes a "Protocol step" notebook entry with the files attached.

**All or nothing:** if any file fails, the run is marked *Failed* with the
reason in its log, and none of its TIFFs are kept (the uploaded .nd2 is kept).

**Code:** new app `analysis/`: `converters.py` (pure Python, no Django),
`services.py` (runs a workflow and records it), `models.py`, `views.py`,
templates. JSON export 1.7 adds `analysis_runs` with input and output
checksums, so the provenance can later go into an RO-Crate.

**Limits (honest):**
- The conversion runs inside the web request. Fine for files of a few
  hundred MB; multi-GB files will need a background worker (e.g. Celery or
  Django-Q). The upload limit itself was raised in Step 31.
- The whole image is loaded in memory (RAM about the file size).
- Denoise.ai is proprietary NIS-Elements software: it is recorded as a prior
  step, not run by the ELN.
- Tests use synthetic pixels instead of a real .nd2 file (none can be stored
  in the public repository); try it once with a real file from the confocal.

**Tests:** `analysis/tests.py` (converter: bit depth, axes order,
calibration, positions, errors; workflow: provenance, entry, all-or-nothing,
validation, permissions).

**Install:** `pip install -r requirements.txt` then `python manage.py migrate`.

**Checking a conversion (added later):** `python manage.py check_conversion <run>`
(or `--all`) reads the .nd2 inputs again and compares every TIFF of the run
pixel by pixel: pixel values, pixel type (bit depth), dimensions, pixel size
and the SHA-256 recorded at conversion. Use it with a REAL .nd2 from the
confocal; a self-made .nd2 would only test our code against itself, because
the format is Nikon's and there is no official writer. You can also check by
hand: open the .nd2 in Fiji (Bio-Formats) and the TIFF next to it, then
compare Image > Properties and Analyze > Measure (min, max, mean).

## Step 31. Large files (above 100 MB) and an upload progress bar

**Why:** confocal .nd2 files are often larger than the first 100 MB limit,
so they could not be uploaded or converted.

**What changed:**
- `ELN_MAX_UPLOAD_MB` now defaults to **10240 (10 GB)**; `0` means no limit.
  All checks use one helper, `experiments/uploads.py` (`limit_bytes`,
  `limit_label`, `too_big`), so the Files tab, images in entries and the
  .nd2 converter always agree.
- Large files never sit in RAM during upload: above 5 MB Django streams them
  to a temporary file (`FILE_UPLOAD_MAX_MEMORY_SIZE`), and the SHA-256 is
  computed chunk by chunk. Disk space needed: about twice the file size
  during the upload (temporary file + final file).
- **Progress bar** (`static/js/upload-progress.js`) on the Files upload and
  the .nd2 form: shows MB sent, percentage and speed. A normal form submit
  cannot report progress, so the script sends the form with XMLHttpRequest
  and the header `X-Upload-Progress: 1`. `UploadProgressMiddleware` turns
  the redirect into `{"redirect": url}`, so the success message is not lost.
  Without JavaScript the form still works normally.

**Tested:** a 1.2 GB file through the browser (both forms): progress shown,
checksum identical to `sha256sum`, conversion run finished.

**On a server (important):** every layer in front of Django has its own limit.
- Nginx: `client_max_body_size 10G;` (default is only 1 MB!) and
  `proxy_request_buffering off;` plus longer `proxy_read_timeout` / `client_body_timeout`.
- Gunicorn: `--timeout 600` (or more), because the .nd2 conversion runs inside
  the request; its default of 30 s would stop large conversions.
- RAM: the converter loads the whole image (about the file size). For files
  of several GB, plan a background worker (next step) and enough memory.

## Step 32. One-page Analysis tab and a TIFF viewer in the notebook

**Why:** the Analysis tab opened separate pages (form, run page), and to see
a TIFF the researcher had to download it and open Fiji on their computer.
Lesly asked for one single interface, with the images visible in the ELN.

**Layout (everything in `analysis/templates/analysis/_tab.html`):**
- **Convert .nd2 to TIFF** button: the form folds open in place (Bootstrap
  collapse). After the conversion the page comes back to the tab, opens the
  run and shows its first TIFF in the viewer (`?run=<id>&view=<file>#analysis`).
- **Image viewer** (left): choose any TIFF of the experiment.
- **Analysis history** (right): one card per run, with a button per output
  (eye icon: show it in the viewer) and **Details** (input metadata,
  settings, software, duration). A failed run shows why.
- Old addresses still work: the run page and the form page redirect to the tab.
  In the Files tab, TIFF files have an eye icon that opens them in the viewer.

**How the viewer works:** browsers cannot display 16-bit, multi-channel
z-stacks. `analysis/tiffview.py` reads only the pages needed (one plane, or
all z planes for a **max projection**), applies a contrast window (black and
white points as percentiles, "Auto" = 0.1-99.9 %), colours channels for the
**overlay** (green, magenta, blue...), and returns a PNG. Two URLs:
`/<pk>/files/<file>/tiff/` (JSON: dimensions, channels, pixel size) and
`.../tiff/plane/?z=&t=&c=all|n&mip=1&lo=&hi=&size=`. `static/js/tiff-viewer.js`
does zoom (mouse wheel, double-click), pan (drag), 1:1, fit, full screen and a
**scale bar** in µm from the calibration written by the converter. Images are
sent at most 1600 px wide until you zoom in, then at full resolution.

**Important:** the viewer is for looking, not measuring. The PNG is 8-bit and
contrast-stretched; measurements must use the TIFF itself (e.g. in Fiji or a
future analysis workflow).

**Tests:** `TiffViewerTests` (plane reading, projection, generic and RGB
TIFFs, URLs, only TIFFs) and updated workflow tests. 150 tests.

## Step 33. The Analysis tab as a toolbox (grid of tool cards)

**Why:** more steps of the image-analysis workflow will be added. Lesly asked
for the organisation of online tool sites: a grid of boxes, each with an
icon, a name and a one-line description, and clicking a box opens only that
tool.

**How it works:**
- Home of the tab = `.tool-grid` of `.tool-card`s: **Convert .nd2 to TIFF**
  (editors only), **View images**, **Analysis history**, and a dashed
  "Next analysis steps" box that reserves the place for the coming steps.
- Each tool is a `<section data-tool-panel="...">` in the same page, hidden
  until its card is clicked (`static/js/analysis-tools.js`). A link
  "All analysis tools" goes back to the grid. No page reload, no separate pages.
- The open tool is kept in the address: `?tool=convert|viewer|history#analysis`,
  so reloads, redirects after a conversion (to the viewer) and links from the
  Files tab (eye icon -> viewer, convert icon -> conversion) open the right tool.
- The viewer loads its image only when its tool is visible (it needs its size).

**Adding a new step later:** add a card in the grid (`data-open-tool="name"`),
a panel `<section data-tool-panel="name">`, and the name to `TOOLS` in
`analysis/views.py`.

## Step 34. A zoom slider next to the scale bar

**Why:** the mouse wheel was the only fine zoom control. Lesly asked for a
slider ("cursor") next to the scale bar, so the experimentalist can move back
and forth to the scale they want.

**What changed**

- `analysis/templates/analysis/_tab.html`: the bottom-right corner of the
  viewer is now a `.tv-zoombox`: minus button, range input, plus button, the
  zoom in %, and the scale bar under it.
- `static/js/tiff-viewer.js`:
  - The slider is **logarithmic** (`toSlider` / `fromSlider`): going from
    10% to 20% takes the same slider distance as 200% to 400%. A linear
    slider would make small zooms hard to set.
  - Zoom range 2% to 1600%. Slider, buttons (x1.25) and mouse wheel all call
    the same code, so they stay in sync, and the scale bar updates.
  - Slider and buttons zoom around the centre of the frame; the wheel zooms
    around the mouse pointer.
  - Fix: the image is fitted again when the frame changes size (a
    `ResizeObserver`), unless the user already zoomed or panned. Before, the
    image could stay tiny when the viewer opened in a hidden panel.
- `static/css/eln.css`: `.tv-zoombox`, `.tv-zoom`, `.tv-zoom-range`.

**Check it:** open View images, drag the slider: the % and the scale bar
change together. Press "Reset" to go back.

## Step 35. A Reset button for the image display

**Why:** a click, a double-click (zoom x2) or a drag on the image can change
the display by accident. Lesly asked for a clear way back to the automatic
display.

**What changed**

- The old icon-only "Fit" button in the viewer header is now a labelled
  **Reset** button (`.tv-fit`). It calls `fit()`: the whole image is shown,
  as large as the frame allows, and centred.
- `apply()` in `static/js/tiff-viewer.js` adds the class `tv-changed` to the
  button while the display differs from the automatic one (`userZoomed`), so
  the button turns yellow and tells the user they moved away from the normal
  view.
- Reset changes only the size and position. Channel, z-slice, max projection
  and contrast stay as they are (contrast has its own "Auto" link).

## Step 36. Go to a slice by number

**Why:** in a stack of 29 or more slices, dragging the Z slider to one exact
slice is slow. Lesly asked for a small box to type the slice number.

**What changed**

- `_tab.html`: a "Go to" number box (`.tv-z-go`) between the slice counter
  (`15/29`) and the Max projection switch.
- `tiff-viewer.js`, `goToSlice()`:
  - The user types a number from 1 to N (people count slices from 1; the
    code and the server count from 0, so it sets `z.value = n - 1`).
  - Enter, Tab or clicking elsewhere applies it. A number out of range is
    clamped (99 in a 29-slice stack gives 29; 0 gives 1). An empty box goes
    back to the current slice.
  - The box follows the slider when the slider moves, but not while the user
    is typing in it.
  - The box is disabled with Max projection, like the slider.

## Step 37. Upload images straight into the viewer

**Why:** an experimentalist may already have TIFF files (exported from Fiji,
NIS-Elements or another microscope) and only wants to look at them. Lesly
asked for an upload in the View images tool, with no conversion needed.

**What changed**

- `analysis/forms.py`: `ViewerUploadForm` (files, category, description).
  Only `.tif` / `.tiff` are accepted, with the same size limit as all uploads.
- `analysis/views.py`: `ViewerUploadView` (URL `/<pk>/analysis/view-upload/`,
  editors only).
  - Each file is saved as a normal `Attachment`, so it also appears in the
    Files tab, with its SHA-256 checksum.
  - Each file is then opened with the viewer's reader (`tiffview.describe`).
    If one cannot be read, NOTHING is kept: the database rows are rolled back
    (`transaction.atomic`) and the saved files are deleted from storage.
  - On success, the page opens the viewer on the first uploaded image.
- `_tab.html`: an "Add images to view" bar above the viewer. It uses
  `data-upload-progress`, so big files show the progress bar.
- Tests: `ViewerUploadTests` (upload opens the viewer, wrong extension
  refused, unreadable TIFF removed, viewers cannot upload). 154 tests.

**Limit:** the viewer shows TIFF only. PNG and JPEG already have a preview in
the Files tab; .nd2 still needs the conversion tool.

## Step 38. Analysis history moves into an (i) button

**Why:** Lesly found the "Analysis history" card not useful for the
experimentalist. The record of each run (provenance) stays important, but it
should appear where people look at the result, not as a separate tool.

**What changed**

- The history card and its panel are gone. `TOOLS` is now `("convert", "viewer")`.
- Nothing is deleted: `AnalysisRun` rows stay in the database, the admin and
  the JSON export (`analysis_runs`).
- **(i) button in the viewer** (`.tv-info-btn`): opens a panel over the image
  with the provenance of the file shown:
  - converted file: run number, date, user, duration; the source .nd2 with
    its metadata and checksum; settings; steps done before; software
    versions; the other files of the same conversion (click to view); link
    to the notebook entry;
  - uploaded file: who uploaded it and when, with a note that it was not
    produced in the ELN.
  The panel follows the file when you switch files.
- How it is built: `tab_context()` links each TIFF to the run that produced
  it (`f.made_by`). The page holds one hidden `<template data-provenance>`
  per TIFF (`analysis/_provenance.html`); the JS copies the right one into
  the panel. No extra request.
- **Files tab:** an (i) icon on each TIFF opens the viewer with the panel
  open (`?view=<id>&info=1#analysis`).
- **Failed conversions:** the error message now shows the reason directly,
  and the page stays on the conversion tool.
- Old run links (`/<pk>/analysis/<run>/`, `AnalysisRun.get_absolute_url`)
  now open the viewer on the run's first TIFF with the panel open.
- The Analysis tab counter now shows the number of TIFF images.

## Step 39. PNG/JPEG in the viewer, and images from other experiments

**Why:** Lesly wanted fewer constraints. The viewer should show ordinary
pictures too, and images stored in the user's other experiments.

**What changed**

- `experiments/models.py`: `VIEWABLE_IMAGE_SUFFIXES` (.tif, .tiff, .png,
  .jpg, .jpeg, .bmp, .webp) and `Attachment.is_viewable_image`. The eye and
  (i) icons of the Files tab now appear on all these files.
- `analysis/tiffview.py`: non-TIFF files are read with **Pillow** as one
  plane, grey or RGB colour. They have no z, no channels and no pixel size,
  so no scale bar. `describe()` returns `default_contrast`: `[0, 100]` for
  pictures (shown as they are) and `[0.1, 99.9]` for TIFF (auto contrast).
  The "Auto" link goes back to that default.
- Colour images now use ONE contrast window for red, green and blue together.
  Before, each colour was stretched on its own, which shifts the colours.
- Upload bar: also accepts PNG, JPEG, BMP and WebP.
- **Other experiments:** `other_images(user, experiment)` lists the images
  of every experiment the user may see (`projects.permissions.visible`),
  newest first, at most 500 (`OTHER_IMAGES_MAX`). In the file list they are
  grouped by experiment (`<optgroup>`).
  - Nothing is copied: the image is read through its OWN experiment's URL,
    so the access check of that experiment applies. A guessed URL to an
    experiment you are not a member of gives 404.
  - Its (i) panel says which experiment it comes from, with a link to the
    full record there.
- Tests: `PictureAndOtherExperimentTests` (colours kept for PNG and JPEG,
  grey PNG, other experiments listed, hidden ones not). 156 tests.

**Limits:** pictures are shown at 8 bits; a 16-bit grey PNG is shown with
auto contrast mapping like a TIFF. Pillow refuses extremely large pictures
(about 180 million pixels) as a safety measure ("decompression bomb").

## Step 40. "Choose from Files" picker in the viewer

**Why:** in Step 39 the images of the Files tabs were only added to the
viewer's drop-down list, which Lesly could not find. A visible button is
clearer.

**What changed**

- A **Choose from Files** button in the viewer bar opens a window with a
  thumbnail of every image of this experiment's Files tab, then of each of
  your other experiments, with a search box (file name or experiment).
  Clicking a thumbnail closes the window and shows the image.
- `analysis/_pick_tile.html`: one thumbnail. The picture is the normal plane
  URL with `?mip=1&size=160` (small max projection) and `loading="lazy"`, so
  only the thumbnails you scroll to are produced.
- Fix: a plane asked WITHOUT contrast parameters now uses the file's own
  default (`default_contrast`), so thumbnails of photos keep their colours.
- 8-bit pictures (PNG, JPEG ...): the black and white points are a share of
  0-255, so 0-100 % shows the picture exactly as it is.

## Step 41. "Add to notebook" from the image viewer

**Why:** joining analysis and notebook in one click. What the experimentalist
sees in the viewer becomes a figure in a new notebook entry, with everything
needed to understand and reproduce it.

**How to use it:** in View images, set the view (file, slice or max
projection, channel, contrast), click the green **Add to notebook** button,
type a caption, choose the entry type (default "Observation (raw)"), confirm.
The page opens the new entry in the Notebook.

**What changed**

- `analysis/tiffview.py`:
  - `render_image()` returns a PIL image (`render_png()` now wraps it).
  - `snapshot()` renders the view again **from the original file** (not a
    screenshot of the browser), up to 2048 px, and `burn_scale_bar()` draws
    the scale bar into the picture (`nice_length()` picks 1, 2 or 5 x 10^n µm,
    about one fifth of the width). The bar stays when the figure is copied,
    exported to PDF or printed.
  - `_label_font()`: Pillow's built-in font has no µ sign, so a system font
    (DejaVu Sans, Liberation Sans or Arial) is used; if none exists the label
    says "um".
- `analysis/views.py`, `SnapshotView` (URL `/<pk>/analysis/snapshot/`, editors):
  - The source may be in another experiment the user can see (checked with
    `has_role`); otherwise 404.
  - The figure is saved as a normal file (category Image, checksum, Files
    tab), named e.g. `stack_MIP_overlay_figure.png`, linked to the entry.
  - The entry holds: caption, the figure, a link back to the source file
    (opens the viewer with its (i) panel), the source checksum, slice or
    projection, channels with their colours, contrast (percent and values),
    scale bar length, and a warning that the figure is 8-bit for display:
    measure on the original file.
  - The HTML goes through the same sanitizer as typed entries.
- `_tab.html`: the button and its modal (preview, caption, entry type);
  `tiff-viewer.js` fills the hidden fields from `viewer.state()`.
- Tests: `SnapshotTests` (entry + figure + burned-in bar, projection and one
  channel, hidden source refused, viewers cannot add). 160 tests.

## Step 42. "Mark substrate": step 2 of the TNT workflow

**Why (from the lab protocol, "Selezione substrato"):** tunnelling nanotubes
float above the glass. Before counting them, the slices of the substrate
are removed. In NIS-Elements the experimentalist opened "Show slices view"
and the LUTs window, looked at the side views of the WGA channel, found the
first slice where the substrate becomes evident and wrote start/total in the
lab book, e.g. **26/29**: slices 26-29 removed, 1-25 kept. (Lesly confirmed:
the glass is at the END of the stack, around slice 29.)

**How to use it:** Analysis tab → **Mark substrate**. Pick a z-stack on the
left. The view opens near the end of the stack, on the WGA/TRITC channel.
- Top view (XY) with a yellow cross: click to choose where the side views cut.
- YZ on the right, XZ below, like NIS-Elements. Click a side view (or use the
  slider, ▲ ▼) to go to a slice; the yellow line shows the current slice.
- Adjust the contrast, then **Substrate starts at slice N**. The removed
  slices are shaded orange. **Next stack** jumps to the next one not marked.
- The table below lists every image: substrate/total, removed, kept,
  channel, notes, who and when. **Add table to notebook** writes it as a
  Protocol step entry.

**What changed**

- Model `SubstrateMark` (one per TIFF; migration `analysis/0002`):
  `substrate_start`, `total_slices`, channel, display settings, notes, who,
  when; properties `ratio` ("26/29"), `removed`, `kept`.
- `tiffview._z_profile()` cuts the stack along one line (fast path with
  `tifffile.memmap` for uncompressed TIFF, page by page otherwise);
  `side_view_png()` stretches z to its real proportion (z-step / pixel
  size). The page shows at least 10 px per slice so thin stacks stay
  clickable.
- Views: `TiffSideView` (`/<pk>/files/<id>/tiff/side/?axis=xz|yz&pos=`),
  `SubstrateSaveView` / `SubstrateDeleteView` (JSON, editors),
  `SubstrateNotebookView`.
- `static/js/substrate.js`, CSS `.sub-*`.
- JSON export 1.8: `substrate_marks`.
- Tests: `SubstrateTests`. 163 tests.

**Next step (not done yet):** use the kept slices (1 to start-1) for the
max projection on which TNTs are counted.

## Step 43. The substrate tool as four separate panes

**Why:** Lesly found the first layout "packed together" and showed a
treatment-planning screen as the model: separate framed views, each with its
own title bar.

**What changed**

- `_tab.html`: a 2 x 2 grid (`.sub-quad`) of panes (`.sub-pane`), each with
  a header (name, colour dot, what it shows: slice, cut position, channel)
  and a footer hint:
  1. Top view · XY (with the yellow cross);
  2. Side view · YZ (slice 1 on the left, glass on the right);
  3. Side view · XZ (slice 1 at the top, glass at the bottom);
  4. **Mean intensity per slice** (new): a small chart of the average
     signal of each slice for the chosen channel. The glass often shows as
     a change near the end of the stack; click the curve to go to a slice.
     The yellow line is the current slice, the orange zone the removed slices.
- The pane clicked last gets a green frame, as in imaging software.
- `substrate.js` `layout()`: the top view fills its pane; the side views use
  the same scale along X (XZ) or Y (YZ), with at least 10 px per slice.
- New URL `/<pk>/files/<id>/tiff/zprofile/?c=` → `tiffview.z_intensity()`
  (JSON list of means; memmap fast path).
- Below 1200 px wide, the panes stack in one column.

**Caution:** the mean over the whole plane is only a hint. Mark the slice
from what you see in the side views, as in NIS-Elements.

## Step 44. Axis annotations in the substrate panes

**Goal.** Make it obvious which direction is X, Y and Z in each pane, without taking extra space.

**What was added** (only `static/js/substrate.js`, `static/css/eln.css` and the pane footer in `analysis/templates/analysis/_tab.html`):

- An SVG overlay (`svg.sub-ov`) is placed on top of each image. It uses the image's own size as its `viewBox`, so 1 SVG unit = 1 screen pixel and text keeps the same size whatever the zoom of the pane.
- **Corner arrows**: a small arrow pair in a free corner (top-right, or bottom-right in XZ). The first arrow points right, the second points down, because an image's origin is its top-left corner.
- **Rulers**: a few tick marks on the inner edges. X and Y are labelled in µm (pixels if the file has no pixel size), with a "nice" step of 1, 2 or 5 × 10ⁿ. Z is labelled with slice numbers: 1, the middle slice and the last one ("N (glass)").
- **Fixed colours**: X red, Y green, Z blue. The cut lines in the top view take the colour of the pane they produce (vertical line → YZ, amber; horizontal line → XZ, orange-red). The current-slice line in the side views and in the chart is cyan, like the XY pane dot. A small key in the XY pane footer repeats this.
- `annotate()` runs after every redraw (`lines()`) and when a pane changes size (`ResizeObserver`), so the labels follow the image.

**Try it yourself.** Open Analysis → Mark substrate, choose a stack, and resize the browser window. The rulers and arrows should stay on the image edges.

**Limits.** The overlay is display only: it is not burned into any saved figure. Labels can crowd on very small panes (for example on a phone).

## Step 45. Orthogonal views and the "Image details" panel in the viewer

**Goal.** See a z-stack from three sides at once (top view XY, side views YZ and XZ), enlarge any view with a double-click, and read the image metadata in a clear, grouped panel instead of one grey line.

**What changed**

- `analysis/templates/analysis/_tab.html`: a **Single view / Orthogonal views** switch in the viewer header. The view area (`.tv-views`) holds four frames of the same size (`.tv-pane`, aspect ratio 1:1): XY (it contains the usual zoomable stage), YZ, XZ and a legend. A right column (`.tv-details`) shows the image details.
- `static/js/tiff-viewer.js`:
  - `setMode()` switches the layout (remembered in `localStorage`). Images without a z-stack (or RGB pictures) stay in single view.
  - `cut = {x, y}`: where the side views cut the stack. A click in XY (without dragging) moves both cuts. A click in XZ moves x and the slice, and a click in YZ moves y and the slice. `updateLines()` draws the coloured lines: amber = the cut that makes YZ, orange-red = the cut that makes XZ, cyan = current slice.
  - `zScaleLabels()`: the side views are stretched to fill their frame. The title bar shows how much ("Z ×21" means the slices are drawn 21 times taller than their real thickness).
  - `toggleMax(name)`: a double-click on a view (or the ⤢ button in its title bar) enlarges it to the whole area. "Back to 4 views", a second double-click or Esc returns to the grid. Zoom, cuts, slice and contrast are kept.
  - `renderDetails()`: groups Image (size, pixel size, field of view = size × pixel size, bit depth with its value range), Z-stack (slices, z-step, stack depth = (slices − 1) × z-step, voxel), Channels, File and Origin. `showCursor()` fills "Under the cursor": position in pixels and µm, then the **raw** value of each channel, asked from the server after a 150 ms pause.
- `analysis/tiffview.py`: `side_view_png(..., c="all")` gives the colour overlay of all channels. `pixel_values()` reads one pixel (memory-mapped when the TIFF is uncompressed).
- `analysis/views.py` + `urls.py`: `TiffValueView` (`/<pk>/files/<id>/tiff/value/?x=&y=&z=&t=&mip=`). `TiffInfoView` now also returns `side`, `value` and `origin`.
- 4 new tests (`OrthogonalViewerTests`), 167 in total.

**Why stacks look "stretched".** A confocal stack is usually much thinner than it is wide (for example 29 slices × 0.5 µm = 14 µm deep, against 212 µm wide). Drawn to scale, a side view would be a thin strip. Stretching Z is the usual choice in viewers such as Fiji's *Orthogonal Views*. The factor is always shown, so nobody measures on the stretched picture.

**Try it yourself.** Open a converted multipage TIFF, choose *Orthogonal views*, click a nucleus in XY, then double-click the XZ frame. Press Esc to come back.

**Limits.** "Under the cursor" works on the top view only. The values are raw file values, while the picture is an 8-bit rendering. Side views are rebuilt by the server each time a cut moves (fast for uncompressed TIFFs, slower for compressed ones).

## Step 46. Axis labels on every view of the image viewer

**Goal.** Say directly on each image which direction is X, Y or Z, as in the Mark substrate tool (Step 44).

**What changed** (only `static/js/tiff-viewer.js` and `static/css/eln.css`):

- `drawAxes()` runs at the end of `updateLines()`, so the labels follow every redraw, resize, pan or zoom.
- **Top view (XY):** a small arrow pair in the top-left corner (X → red, Y ↓ green). There are no rulers here because the image zooms and pans, so the scale bar gives the distances.
- **Side view YZ:** Z → (blue) and Y ↓ arrows, Y in µm on the left edge, slice numbers (slice 1, middle, last) on the bottom edge.
- **Side view XZ:** X → and Z ↓ arrows, X in µm on the top edge, slice numbers on the left edge.
- The overlay is an SVG (`svg.tv-ov`) laid on top of the image with `pointer-events: none`, so clicks still reach the image. It is display only: nothing is burned into figures.

## Step 47. Exact pixel size and z-step from the original .nd2

**Goal.** Lesly's rule: the Image details show the calibration values exactly as they are in the original .nd2, with no rounding, also after conversion to TIFF.

**The problem.** A TIFF stores the pixel size as a *fraction* in its resolution tag (pixels per µm, e.g. 2097152/217263). Reading it back can differ from the original float in the last digits, and the panel also rounded the value for display.

**What changed**

- `analysis/converters.py`: the converter writes the exact `[x, y, z]` voxel size of the .nd2 (full float precision) into the ImageJ "Info" text of every TIFF it makes.
- `analysis/tiffview.py`: `describe()` uses those values when they exist (`pixel_size_source = "nd2"`), otherwise the resolution tag and `spacing` (`"tiff"`).
- `analysis/views.py` (`_use_nd2_pixel_size`): files converted **before** this change get the exact values from the conversion run's record of the .nd2 (`AnalysisRun.input_info`).
- `static/js/tiff-viewer.js`: stored values (pixel size, z-step, voxel) are shown as stored, with every digit. Computed values (field of view, stack depth, positions in µm) keep 15 significant digits, which removes only floating-point noise such as 0.30000000000000004. A "Values from" row says whether they come from the original .nd2 or from the TIFF tag.
- The provenance panel (i) also shows the full values. 3 new tests, 170 in total.

## Step 48. Cut position in pixels and micrometres

In the side views of the image viewer and of Mark substrate, the title bar now says, for example, "x = 1024 px (106.09 µm)". The pixel number counts from the left edge (x) or the top edge (y), starting at 0. The µm value is the same distance: pixel number × pixel size from the original .nd2, with 15 significant digits (no rounding, see Step 47). Hover over the text for a short explanation. Changed: `static/js/tiff-viewer.js` (`updateLines`), `static/js/substrate.js` (`draw`), the two title bars in `_tab.html`, and CSS so that long values wrap instead of overflowing.

**Update (Lesly, 2026-12-21).** The long µm values took too much space in the title bars, so positions (cut position in the title bars, "In µm" under the cursor) are now rounded to 0.01 µm, about a tenth of a pixel. The calibration values in Image details (pixel size, z-step, voxel) stay exact, as in Step 47.

## Step 49. "True Z scale" switch for the side views

Lesly wanted to test whether stretching Z (Step 45) is needed. Below the Z slider there is now a **True Z scale** switch (only in Orthogonal views). It is remembered in the browser (`localStorage` key `eln.viewer.ztrue`) and is on by default.

- **On:** `layoutSides()` sizes each side view with one scale for both directions: the stack depth in pixels is slices × z-step ÷ pixel size. The view is centred in its frame, and the title shows "Z ×1 (true scale)". For a typical confocal stack the side views become a thin strip, a few pixels high.
- **Off:** the side views fill the frame as before, and the title shows the stretch factor (Z ×n).
- The slice-number rulers are hidden when the strip is thinner than 60 px, because the labels would overlap.
- "True" refers to the voxel size stored in the file. Refraction in the sample can still make the real depth differ from slices × z-step.

## Step 50. One Z exaggeration for the whole Analysis tab

After trying the true scale (Step 49), Lesly found the side views unreadable and asked to go back to stretched views, but with **one** factor for every tool. Before, the factor depended on the frame size (×15 in one place, ×21 in another), which is inconsistent.

- `static/js/analysis-tools.js` defines `window.ElnSideView`: `Z_STRETCH = 10`, `depthPx(info)` (stack depth in image pixels × 10) and `label(info)` ("Z ×10"). Change the factor there only.
- Image viewer (`layoutSides()` in `tiff-viewer.js`) and Mark substrate (`layout()` in `substrate.js`) both draw side views with this factor, using one scale for both directions. When a view does not fit its frame, it gets smaller as a whole: the Z factor never changes.
- Files without pixel size or z-step cannot be scaled. Their side views fill the frame and say "Z stretched (no z calibration)".
- The "True Z scale" switch of Step 49 was removed.

## Step 51. Step 3 of the TNT workflow: remove the substrate slices

The lab protocol (step 3, "new images from the substrate on") does this in Fiji: open the WGA and DAPI images, delete the slices from the first substrate slice to the end with *Image › Stacks › Delete Slice*, then *File › Save As › Tiff* in another folder. In the ELN this is the new tool card **Remove substrate slices**.

**What it does.** For each image marked in step 2 (for example 26/29), it keeps slices 1 to 25 and writes them to a **new** TIFF named `<name>_z1-25.tif`. The original file is never changed. By default the other files of the same image are trimmed too: the other channel files (e.g. DAPI) and the multipage file made by the same conversion. They have the same z-stack, so the one mark made on WGA applies to them, as in the protocol.

**How it works.**
- `analysis/substack.py`, `keep_first_slices()`: reads the stack (memory-mapped when possible), takes slices `0 .. keep-1` along the Z axis with NumPy, and writes an ImageJ TIFF. Pixel values and dtype are copied (no rescaling). Unit, z-step and pixel size come from the original. The ImageJ "Info" text keeps the exact .nd2 calibration (Step 47) plus a `substrate_removed` record (source file and checksum, mark, kept and removed slices, run number).
- `analysis/services.py`, `run_remove_substrate()`: one `AnalysisRun` with workflow `remove_substrate`. It is all or nothing, like the conversion: if one file fails (for example a file with a different number of slices than the mark), no new file is kept and the reason is shown. Each new file is an `AnalysisOutput` of kind `substack`, with `source` = the original TIFF. Optionally a "Protocol step" notebook entry with a table and the new files attached.
- `substrate_siblings(mark)` finds the other files of the same image (same conversion run, same source, same position).
- `exact_calibration()` moved from views.py to services.py. For a trimmed file it looks back at the file it was cut from.
- Viewer: the Image details "Origin" says "Remove substrate slices", and the (i) provenance shows the mark, the kept and removed slices and the source checksum. Trimmed files are not offered again in **Mark substrate**.
- Migration `analysis/0003` only adds the new choices (run `python manage.py migrate`).

**Guess to check with a real stack:** I assumed every channel file of an image has the same number of slices as the marked file (true for files made by one conversion). If not, the run stops and saves nothing.

## Step 52. One substrate tool: ① mark, ② remove

Lesly asked to join the "Mark substrate" and "Remove substrate slices" cards. In the protocol they are one job: a mark is only useful once the slices are removed. Now there is one card, **Substrate: mark and remove**, and the tool has two parts:

1. **Mark the substrate.** The four panes, the same as before (Steps 42–44).
2. **Remove the substrate slices.** This table replaces the old "Substrate per image" table. One row per marked image: mark, removed and kept slices, files that will be trimmed (the marked file, plus the other channels and the multipage file of the same image), and the new files already made. A row is "done" (green) when the new files match the current mark, and "to do again" when the mark changed after trimming. Stacks that are not marked and not covered by a mark are listed in grey. Tick the rows, then click **Remove substrate slices of the ticked images (n)**.

**How it works.**
- `_trim_row.html` draws one row. `trim_row(mark)` and `trim_rows()` in `analysis/views.py` prepare the data.
- Saving a mark answers with `row_html` (the new row) and `covered` (the ids of the files of the same image). Removing a mark answers with grey rows for the files that are free again. `substrate.js` (`replaceRow`) puts these rows in the table, so it follows your marks without a page reload. Removing a mark keeps the trimmed files.
- Marking and trimming stay two separate clicks on purpose: making new files is a deliberate step, and you can correct a mark first.
- After a run the page opens on part ② (`?tool=substrate&part=remove`). Old links with `?tool=trim` open this tool.
- "Add table to notebook" now also lists the new files of each image.

## Step 53. A simpler substrate tool: one image, one panel

Lesly found the tool still too busy: the list of z-stacks on the left and the table at the bottom repeated file names without helping. Now the tool works on **one image at a time**. On the left there are only the four views. On the right there is one panel, read from top to bottom in the order of the work (the same idea as the "Image details" panel of the viewer):

1. **Image**: name and key facts (size, slices, channels, bit depth). **Choose** opens a picker with thumbnails; a badge on each one says "marked 13/15", "done 13/15" or "(other channel)". **Upload** sends a TIFF stack and opens it here (`next=substrate` in `ViewerUploadView`). Under the buttons: which other files the mark also applies to.
2. **Display**: slice (slider and arrows), channel, black and white contrast.
3. **① Mark the substrate**: the slice shown, in big type, and **Save mark**. Below: the saved mark, who and when, and "remove mark".
4. **② Remove substrate slices**: keep / remove, two options, and **Create new TIFFs**. The button stays off until a mark is saved.
5. **Result**: the new files with links to the viewer, "to do again" when the mark changed after the last run, or "not done yet".

**How it works.**
- `substrate_state(experiment, file)` in `analysis/views.py` builds what the panel shows for one image. If the file has no mark of its own but another channel of the same image does (e.g. DAPI, marked on WGA), that mark is used. `GET /<pk>/analysis/substrate/file/<id>/` returns it. Saving a mark, removing it, and removing the slices all answer with the new state, so the panel changes at once.
- `SubstrateRemoveView` answers JSON when asked (`Accept: application/json`); without JavaScript it still redirects to the tool.
- The tool opens on `?file=<id>` if given, otherwise on the image that most needs work (marked but not done, then not marked).
- Removed: the list of z-stacks, the bottom table and its "Add table to notebook" button (`SubstrateNotebookView`). The record stays: each run writes a notebook entry with the table of new files (if "Record in the notebook" is ticked), and the (i) button of the viewer shows the full provenance.

## Step 54. The experiment page uses the whole screen width

Lesly noticed an empty white strip on the right of the experiment page, and found the tools cramped. The page content stopped at 1500 px (`.app-content { max-width: 1500px }`), and the tabs and Details panel shared it 9/12 and 3/12.

- `experiment_detail.html` now uses `.exp-layout` (a CSS grid) instead of a Bootstrap row: `.exp-main` takes all the width left of `.exp-side`, which has a fixed width (18rem, 20rem on very wide screens) and sits at the right edge.
- `.app-content:has(.exp-layout) { max-width: none; }` lifts the 1500 px limit on this page only; list and form pages keep it, so their lines don't get too long.
- Below 1200 px the Details panel goes under the tabs, as before.
- The substrate and viewer panes keep their 4:3 shape, so they simply get bigger on a wide screen.

## Step 55. Download the new TIFFs (one file or all as .zip)

The protocol ends with *Save As › Tiff in another folder*. The ELN already saves the kept slices as new files (in the Files tab, category "Processed data"). To put them in a folder of your own, for example to open them in Fiji, the **Result** box of the substrate tool now has:
- a download icon next to each new file (the normal, login-protected file download);
- **Download all (n files, .zip)** when there is more than one file.

The zip is made by `SubstrateZipView` (`/<pk>/analysis/substrate/file/<id>/download.zip`) from the files made with the **current** mark. It is stored without compression (TIFF pixels hardly compress, so this is fast) and written to a temporary file, not to memory, so large stacks are fine. The file names inside are the TIFF names; the zip is named after the image and the kept slices, e.g. `…_C2-WGA_488_slices_1-12.zip`.

## Step 56. Step 4 of the TNT workflow: remove the first 5 µm above the glass

The protocol (step 4, "tolgo gli stacks sotto 5 µm") opens the WGA and DAPI files of step 3, counts the slices less than 5 µm above the substrate (with 0.5 µm slices: 9), deletes them starting from the substrate side, and saves a new TIFF in another folder. In the ELN this is part **③** of the substrate tool (Lesly chose it on a card, 2026-12-21).

**The rule.** Heights are measured from the first substrate slice `s` (the mark): slice `k` is `(s − k) × z-step` µm above it. Slices **less** than the distance above it are removed; the slice exactly at the distance is kept. `near_substrate_plan(s, z_step, distance)` in `analysis/services.py`:
- `steps = ceil(distance / z_step − 1e-6)`; last kept slice = `s − steps`; removed = slices `s − steps + 1 … s − 1`.
- Example: `s = 26`, 0.5 µm, 5 µm → keep 1–16, remove 17–25 (9 slices, as in the protocol). With 0.3 µm: keep 1–9, remove 10–25 (16 slices).
- The small tolerance (1e-6) absorbs float noise in the .nd2 z-step (0.49999999999 µm counts as 0.5).
- The z-step is the exact one of the original .nd2 (Step 47). If it is unknown, the step refuses to run.

**What it does.** `run_remove_near_substrate()` starts from the step 3 files made with the current mark (all channels), checks they have `s − 1` slices, and writes new TIFFs named `…_z1-16_above5um.tif` (output kind `above`, workflow `remove_near_substrate`, migration `analysis/0004`). All or nothing; the step 3 files and the originals are kept. Optional notebook entry with a table (from, substrate, z-step, removed, kept, new file).

**In the panel.** Box ③ shows the z-step, which slices will go and which stay, and updates as you change the distance (5 µm by default). The **Result** box now has two groups, ② without the glass and ③ ≥ N µm above it, each with per-file downloads and **Download all (.zip)** (`?step=4` for the second zip).

"Adjust brightness/contrast, do not press Apply" in the protocol only changes the display. That is how the ELN viewer and substrate views always work: contrast never changes the pixel values in the files.

Small fix: box titles are written in capitals by CSS, which turned "µm" into "MM". The unit is now wrapped in `.sub-unit` (`text-transform: none`).

## Step 57. Substrate tool layout: steps on the right, display and results under the views

With step 4 the right-hand panel became too long, and the space under the four views was empty (Lesly). Now:
- **Under the views:** a display bar (slice with arrows, channel, black and white contrast) and the **Result** box, with the files of ② and ③ side by side, each with per-file downloads and "Download all (.zip)".
- **Right panel:** only the work, from top to bottom: Image (Choose / Upload), ① Mark, ② Remove the glass, ③ Remove the first µm above it, then the shared options (all channels, record each step in the notebook) and the status line.
- The two "Record in the notebook" boxes became one (`#sub-entry`), used by ② and ③.
- Only the layout changed (template, CSS, a few selectors in `substrate.js`); the server is the same.

## Step 58. Clearer button names in the substrate tool

Lesly found "Create again (slices 1–12)" unclear, and the slice numbers misleading on a button: they depend on the mark each experimentalist chooses. Buttons ② and ③ now say **Remove and save new TIFFs**, or **Save new TIFFs again** once the step is done for this mark (a second set of files is saved; the earlier ones are kept). A tooltip explains each case. The slices that will be kept and removed are still shown just above each button, computed from the mark (and the distance for ③).

## Step 59. Step ③: choose the number of slices, and buttons named after their step

Lesly: the 9 slices of the protocol were only an example; the experimentalist must be able to choose how many slices near the glass to remove. Box ③ ("Remove the slices near the glass") now has two linked fields:
- **Remove [n] slices above the glass**: what is sent to the server (`slices=n`).
- **or below [d] µm from the glass**: typing a distance fills in the number of slices with the rule of Step 56; typing a number of slices shows the matching distance, `(n + 1) × z-step` (the height of the first kept slice).
- At least one slice must stay; the panel says so and turns the button off otherwise.

The server (`run_remove_near_substrate(..., n_slices=n)`) records how the choice was made (`chosen_by`: slices or distance), the number of slices and the matching distance. File names stay like `…_z1-8_above2.5um.tif`.

Buttons now say what they do, with no "again" and no slice numbers: **Remove the substrate slices** (②) and **Remove the slices near the glass** (③). Clicking again after a step is done saves another set of files (the tooltip says so); the earlier files are kept.

## Step 60. Step ③: the µm value is the thickness removed

Lesly noticed that 4 slices showed 2.5 µm although one slice is 0.5 µm thick. The old field showed the height of the first kept slice above the first substrate slice ((n + 1) × z-step), which is confusing. Lesly chose the other reading: **the µm value is the thickness of stack removed, n × z-step**.

- 4 slices of 0.5 µm = 2 µm; typing 5 µm gives 10 slices (n = ceil(thickness / z-step), with a 1e-6 tolerance for z-steps like 0.49999999999).
- The protocol's "remove the stacks under 5 µm" therefore now removes 10 slices with a 0.5 µm step (before: 9). This is Lesly's decision.
- The panel still shows, as information only, **First kept slice: X µm above the glass** = (n + 1) × z-step.
- `near_substrate_plan(start, z, thickness)` returns (start − 1 − n, n). The run records `thickness_um`, `first_kept_height_um`, `n_slices_removed` and, when a µm value was typed, `requested_um`.
- New file names say what was cut off: `…_z1-8_minus2um.tif` (zip: `…_slices_1-8_minus2um.zip`). Files made before this change keep their `_above…um` names.

## Step 61. ② and ③ follow the slice chosen in ①

Lesly saw "Keep slices 1–24 / Remove 25–29" while ① showed slice 18, and thought the numbers were fixed. They were not hard-coded: they came from the SAVED mark (25), not from the slice on screen. Now the panel follows the slice chosen in ① (the slider), live:

- ② shows Keep 1–(s−1) / Remove s–N for the slice s on screen. The shaded "removed" part of the side views and of the intensity chart starts there too.
- If s is not the saved mark, ② says so, and its button saves the mark s/N first, then removes.
- ③ shows its plan from the same s. It can only run on the files made by ② for that same s, so its button waits with "Do ② with slice s first".
- `chosenStart()`, `savedStart()` and `renderPlan()` in static/js/substrate.js; `draw()` calls `renderPlan()` on every slice change. The server still works from the saved mark, so the numbers sent and shown always match.

## Step 62. No two new files with the same name

Lesly saw three files called `huh7_ctrl_7h_WGA002_z1-24.tif` in Result. They were not three channels: ② had been run three times with the same mark, and Result listed the files of every run with that mark. ③ then used all of them as its sources.

- Result (and ③) now use only the **newest** run of ② for the mark. Older files stay in the Files tab.
- `unique_name()` in analysis/services.py: every file saved by an analysis gets `_2`, `_3`... if the experiment already has a file with that name. So two different files never share a name.
- Test: `test_running_step2_twice_gives_distinct_names_and_one_result`. 181 tests.

## Step 63. Delete several files at once

Lesly: deleting files one by one in the Files tab takes too long. Now:

- Each row of the Files table has a checkbox (editors and owners only). The header checkbox selects all files. Shift+click ticks a whole range.
- When at least one file is ticked, a bar appears above the table: "N files selected · Delete selected · Clear selection".
- "Delete selected" opens ONE confirmation page that lists the files, with their size and date. Confirming deletes them all.
- Same rule as for one file: a soft delete (the file stays in storage with who deleted it and when). Only files of this experiment can be deleted. A viewer gets 403.
- Code: `AttachmentBulkDeleteView` (experiments/views.py, URL `/<pk>/files/delete/`, `ids` = the ticked files, at most 500), `static/js/files-select.js`, the `items` list in confirm_delete.html. Tests: `test_delete_several_files_at_once`, `test_viewer_cannot_delete_several_files`. 183 tests.

## Step 64. Count nuclei (TNT workflow step 5)

Lesly sent step 5 of the protocol (Fiji: Hoechst stack after the substrate removal, choose a few slices, Image › Stacks › Z Project, open the TRITC/WGA image next to it, Multi-point tool on each nucleus, Analyze › Measure, save the CSV in "nuclei counting", then a PNG and the selection as .roi). A mockup was approved for a first version ("build something, we evaluate it later"). New card: **Count nuclei**.

**Layout** (same style as the substrate tool: framed panes on the left, numbered steps on the right)

- Pane *Nuclei · Hoechst*: the Z projection of the chosen slices. Click = add a numbered point (click order, like Fiji). Click a point = remove it. Wheel = zoom, drag = move.
- Pane *Membrane · WGA 488*: the Max projection of the same slices of the membrane image, with the same points and the same zoom, to see whether a cell is complete. The membrane file is found automatically: the other channel of a multipage file, or the sister file of the same conversion / step 3 / step 4 run whose channel name contains WGA, TRITC, membrane or phalloidin.
- Strip *Slices to merge*: one thumbnail per slice, tick the ones to merge. The tool starts with one slice near the start, one in the middle and one near the end (`suggested_slices`, e.g. 3, 6, 10 of 12).
- ① slices, ② projection (Max, Sum, Average, Median, Std dev, Min), ③ Count / **Exclude** (orange ✕: a cell cut by the edge, recorded but not counted) / Undo (also Ctrl+Z), ④ Save.

**Decisions taken without Lesly (to review together)**

1. "Exclude" exists, so the record says which cells were left out and why.
2. One count per image: it is saved with the slices and projection used, and can be reopened and changed. Each save writes new files (a new analysis run); earlier files stay in the Files tab.
3. The slice numbers chosen ("SAVE THE NUMBER YOU SELECTED") are written in the CSV header and in the notebook entry.
4. No 8-bit conversion and no "Apply" of the contrast: the contrast is for display only. The projection is computed from the real 16-bit values; Sum, Average and Std dev give 32-bit float, like Fiji, so nothing is clipped.

**Files written by Save count** (category Analysis or Image, description "Nuclei counting ...")

- `<image>_count.csv`: `#` lines (image, checksum, channel, slices, projection, counts, pixel size, who, when), then `n,status,x_px,y_px,x_um,y_um`, one row per point (excluded rows have no number).
- `<image>_count.png`: the projection with the numbered points, the excluded crosses and a scale bar.
- `<image>_count.roi`: an ImageJ Multi-point selection of the counted points (written by hand in `analysis/nuclei.py`, format of ImageJ's RoiEncoder with sub-pixel coordinates). Checked with the independent `roifile` reader. In Fiji: open the PNG or the projection, then the .roi.
- Optional: `<image>_<projection>_z3-6-10.tif`, the projection itself (calibration kept).
- Optional notebook entry of type *Result (measured)* with the count and the files attached.

**Code**

- `analysis/nuclei.py`: `project()` (Fiji's Z Project maths), `render_png()`, `clean_points()`, `counts_csv()`, `counted_png()`, `multipoint_roi()` / `read_multipoint_roi()`, `write_projection_tiff()`.
- Model `NucleiCount` (migration 0005): one per image file, with channel, membrane file, slices, projection, contrast, points `[{x, y, excluded}]` in full-size pixels, counts, last run. New workflow `count_nuclei` and output kinds `count_table`, `count_image`, `count_roi`, `projection`.
- `services.run_count_nuclei()` (all or nothing), `nuclei_partner()`, `write_count_entry()`.
- Views: `CountProjectionView` (`/<pk>/files/<id>/tiff/projection/?z=3,6,10&m=sum&c=0`), `CountStateView` (`/<pk>/analysis/count/file/<id>/`), `CountSaveView` (`/<pk>/analysis/count/`, editors only). `count_choices()` opens first a Hoechst/DAPI file not counted yet, preferring step 4, then step 3 files.
- `static/js/nuclei-count.js`, styles `.nc-*` in eln.css. Leaving the page with unsaved points asks for confirmation.
- Tests: `NucleiCountTests` (8). 191 tests.

**Not done yet**: automatic nuclei detection (could later suggest points to accept or remove), counting the TNTs themselves (next protocol step), a summary table of the counts of all images.

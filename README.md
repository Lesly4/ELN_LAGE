# ELN LAGE: Electronic Laboratory Notebook

A web-based electronic laboratory notebook built with Django. Researchers
organise their work in **projects**, record **experiments** inside them, and
keep a dated log of what was done, why and how. The log can be edited, and
every edit is kept in a history. Each experiment also records its samples,
files and equipment.

Status: **MVP under active development.** It runs and is tested, but it is not
yet validated for regulated use (see [Limitations](#limitations)).

## Features so far

### Projects and experiments
- **Projects** group as many experiments as needed, like folders. Every
  experiment belongs to a project. A project has a title, description, aims,
  status (active, on hold, completed, archived), responsible person, dates
  and funding.
- **Free identifiers** for projects and experiments, chosen by the
  researcher (for example `HuH7-H2O2-run4`). If the field is left blank, the
  app creates one automatically (`PRJ-2026-001`, `EXP-2026-0001`).
  Identifiers must be unique (case-insensitive) and can be changed later.
- **Project tree in the sidebar**: projects with their experiments, a text
  filter, and remembered open/closed state.
- **Trash bin**: deleted experiments can be restored or deleted permanently.

### Notebook entries
- A **timeline grouped by day**. Entry types are note, protocol step,
  observation, result, interpretation and deviation. Each type has its own
  colour and filter chip.
- **When it happened** (`occurred_at`) is stored separately from **when it was
  written** (`recorded_at`).
- **Editing with history**: every edit saves a revision snapshot. A deleted
  entry is only marked as deleted (soft delete), not erased. An entry can
  amend an earlier one.
- **Word-processor editor** (Quill 2) with these tools:
  - headings, fonts, sizes and colours
  - lists and checklists, alignment, line spacing
  - links, special characters, find and replace
  - images uploaded into the text: resize them, drag them anywhere in the
    text, align them or let the text wrap around them
  - **figure boards**: a slide-like area where images, text labels and
    arrows can be placed freely (e.g. annotated microscopy panels); the
    whole board can be moved, resized and aligned like an image
- **Tables** in entries: merged cells, header rows, multi-line cells, plus
  copy, cut and paste of whole tables (also on plain http).
- Before an entry is saved, its HTML is cleaned: only allowed tags are kept
  (`nh3` library).

### Samples, files and equipment
- **Samples** per experiment, each with a unique label.
- **File attachments** of any type (raw data, images, documents):
  - each file gets a SHA-256 checksum, a category and an optional link to an
    entry;
  - the file itself cannot be changed; its description and category can be
    edited, and those edits are kept in a history;
  - files are only sent to logged-in project members.
- **Equipment catalogue** shared by the lab. For each experiment you record
  which instrument was used, why, which software version, and its settings
  (name, value, unit).

### Analysis
- **Analysis tab** per experiment. First workflow: **convert Nikon .nd2
  confocal files to TIFF** (one multipage TIFF and/or one mono TIFF per
  channel, bit depth kept, pixel size in µm, ready for Fiji), without
  NIS-Elements.
- Every run is recorded: input checksums and metadata, settings, software
  versions, who and when, a log, and which TIFF came from which .nd2. An
  optional notebook entry is written with the TIFFs attached.
- **Image viewer** in the same tab: look at any TIFF of the experiment without
  downloading it (z-slices, max projection, channel overlay, contrast, zoom,
  full screen, scale bar in µm).

### Export
- **JSON** export of a whole experiment (machine-readable, versioned format).
- **PDF** export (ReportLab) with formatted text, tables and images.

### People and permissions
- **Self sign-up** from the login page, with **email confirmation**.
  It can be turned off with `ELN_ALLOW_SIGNUP=0`.
- **Project members** with three roles:

  | Role | Can do |
  |---|---|
  | Viewer | read the project and its experiments, download files, export |
  | Editor | also create and change experiments, entries, samples, files and equipment usage; use the trash |
  | Owner | also edit or delete the project, manage members, delete from the trash for good |

- **Owners add people by email and role.** A person who already has an
  account joins at once. An unknown address gets an invitation, and the
  person becomes a member after signing up and confirming that email.
- People who are not members of a project cannot see it at all.
- Users can change their password (key icon at the bottom of the sidebar).

### Deployment-ready settings
- All server settings come from environment variables (see below).
- With `DJANGO_DEBUG=0`, the app turns on HTTPS redirect, secure cookies and
  HSTS.
- It works behind a reverse proxy.
- SQLite is used for development and PostgreSQL for a server.
- Bootstrap, Bootstrap Icons and Quill are stored in `static/vendor` instead
  of being loaded from a CDN, so the app also works on a lab network without
  internet.

## Quick start (Linux)

```bash
cd ~/Documents/ELN_LAGE
python3 -m venv .venv            # 1. isolated Python environment
source .venv/bin/activate        # 2. activate it (in every new terminal)
pip install -r requirements.txt  # 3. install the dependencies
python manage.py migrate         # 4. create or update the database tables
python manage.py createsuperuser # 5. create the administrator account
python manage.py test            # 6. optional: 163 tests should pass
python manage.py runserver 8001  # 7. open http://127.0.0.1:8001/
```

- Admin interface: http://127.0.0.1:8001/admin/
- Any free port works; 8001 is only an example.
- In development, emails (sign-up confirmation, invitations) are printed in
  the terminal where `runserver` runs.

## Project layout

```
config/        settings and top-level URLs
accounts/      custom User model, sign-up and email confirmation
projects/      Project, ProjectMembership, ProjectInvitation, permission rules
experiments/   Experiment, Entry (with revisions), Sample, Attachment,
               trash, rich-text cleaning, JSON/PDF export
equipment/     equipment catalogue, usage and settings per experiment
analysis/      analysis runs (e.g. .nd2 to TIFF) with provenance of every output
templates/     shared templates (layout, sidebar, login, sign-up)
static/        CSS and JavaScript, plus vendored Bootstrap, icons and Quill
media/         uploaded files (not in Git: back it up with the database)
docs/GUIDE.md  step-by-step explanation of how this was built and why
```

## Settings via environment variables

| Variable | Default | Purpose |
|---|---|---|
| `DJANGO_SECRET_KEY` | insecure dev key | must be set outside development |
| `DJANGO_DEBUG` | `1` | set `0` in production (turns on HTTPS settings) |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` | comma-separated host names |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | (empty) | e.g. `https://eln.example.org` |
| `DJANGO_BEHIND_PROXY` | `0` | set `1` when a reverse proxy handles HTTPS |
| `DJANGO_HSTS_SECONDS` | `3600` | HSTS duration when `DJANGO_DEBUG=0` |
| `DJANGO_MEDIA_ROOT` | `media/` | where uploaded files are stored |
| `ELN_MAX_UPLOAD_MB` | `10240` (10 GB) | max size per uploaded file; `0` = no limit. On a server also raise Nginx `client_max_body_size` |
| `ELN_ALLOW_SIGNUP` | `1` | set `0` so only administrators create accounts |
| `DB_ENGINE` | (SQLite) | set `postgresql` to use PostgreSQL |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | | PostgreSQL connection |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USER`, `EMAIL_PASSWORD`, `EMAIL_USE_TLS` | | SMTP server; without `EMAIL_HOST`, emails go to the terminal |
| `DEFAULT_FROM_EMAIL` | `eln@localhost` | sender address of the app's emails |

Never commit real values (passwords, secret key) to Git.

## Tech stack

- Python 3.13 and Django 6.1
- SQLite or PostgreSQL
- Bootstrap 5.3
- Quill 2 with quill-table-better
- nh3, ReportLab and Pillow

Exact versions are pinned in `requirements.txt`.

## Roadmap (not done yet)

- Parameters with units, reagents and stock solutions, reusable protocols.
- Login with email address, password reset by email.
- FAIR-oriented export (RO-Crate), persistent identifiers, richer metadata.
- Audit trail and electronic signatures for regulated environments.

## Limitations

- Not legally compliant or validated for regulated use
  (GLP, 21 CFR Part 11).
- The equipment catalogue is shared by the whole lab, not per project.
- If the newest automatic identifier of a year is deleted permanently, the
  app can give that identifier again.

## Learning guide

`docs/GUIDE.md` explains each step (33 so far): what was built, why, which
files changed, and how to try it yourself.

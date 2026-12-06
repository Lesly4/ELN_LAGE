# ELN LAGE: Electronic Laboratory Notebook (MVP)

A Django web app where researchers record experiments: general information,
samples, and a dated log of observations, results, interpretations and deviations.

## Quick start (Linux)

```bash
cd ~/Documents/ELN_LAGE
python3 -m venv .venv            # 1. isolated Python environment
source .venv/bin/activate        # 2. activate it (do this in every new terminal)
pip install -r requirements.txt  # 3. install Django
python manage.py migrate         # 4. create the SQLite database tables
python manage.py createsuperuser # 5. create your login
python manage.py test            # 6. optional: 12 tests should pass
python manage.py runserver       # 7. open http://127.0.0.1:8000/
```

Admin interface: http://127.0.0.1:8000/admin/

## Layout

```
config/        project settings and top-level URLs
accounts/      custom User model (researcher)
experiments/   Experiment, Sample, Entry: models, forms, views, templates, tests
templates/     shared templates (base layout, login, form rendering)
static/        CSS, plus Bootstrap and icons stored locally (no CDN)
media/         uploaded files (not in Git: back it up with db.sqlite3)
docs/GUIDE.md  step-by-step explanation of how this was built and why
```

## Settings via environment variables

| Variable | Default | Purpose |
|---|---|---|
| `DJANGO_SECRET_KEY` | insecure dev key | must be set outside development |
| `DJANGO_DEBUG` | `1` | set `0` in production |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` | comma-separated |
| `DJANGO_MEDIA_ROOT` | `media/` | where uploaded files are stored |
| `ELN_MAX_UPLOAD_MB` | `100` | max size per uploaded file |
| `DB_ENGINE` | (SQLite) | set `postgresql` to use PostgreSQL |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | | PostgreSQL connection |

Not legally compliant or validated for regulated (GLP / 21 CFR Part 11) use.

# Djinni IT Market Analytics — ETL & dbt Pipeline

An end-to-end data engineering pipeline that extracts daily job market analytics from [Djinni](https://djinni.co/) (the largest Ukrainian IT job board), loads it into PostgreSQL, and transforms it into analytical data marts with **dbt**.

The pipeline collects **aggregated** public market metrics (open positions, active candidates, salary ranges, the Djinni Index) across tech categories, experience levels, and work formats. Running it daily builds a historical time series that the website itself does not provide.

## Architecture & Data Flow

```mermaid
graph LR
    A[Djinni.co] -->|Extract: curl_cffi + BeautifulSoup| B(Raw HTML)
    B -->|Transform: pandas| C(Cleaned data)
    C -->|Load: SQLAlchemy UPSERT| D[(PostgreSQL)]
    D -->|dbt| E[stg_djinni_market_snapshot]
    E -->|dbt| F[mart_market_trends]
    F -->|EDA| G[Jupyter Notebook]
```

## Key Engineering Decisions

- **Browser-like HTTP client:** standard `requests` gets blocked by Djinni's bot protection, so extraction uses `curl_cffi` with a Chrome TLS fingerprint, rate limiting, and retry/backoff handling (`429 Retry-After` and skipped-request threshold).
- **Idempotent loads:** the load stage writes to a temporary table and executes `INSERT ... ON CONFLICT` (UPSERT) keyed on `(snapshot_date, category, experience_years, work_format)` inside a single transaction, then drops the temp table. Re-runs never create duplicates.
- **Time series without `LAG()`:** 7-day and 30-day dynamics in `mart_market_trends` use exact-date self-joins (`snapshot_date - INTERVAL '7 days'` / `'30 days'`) instead of window functions. If a run is missed, `LAG()` would silently compare the wrong dates; a self-join returns `NULL` instead.
- **Data quality & freshness:** dbt schema tests (`not_null`, `accepted_values`), singular SQL tests (`assert_no_duplicate_snapshots`, `assert_valid_salary_ranges`, `assert_candidates_per_job_precision`), and source freshness checks (`warn_after: 24h`, `error_after: 48h`) guard data integrity.
- **Environment-driven config:** both Python (`load.py`) and dbt (`dbt_djinni/profiles.yml`) read database credentials from environment variables (`DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_SSLMODE`), with safe fallbacks (`DB_PORT=5432`, `DB_SSLMODE=require`) when optional vars are unset or empty.

## Tech Stack

| Layer | Tools |
|---|---|
| Language | Python 3.12 |
| Extraction | `curl_cffi`, `BeautifulSoup4` |
| Transformation & loading | `pandas`, `SQLAlchemy`, `psycopg2` |
| Database | PostgreSQL 16 |
| Data modeling & tests | dbt (`dbt-postgres`) |
| Containers | Docker, Docker Compose |
| CI / Automation | GitHub Actions (`ci.yml`, `daily_etl.yml`) |
| Code quality & testing | `ruff`, `pytest` |
| Exploration & charts | JupyterLab, `matplotlib`, `seaborn` |

## Project Structure

```text
.
├── .github/workflows/
│   ├── ci.yml                 # Lint, unit tests, dbt parse, Postgres + dbt integration job
│   └── daily_etl.yml          # Scheduled daily ETL + dbt build + source freshness
├── dbt_djinni/
│   ├── models/
│   │   ├── sources.yml        # Raw table source & freshness SLA
│   │   ├── staging/           # stg_djinni_market_snapshot
│   │   └── marts/             # mart_market_trends
│   ├── tests/                 # Singular SQL data quality tests
│   └── profiles.yml           # Env-var-driven dbt profile (no ~/.dbt setup required)
├── notebooks/
│   └── djinni_market_eda.ipynb # Exploratory analysis & visualizations of mart data
├── sql/
│   └── schema.sql             # PostgreSQL DDL for djinni_market_snapshot
├── tests/
│   ├── test_*.py              # Unit tests (extract, transform, load, main)
│   └── integration/           # Opt-in end-to-end PostgreSQL + dbt tests
├── config.py / extract.py / transform.py / load.py / main.py
├── Dockerfile / docker-compose.yml / .dockerignore
├── pyproject.toml             # ruff & pytest configuration
├── requirements.txt           # Runtime dependencies
└── requirements-dev.txt       # Runtime + ruff, pytest, Jupyter/plotting tools
```

## How to Run Locally

### Option A: Docker Compose (recommended for local Postgres + ETL)

1. Copy `.env.example` to `.env` and fill in your local credentials:

```ini
DB_USER=your_db_username
DB_PASSWORD=your_db_password
DB_HOST=localhost
DB_PORT=5433
DB_NAME=your_db_name
DB_SSLMODE=disable
```

2. Start PostgreSQL (auto-initialized from `sql/schema.sql`, exposed on `127.0.0.1:5433`) and run the ETL container:

```bash
docker compose up --build
```

Inside Docker Compose, `etl_parser` connects to the `db` service over the internal Docker network (`DB_HOST=db`, `DB_PORT=5432`, `DB_SSLMODE=disable`).

### Option B: Local Python Virtual Environment

1. **Setup**

```bash
git clone https://github.com/WolandEmort/djinni-market-etl.git
cd djinni-market-etl
python -m venv .venv

# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

# Runtime only:
pip install -r requirements.txt
# Or runtime + dev/lint/test/EDA tools:
pip install -r requirements-dev.txt
```

2. **Initialize the database & `.env`**

Create `.env` from `.env.example` (set `DB_SSLMODE=disable` for local Postgres; omit or set `require` for cloud/managed Postgres) and apply `sql/schema.sql` if not using Docker Compose:

```bash
psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -f sql/schema.sql
```

3. **Run the ETL**

```bash
python main.py
# Optional CLI filters:
python main.py --exp 0,1,2,3,5 --format both   # --format: all | remote | both
```

4. **Build dbt models & check freshness**

The repository includes `dbt_djinni/profiles.yml`, which reads `DB_*` variables directly from the environment. Load `.env` into your shell (or export `DB_*`) and run:

```bash
dbt build --project-dir dbt_djinni --profiles-dir dbt_djinni
dbt source freshness --project-dir dbt_djinni --profiles-dir dbt_djinni
```

## Analytics Output (`mart_market_trends`)

The final mart provides these derived metrics out of the box:

| Metric | Description |
|---|---|
| `candidates_per_job` | Competition index: active candidates per open position (`NULL` when `jobs_count = 0`) |
| `salary_expectation_gap` | Difference between candidate mid salary expectations and company mid offers |
| `candidates_change_7d` | 7-day change in active candidates (exact `INTERVAL '7 days'` match) |
| `jobs_change_7d` | 7-day change in open positions |
| `competition_change_7d` | 7-day change in `candidates_per_job` |
| `candidates_change_30d` | 30-day change in active candidates (exact `INTERVAL '30 days'` match) |
| `jobs_change_30d` | 30-day change in open positions |

## Exploratory Data Analysis (Notebook)

`notebooks/djinni_market_eda.ipynb` queries `mart_market_trends` from PostgreSQL and visualizes competition, salary gaps, and market trends across categories and experience levels.

Install dev dependencies (`pip install -r requirements-dev.txt`) and launch JupyterLab:

```bash
jupyter lab notebooks/djinni_market_eda.ipynb
```

## Development, Testing & CI

Install dev dependencies with `pip install -r requirements-dev.txt`.

```bash
# Lint & format checks
ruff check .
ruff format --check .

# Unit tests (no database required)
pytest -v -m "not integration"

# Validate dbt project parsing
dbt parse --project-dir dbt_djinni --profiles-dir dbt_djinni
```

**Integration tests** (`tests/integration/test_db_pipeline.py`) verify `sql/schema.sql`, `load_data` UPSERT idempotency and temp-table cleanup, `dbt build`, and `mart_market_trends` 7d/30d calculations against a live PostgreSQL instance. They are opt-in:

```bash
# With DB_* pointing to a test database:
RUN_INTEGRATION_TESTS=1 pytest -v -m integration
```

### GitHub Actions Workflows

- **CI (`.github/workflows/ci.yml`):** runs on push/PR to `main` and manual dispatch:
  1. `lint-and-test`: `ruff check`, `ruff format --check`, unit tests (`pytest -v -m "not integration"`), and `dbt parse`.
  2. `dbt-integration`: spins up an ephemeral `postgres:16-alpine` service and runs `pytest -v -m integration`.
- **Daily ETL (`.github/workflows/daily_etl.yml`):** runs daily at `03:23 UTC` (`05:23 UA`) and via `workflow_dispatch`. Uses repository secrets (`DB_HOST`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, plus optional `DB_PORT` and `DB_SSLMODE`) to execute `python main.py`, `dbt build`, and `dbt source freshness`.

## Notes

- The pipeline is intended for personal and educational use. It collects only aggregated public statistics, not personal data. Check Djinni's terms of use before running it at scale.
- Historical metrics (`7d` / `30d` changes) accumulate as daily snapshots are collected over time.

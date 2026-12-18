# Repository Guidelines

## Project Structure & Module Organization

CodexLab is a Python 3.11+ FastAPI task tracker used for Codex training. `README.md` describes the exercises and intentionally incomplete behavior.

- `app/main.py`: HTTP routes, query parameters, response models, and 404 handling.
- `app/schemas.py`: Pydantic models, validation, and status/priority enums.
- `app/service.py`: task creation, lookup, filtering, and completion logic.
- `app/store.py`: JSON persistence and numeric ID generation.
- `data/tasks.json`: mutable sample task records.
- `requirements.txt`: runtime dependency ranges.

Keep validation in schemas, business logic in the service, and disk access in the store. `tests/test_status_filter.py`, `tests/test_q_filter.py`, and `tests/test_task_completion.py` cover filtering and completion. There are no frontend assets or build artifacts.

## Build, Test, and Development Commands

Run from the repository root. These examples use Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pip check
python -m uvicorn app.main:app --reload
```

These commands create/activate the environment, install dependencies, check compatibility, and start development serving. With an existing environment, skip creation. No build step is required. The API runs at `http://127.0.0.1:8000`; interactive documentation is at `/docs`.

## Coding Style & Naming Conventions

Follow existing Python style: four-space indentation, `snake_case` functions/variables, `PascalCase` models/enums, and `UPPER_SNAKE_CASE` constants. Use type hints, short function docstrings, relative package imports, and timezone-aware UTC timestamps. No formatter or linter is configured; avoid unrelated formatting changes.

## Testing Guidelines

Use built-in `unittest` with FastAPI's test client (`httpx2`). Install `requirements-dev.txt`, then run `python -m unittest discover -s tests -v`. Tests use temporary JSON storage without a running server. See README for separate suite commands. No coverage threshold is configured. For manual checks:

```powershell
curl.exe http://127.0.0.1:8000/health
curl.exe "http://127.0.0.1:8000/tasks?status=open&q=plan"
```

For relevant changes, verify status filtering, case-insensitive search, missing-task responses, and completion persistence through a follow-up GET. Distinguish expected behavior from observed results. Put additional tests in `tests/test_*.py` and document new dependencies.

## Commit & Pull Request Guidelines

History uses concise imperative subjects, sometimes prefixed with `docs:`; no strict convention is established. Use focused messages such as `Fix task completion persistence`. Describe behavior changes, relevant lab tasks/issues, and verification results in pull requests.

Review `git diff` before committing. Exclude incidental runtime edits to `data/tasks.json`; preserve pre-existing user changes. Never commit `.venv/`, `.env`, or secrets. Change intentional lab defects only when the assigned task calls for it.

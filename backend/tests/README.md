# Backend test architecture

Tests are organized by execution requirement first and domain second:

- `unit/` contains isolated in-process tests.
- `integration/` contains tests that require PostgreSQL, Redis, workers or other real adapters.
- `security/`, `contracts/` and `architecture/` are mandatory quality boundaries that complement both levels.
- `migrations/`, `benchmarks/` and `evaluations/` are explicit release or scheduled cohorts.
- Shared fixtures, factories and fakes live in `fixtures/`, `factories/` and `fakes/`.

Pytest discovery and marker definitions are centralized in `backend/pyproject.toml`. Fixtures are loaded as plugins but provision resources only when requested by a test.

Useful local commands:

```bash
cd backend
uv run pytest tests/unit
uv run pytest tests/contracts tests/architecture
uv run pytest tests/integration
```

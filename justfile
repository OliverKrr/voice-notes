# List recipes
default:
    @just --list

# Lint, format check and tests
ci:
    uv run ruff check .
    uv run ruff format --check .
    uv run pytest -q

# Format the code
fmt:
    uv run ruff format .
    uv run ruff check --fix .

# Renew the README's screenshots from made-up notes (needs Google Chrome)
screenshots:
    uv run scripts/screenshots.py

# Run the service locally on :8080 with throwaway secrets and data in ./.data
dev:
    NOTES_DATA_DIR=.data NOTES_UPLOAD_TOKEN=dev NOTES_PROXY_SECRET=dev uv run voice-notes

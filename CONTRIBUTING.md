# Contributing

Contributions are welcome.

## Local setup

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
pytest
```

## Contribution guidelines

- Keep snapshots minimal: never add issue content, comments, attachments, or credentials.
- Add or update tests for any change to drift classification.
- Preserve the CLI exit-code contract: `0` when no drift reaches the `--fail-on` severity (breaking by default), `1` for an operational or usage error, and `2` when it does.
- Do not commit real Jira snapshots. Use synthetic fixtures under `examples/` or `tests/`.

For larger changes, open an issue first with the proposed data contract and compatibility behaviour.

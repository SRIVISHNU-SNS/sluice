## Summary

<!-- What changed and why? Link the issue or discussion if there is one. -->

## Type of change

- [ ] Bug fix
- [ ] New feature
- [ ] Documentation
- [ ] Refactor / internal cleanup
- [ ] Tests / fixtures
- [ ] CI / tooling

## How it was tested

<!-- Commands you ran, new tests you added, and anything you checked manually. -->

```text
python -m pytest
python -m ruff check src tests examples
```

## Checklist

- [ ] No runtime dependencies were added (stdlib only, Python ≥ 3.11).
- [ ] Tests are offline and use the fixture server in `tests/conftest.py`.
- [ ] New behaviour has tests, including an error path or edge case.
- [ ] Public functions/classes have type hints and sensible docstrings.
- [ ] Every interface affected by the change was updated together (Python API,
      CLI, REST + OpenAPI, MCP) and validated consistently.
- [ ] Errors use the existing `SluiceError` hierarchy with stable `code` values.
- [ ] `README.md` and the relevant page(s) in `docs/` are updated.
- [ ] `CHANGELOG.md` has an entry under `Unreleased` for user-visible changes.
- [ ] Changes are focused and follow the surrounding code style.

## Notes for reviewers

<!-- Anything tricky, follow-up work, or open questions. -->

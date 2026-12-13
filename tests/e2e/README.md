# End-to-End Tests

End-to-end tests for the `tunaos-packages` factory pipelines. These tests run
with the standard pytest suite and require no network access or container
runtime.

## Running

```bash
python3 -m pytest tests/e2e/ -v
```

## Coverage

| File | End-to-end flow covered |
| --- | --- |
| `test_factory_planning_e2e.py` | Contract validation -> matrix planning -> batching/sharding -> build-chain publish resolution |
| `test_tideforge_recipe_e2e.py` | Recipe validation -> target planning -> verify metadata -> multi-format artifact rendering (RPM, DEB, Arch, Gentoo) |
| `test_request_and_publish_verify_e2e.py` | Natural-language request resolution (`request.py`), isolated release-track adoption, and HTTP served-index wave verification (`verify-published-wave.py`) |

## Complementary runtime verification

Container-level install/verify and live-repository gates run in dedicated CI
workflows and BATS suites:

- `scripts/verify-package-factory-cell.sh` — installs and verifies built RPMs inside target containers.
- `scripts/verify-published-wave.py` — verifies published waves against live `repo.tunaos.org` indexes.
- `tests/bats/` — BATS shell integration tests for build-chain and install scripts.

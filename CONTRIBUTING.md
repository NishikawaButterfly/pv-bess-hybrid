# Contributing

Reports of wrong results, questions and pull requests are welcome.

For a security problem, follow the [security policy](SECURITY.md) instead of opening
an issue.

## Report a wrong result

Open an issue with the smallest scenario and hourly series that show it, the command, the
version (`pv-bess --version`), and the value that you expected with the reason for it: a
formula, a source, or a calculation of your own. Use made-up data. Do not send data of a
real plant, customer or tender.

## Set up and check

Python 3.12 or later is required.

```bash
python -m venv .venv
# Activate .venv with the command for your shell, then:
python -m pip install -r requirements-dev.txt -r requirements-api.txt -r requirements-xlsx.txt
python -m pip install --no-deps -e .

ruff format --check .
ruff check .
mypy src
python -m unittest discover -s tests
```

CI runs the same commands, and the tests of the web page in Chromium. Without
Playwright those tests are skipped.

## Propose a change

- Open an issue first for a change of a result, of a file format or of the API. It is cheaper to agree on it before it is written.
- Write the test first, and see it fail without your change.
- If the same input gives another result, raise `MODEL_VERSION` in `src/pv_bess/models.py` and say in the changelog what an earlier result was worth.
- A change of a formula changes the [methodology](docs/methodology.md) too, and a change of a file changes the [data contract](docs/data-contract.md). The [user guide](docs/user-guide/README.md) shows what the program prints.
- Add a line under *Unreleased* in the [changelog](CHANGELOG.md), for the people who use the program and do not read its code.
- Keep one subject in each pull request. Say what was wrong, what changes, how you checked it, and what it does not cover.

Contributions are published under the [license](LICENSE) of the project.

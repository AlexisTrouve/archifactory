# Contributing

Thanks for looking. A few rules keep the map trustworthy.

## Setup

```sh
python -m pip install -e ".[dev]"
python -m playwright install chromium
ARCHIFACTORY_BROWSER=chromium python -m pytest      # Edge is the default browser when the variable is unset
```

## Rules

- **Test first.** A bug fix comes with the test that failed before it. A new feature comes with tests that
  were red before the code existed. Tests stay in the suite.
- **The viewer is tested in a browser.** A change to `archifactory/viewer/` needs an end-to-end test in
  `tests/e2e/` that wheels, clicks or drags through Playwright (`tests/e2e/driver.py`). Reading the code does
  not prove what the canvas draws.
- **The language is a contract.** A new element kind, station kind or journal operation changes
  `archifactory/schema/`, `docs/langage.md`, the validator and the viewer legend in the same change.
- **Never rewrite a journal.** `*.journal.jsonl` files are append-only: undo is a new line.
- **Ids come from names, never from positions**, so that anchors survive re-extraction.
- **Comment the why.** Each module starts with WHAT / WHY / HOW. Comments explain decisions, not syntax.
- **Fixtures are public.** Do not commit code or models from a private code base. Write a small fixture in
  `tests/fixtures/` that reproduces the shape you need. `examples/private/` is git-ignored for local trials.

## Language

Code, comments, commit messages and this repository's English docs are in English. The visual language
reference (`docs/langage.md`) and the viewer's interface are currently in French. Translations are welcome.

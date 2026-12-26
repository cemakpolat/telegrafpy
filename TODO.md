# To do

As of December 26, 2026, version 1.4.1. The planned features are done and no open bug is known.

## To check

- [ ] **24-hour test of 1.4.0.** Started on December 26, 2026 at 11:30, so the result is complete on
  December 27 at about 11:30, later if the computer sleeps meanwhile. How it works: [test-harness/README.md](test-harness/README.md)

  ```bash
  python3 test-harness/soak_check.py 24h
  ```

  For comparison, 1.0.1 over 12.3 hours: 857,465 metrics sent, 259 lost, 143 to 145 MB of memory.
- [ ] **AI agents with the real Claude API.** So far they were only tested without it. Needs
  `ANTHROPIC_API_KEY`, and every call costs money. Begin with one scenario:

  ```bash
  python -m extensions.agentic.scenarios.runner --scenario 01_throughput_drop --no-dry-run
  ```

  In the agent itself, set `max_llm_calls_per_hour` in `[agentic]` low at first (default: 100). Also compare
  the default `model`, `claude-sonnet-4-6`, with a newer one.
- [ ] **Cloud plugins with the real services.** Needs test accounts for AWS, Azure and Google Cloud. S3, Azure
  Blob Storage and Google Cloud Storage were tested against local stand-ins.
- [ ] **PyPI.** Set the secret `PYPI_API_TOKEN` in the GitHub repository. Without it, a release builds the
  package but does not upload it.

## Small things

- [ ] The web API and the AI agents do not start by themselves once a missing secret is there. The agent has to
  be restarted. Plugins do start by themselves.
- [ ] Dead links in [docs/reports/MEDIUM_ARTICLE.md](docs/reports/MEDIUM_ARTICLE.md).

## Only if somebody needs it

Session windows, OAuth2 logins of a person, Homebrew and a package repository, CoAP certificates: see
[docs/MISSING_FEATURES.md](docs/MISSING_FEATURES.md).

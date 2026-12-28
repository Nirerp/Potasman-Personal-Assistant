# Contributing

Thanks for helping improve Potasman. For a large change, open a feature issue first. Follow the [community license](LICENSE). By submitting a contribution you confirm you can distribute it under these terms. Keep third-party notices and document new dependencies.

1. Fork the repository. Create a focused branch from current main, for example `git switch -c fix/calendar-timezone`.
2. Add a synthetic regression case. Keep financial calculations deterministic, Google content out of logs and writes behind a preview and one-time confirmation. Update relevant English and Hebrew examples.
3. Run the [checks](docs/ci.md) and inspect your diff for private data and deployment settings.
4. Open a PR against main with a conventional title such as `fix: preserve calendar timezone`. Explain user impact, tests, permissions and rollback. Resolve feedback on the branch.

Only Nirerp merges accepted PRs after required checks pass. Do not push directly to main. No deployment keys are needed. Report vulnerabilities [privately](SECURITY.md).

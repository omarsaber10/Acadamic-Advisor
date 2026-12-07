# Contributing

Thanks for helping improve Academic Advisor.

## Before opening a pull request

1. Create a focused branch from `main`.
2. Do not add real student records, API keys, passwords, private bylaws, or production exports.
3. Keep academic decisions deterministic and explainable; do not move approval authority into an LLM.
4. Update the relevant documentation when changing an API route, database migration, workflow contract, or environment variable.
5. Run `python -m unittest discover -s tests` and `cd frontend && npm run build` locally when your change touches those areas.

## Pull requests

Describe the problem, the approach, how you tested it, and any migration or configuration steps. Include screenshots for visible frontend changes. Keep migrations backward-aware and call out destructive operations explicitly.

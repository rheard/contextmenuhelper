# For AI agents

This repository is documented for people. Work the way a careful human contributor would.

- Read README.md and CONTRIBUTING.md (if there is one) before changing code. They are the instructions; this file only points to them.
- Before calling a change finished, run every check the project has: the tests and linters set up in pyproject.toml, and whatever the CI workflows in .github/workflows/ run. Say which ones you couldn't run.
- Don't add or extend agent configuration here (this file, CLAUDE.md, .claude/, rules, skills). Personal preferences belong in your user-level config.
- When you learn something the next contributor would need, propose it as a docs edit, a code comment where the surprise is, or a test that catches it. Not here.

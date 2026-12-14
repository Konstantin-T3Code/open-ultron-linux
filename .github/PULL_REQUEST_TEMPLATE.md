## Summary

<!-- What changes, and why. One or two sentences for the changelog if user-visible. -->

## Type of change

- [ ] Bug fix
- [ ] New feature or tool
- [ ] Documentation only
- [ ] Refactoring, no behaviour change
- [ ] Guard, confirmation or security-relevant change

## Checklist

- [ ] Tests pass: `cd brain && uv run --with pytest python -m pytest -q`
- [ ] New or changed behaviour has tests, including failure paths
- [ ] Guard changes (`guard.py`, `guard_rules.py`, `confirm.py`, tool confirmations): the change does not weaken a rule, or a test shows the old behaviour was intentional and the new one is safe
- [ ] New tools return strings, catch expected errors, and ask on screen before any side effect
- [ ] No secrets, personal data, real names, home paths or mail content in code, tests, fixtures or docs
- [ ] `CHANGELOG.md` updated under “Unreleased” (if user-visible)
- [ ] Docs updated: `README.md`, `brain/README.md` (German), `CONTRIBUTING.md` as needed
- [ ] Orb changes checked on Omarchy/Hyprland (describe below), or not applicable

## Manual testing

<!-- What you ran on a real desktop, if anything. Note any step you could not test. -->

## Security notes

<!-- Anything a reviewer should look at closely: new inputs, new paths, new network calls, new confirmation logic. -->

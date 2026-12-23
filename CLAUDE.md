# Working on this repo

A Home Assistant custom integration (`custom_components/household_shopping`) with its own dashboard
card. This repo is public: no household details (real names, places, stores near home, devices,
phones, amounts) in code, tests, docs or commit messages. Tests use `person.alex` and `person.sam`,
made-up devices and made-up shops.

## The spec comes first

`docs/REQUIREMENTS.md` is the one spec, of current behaviour. Read the requirements you're touching
before changing code, and change them in the same commit as the code.

## Checks

```sh
pytest -q   # browser tests run when Node and Playwright are there
```

`requirements_test.txt` pins the test packages. Move them together, and only to a pair you've
seen pass.

## Releasing

1. Bump `version` in `manifest.json` and `VERSION` in the card to the same number.
2. Commit and push `main`, then tag `v<version>` and push the tag.
3. Installing it on the household's HA is done only when the owner asks.

## Rules

- No pull requests unless asked.

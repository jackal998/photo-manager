# Translation catalogs

YAML files that drive `infrastructure/i18n.Translator`.

- `en.yml` — canonical reference. **Every** UI string in the app
  lives here. When a developer adds a new user-facing string, the
  English value goes here first.
- `zh_TW.yml` — Traditional Chinese (Taiwan).

## Adding a new locale

```
cp en.yml <code>.yml         # e.g. ja.yml, zh_CN.yml
# Edit _meta.display_name and _meta.locale
# Translate every value; leave keys untouched
```

The new locale does not appear in `View → Language` by itself: add it to
the controls in `frontend/src/components/MenuBar.tsx` and
`frontend/src/components/Toolbar.tsx`, which name their languages in the code.

See [`docs/i18n.md`](../docs/i18n.md) for the full key-naming
convention, format-placeholder rules, and what's deliberately not
translated.

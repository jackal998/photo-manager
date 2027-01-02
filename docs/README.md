**Edit the source of truth, never a copy.** Each class of fact has one home. Everything else links to it instead of restating it.

| Fact class | Where it lives |
|---|---|
| Code facts (columns, settings keys, routes, decision values, scenario list) | generated tables (coming) |
| Cross-cutting behaviour rules (lock gate, Skip vs Delete, Execute scope) | [`behaviour/rules.md`](behaviour/rules.md) |
| Per-surface behaviour (what each dialog or menu shows and does) | [`features.md`](features.md) |
| The record of deleted files, for programs that read it | [`deleted-files.md`](deleted-files.md) |
| The library file, and the plan for browsing and searching | [`library/`](library/README.md) |
| Design rulings | [`design/rulings.md`](design/rulings.md) |
| History and why it changed | git, `news/`, `CHANGELOG.md` |

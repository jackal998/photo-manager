# Behaviour rules register

One authoritative statement per cross-cutting rule: what the app does, which
code decides it, and which test or scenario pins it.

- Edit a rule HERE, never a copy. A feature entry in `docs/features/<area>.md` cites
  the rule by its ID (for example `R-LOCK-1`) instead of restating it.
- `scripts/check_rules_register.py` (CI job `rules-register`) fails when a
  block is malformed, an owning symbol or pin is missing, or a cited ID does not
  resolve.
- `Status: unpinned` is visible debt, not a pass. The count prints on every CI
  run. An unpinned rule has Pins `none`; no test or scenario asserts it yet.
- Owning code is `path::symbol`, comma-separated. The symbol must occur in that file.
- Pins are comma-separated, each one of:
  - a Python test `tests/<file>.py::<Class>::<test_fn>` or `tests/<file>.py::<test_fn>`;
  - a vitest test `frontend/src/<file>.test.ts(x)::"<exact it() or test() title>"`;
  - a scenario file `qa/web/scenarios/sNN_<name>.py`;
  - or the literal `none`.
- Area codes: LOCK (lock gate), DIALOG (dialog dismissal), EXEC (Execute scope),
  SKIP (Skip now), DELETE (delete mechanics), SCAN (scan dialog), SORT (result
  sorting), LANG (language switch), LAYOUT (persisted widths and drags), LOG
  (decision log), REVIEW (deciding whole groups), SELECT (what a selection
  covers).

## LOCK

### R-LOCK-1 — A decision write or Skip now on a locked row is refused with 409

- **Rule:** A decision write (PATCH /api/decision or bulk decide), a decision for a whole group (POST /api/action/decide-group), a Skip now, an Undo of a Skip now (POST /api/restore of a locked dismissed row, #981), or an Execute (of a locked row decided Skip as well as Delete, `R-LOCK-4`) or a Prune (POST /api/prune, #983) that targets a locked row is refused with HTTP 409 code `locked_paths` and writes nothing unless it is confirmed by name. A decision write (PATCH /api/decision) names the locked rows it confirms in `confirmed_locked` (A6): a locked row in its write set that is not named answers 409 naming only those rows, so a row locked after the dialog opened is confirmed again (D7), and no boolean force is accepted for it. A8 gives the other six verbs (bulk decide, decide group, execute, remove, restore, prune) the same named contract: each names its confirmed rows in `confirmed_locked`, and no verb accepts a boolean force over HTTP. A decision write and bulk decide also accept `skip_locked`. A decision for a whole group does not: the window leaves out the locked files itself. Only a locked file whose mark or lock would change counts there, so a locked file that already is as wanted is never asked about. The window knows its locks, so for a group it opens the dialog before it sends anything; a 409 for a lock it had not read yet opens the same dialog. The web client answers that 409 by opening the lock-confirm dialog. Execute-skip joins this flow (#972). The Undo of a decision for a group (#999, A7) is one PATCH /api/decision: it holds only the rows the decision changed, each with its prior `locked` (`DecisionItem.locked`, mapped to `lock_after`), and `confirmed_locked` names only the locks that action itself created. A keeper that was already locked before the action did not change, so it is not in the Undo at all; there is no exception to R-LOCK-1 for the Undo (owner ruling D10 = (a)). A locked row not named there answers 409, the lock-confirm dialog opens with op `undo` and the toast stays up, and Cancel writes nothing. Setting a lock on an unlocked row needs no name; clearing one needs it. A prune has no exception: a locked singleton in scope is refused the same way. For a prune the dialog opens before the request, from the locked bucket of `classify_singletons`. A late 409 (for example after another tab locked a row) opens the same lock-confirm dialog (`op="prune"`, #1000), so no raw error reaches the status bar. On the always pref, Unlock & Apply re-sends at once with `confirmed_locked` naming the confirmed row only, Unlocked only prunes the unlocked rows, and Cancel writes nothing more. On the ask pref, Unlock & Apply re-opens the prune prompt with the confirmed row in its `lockedToPrune`; Unlocked only re-opens it with the unlocked rows only; nothing is written until the user confirms there, and Cancel writes nothing more. A decision write (PATCH /api/decision, bulk decide, decide group) re-checks the lock in the statement that writes each row, inside one `BEGIN IMMEDIATE` transaction (`ManifestTxn.write_decisions`): the locked set includes hidden rows, and a lock set after the screen was read is still refused. A request that names both `confirmed_locked` and `skip_locked` is refused with 422 for every verb that takes both (a decision write (A6), bulk decide). A `force_locked` sent to PATCH /api/decision is ignored (the model has no such field), so it can never write a locked row: that request is refused with 409 like an unforced one. The same holds for every other verb: a `force_locked` in the body is ignored, so a locked row is refused unless it is named (A8). The outcome writes re-check the lock the same way, inside one `BEGIN IMMEDIATE` transaction (`ManifestTxn.transition`, A4): Skip now, an Undo of a Skip now, a prune, and Execute's up-front gate. Only a lock on a row in the verb's own starting outcome counts, and a lock set after the plan is refused (409) with the row left as it was. Execute's skip batch runs after its files are deleted, so a lock set after the gate is not a 409 there: see `R-LOCK-4`.
- **Owning code:** `core/app_service/lock_gate.py::apply_gated_writes`, `core/app_service/lock_gate.py::apply_gated_transition`, `core/app_service/lock_gate.py::refuse_gated_outcome`, `infrastructure/manifest_repository.py::ManifestRepository.write_txn`, `infrastructure/manifest_repository.py::ManifestTxn.transition`, `core/app_service/review_service.py::set_decisions`, `core/app_service/action_service.py::bulk_decide`, `core/app_service/group_decision.py::decide_group`, `core/app_service/execute_service.py::remove_from_review`, `core/app_service/execute_service.py::restore_to_review`, `core/app_service/execute_service.py::execute_decisions`, `core/app_service/execute_service.py::prune_singletons`, `frontend/src/store/useAppStore.ts::lockConflict`, `frontend/src/lib/groupState.ts::lockedThatWouldChange`, `frontend/src/api/client.ts::postPrune`, `app/web/routes/review.py::patch_decision`, `app/web/routes/action.py::post_bulk_decide`, `app/web/routes/action.py::post_decide_group`, `app/web/routes/execute.py::post_execute`, `app/web/routes/execute.py::post_remove`, `app/web/routes/execute.py::post_restore`, `app/web/routes/execute.py::post_prune`
- **Pins:** `tests/test_decision_chokepoint.py::TestStalePlanCannotWriteLockedRow::test_plan_that_sees_no_locks_still_gets_409`, `tests/test_decision_chokepoint.py::TestHiddenLockedRow::test_targeted_hidden_locked_row_gets_409`, `tests/test_decision_chokepoint.py::TestBothFlagsRefused::test_route_both_flags_answer_422`, `tests/test_web_review_routes.py::TestPatchDecisionLockedRowGate::test_locked_row_without_flags_returns_409`, `tests/test_web_review_routes.py::TestPatchDecisionLockedRowGate::test_force_locked_alone_never_writes_a_locked_row`, `tests/test_web_review_routes.py::TestPatchDecisionLockedRowGate::test_row_locked_after_the_dialog_gets_a_second_409`, `tests/test_web_review_routes.py::TestPatchDecisionPerRowLock::test_locked_false_on_an_unnamed_locked_row_is_409_and_writes_nothing`, `tests/test_web_review_routes.py::TestPatchDecisionPerRowLock::test_locked_false_on_an_unlocked_row_is_a_no_op_not_a_refusal`, `tests/test_review_service.py::TestSetDecisionsLockAfter::test_lock_after_false_on_an_unnamed_locked_row_raises_and_writes_nothing`, `frontend/src/store/groupDecision.test.ts::"asks about a lock the user set afterwards; each answer does what it says"`, `frontend/src/store/groupDecision.test.ts::"from the menu asks before a locked file changes, and sends nothing yet"`, `frontend/src/store/groupDecision.test.ts::"because of a lock this window had not read yet asks the question"`, `frontend/src/store/groupDecision.test.ts::"goes only into the list it was asked in"`, `frontend/src/store/useAppStore.test.ts::"two consecutive 409s accumulate: the third PATCH names every confirmed row"`, `frontend/src/components/dialogs/LockConfirmDialog.test.tsx::"Unlock & Apply re-runs undo confirming the dialog's rows"`, `frontend/src/components/Toast.test.tsx::"waits while an undo lock dialog is open, and gets a full budget after Cancel"`, `tests/test_review_service.py::TestSetDecisionsLockedRowGate::test_row_locked_after_dialog_is_refused_and_named_alone`, `tests/test_source_probes.py::test_probe_decision_builder_must_pass_on_current_tree`, `frontend/src/store/useAppStore.test.ts::"Unlock & Apply keeps confirmed rows across a second 409, and the re-send with both rows completes"`, `tests/test_web_action_routes.py::TestBulkDecideLockedRowGate::test_locked_row_without_force_returns_409`, `tests/test_group_decision.py::test_a_locked_file_is_not_changed_without_its_name`, `tests/test_group_decision.py::test_a_locked_file_that_is_as_wanted_needs_no_confirmation`, `tests/test_web_execute_routes.py::TestPostRemove::test_locked_row_without_force_returns_409`, `tests/test_web_execute_service.py::TestRestoreToReview::test_locked_ignored_row_is_refused_and_nothing_is_written`, `tests/test_web_execute_routes.py::TestExecuteLockedGate::test_locked_skip_row_without_force_returns_409`, `tests/test_web_execute_routes.py::TestPostRestore::test_locked_ignored_row_gets_409_and_nothing_changes`, `tests/test_web_execute_service.py::TestPruneSingletonsLockGate::test_locked_singleton_refused_without_force_nothing_written`, `tests/test_web_execute_routes.py::TestPostPrune::test_locked_singleton_refused_409_nothing_written`, `frontend/src/components/dialogs/LockConfirmDialog.test.tsx::"states that the rows go back into review, unlocked, and nothing is deleted"`, `frontend/src/store/useAppStore.test.ts::"a locked row routes the Undo to lockConflict op=restore and keeps the toast"`, `frontend/src/store/useAppStore.test.ts::"a 409 sets lockConflict op=prune with the locked row and no manifest.error"`, `frontend/src/store/useAppStore.test.ts::"Unlock & Apply re-sends once naming the confirmed row in confirmed_locked"`, `tests/test_web_action_routes.py::TestBulkDecideNamedConfirmation::test_row_locked_after_the_dialog_gets_a_second_409`, `frontend/src/store/groupDecision.test.ts::"asks again with the earlier answer kept when one more file got a lock"`, `tests/test_web_execute_routes.py::TestNamedConfirmationAfterDialog::test_execute_row_locked_after_the_dialog_gets_a_second_409`, `tests/test_web_execute_routes.py::TestNamedConfirmationAfterDialog::test_remove_row_locked_after_the_dialog_gets_a_second_409`, `tests/test_web_execute_routes.py::TestNamedConfirmationAfterDialog::test_restore_row_locked_after_the_dialog_gets_a_second_409`, `tests/test_web_execute_routes.py::TestNamedConfirmationAfterDialog::test_prune_singleton_locked_after_the_dialog_gets_a_second_409`, `tests/test_source_probes.py::test_probe_no_boolean_force_on_current_tree`, `frontend/src/store/useAppStore.test.ts::"Cancel after a late 409 writes nothing more, even on the always pref"`, `frontend/src/store/useAppStore.test.ts::"on the ask pref, Unlock & Apply after a late 409 re-opens the prompt with the confirmed row and writes nothing until the user confirms"`, `tests/test_source_probes.py::test_probe_client_plain_transport_is_default_deny`, `tests/test_outcome_chokepoint.py::TestStalePlanCannotWriteLockedRow::test_skip_now_refuses_a_row_locked_after_the_plan`, `tests/test_outcome_chokepoint.py::TestStalePlanCannotWriteLockedRow::test_restore_refuses_a_dismissed_row_locked_after_the_plan`, `tests/test_outcome_chokepoint.py::TestStalePlanCannotWriteLockedRow::test_prune_refuses_a_singleton_locked_after_the_plan`, `tests/test_outcome_chokepoint.py::TestGuardedOutcomeSql::test_guarded_update_leaves_a_locked_row_untouched_when_not_confirmed`, `tests/test_outcome_chokepoint.py::TestTxnMarkerAndTransition::test_open_txn_marker_is_cleared_after_an_exception`, `tests/test_outcome_chokepoint.py::TestTxnMarkerAndTransition::test_transition_from_ignored_does_not_refuse_a_locked_row_in_review`, `qa/web/scenarios/s32_lock_confirm_bulk_regex.py`
- **Status:** pinned

### R-LOCK-2 — Force-locked re-send of a decision write or Execute unlocks its rows

- **Rule:** Re-sending a refused decision write (bulk decide), an Execute, a Prune (POST /api/prune, #983), or an Undo of a Skip now (POST /api/restore, #981) with the locked rows it confirms named in `confirmed_locked` applies it to them and clears each row's lock in the same write as its decision or outcome; a row whose Execute action does not apply keeps its lock. A prune's force path ignores each locked singleton and clears its lock in the same write, and a failed write keeps every lock. A restore clears the lock of a row it confirms in the same transaction as it returns the row to review; the only restored rows that end locked are those named in `relock` (`R-SKIP-1`). A decision for a whole group (POST /api/action/decide-group) follows it too: a named locked file gets the mark and loses its lock in the same write. Bulk decide (A3, A8) confirms the locked rows it names in `confirmed_locked` and clears each one's lock in the same statement that writes its decision. PATCH /api/decision has no boolean force (A6): a re-send names the rows it confirms in `confirmed_locked`, only the named locked rows are written, and each is unlocked in the same statement that writes its decision. A locked row in the write set that is not named is refused with 409 naming only those rows, and nothing is written, not even the named rows. A re-send names every row confirmed so far plus the newly locked ones, so the dialog accumulates confirmed rows across rounds (H1). Every verb now names its confirmed rows in `confirmed_locked` (A8), so no verb takes a boolean force over HTTP. A locked row in the write set that is not named answers 409 naming only those rows, so a row locked after the dialog opened is confirmed again (D7).
- **Owning code:** `core/app_service/lock_gate.py::plan_locked_write`, `infrastructure/manifest_repository.py::ManifestTxn.write_decisions`, `core/app_service/review_service.py::set_decisions`, `core/app_service/action_service.py::bulk_decide`, `core/app_service/execute_service.py::execute_decisions`, `core/app_service/execute_service.py::restore_to_review`, `core/app_service/execute_service.py::prune_singletons`, `infrastructure/manifest_repository.py::ManifestTxn.transition`, `core/app_service/lock_gate.py::apply_gated_transition`
- **Pins:** `tests/test_web_review_routes.py::TestPatchDecisionLockedRowGate::test_confirmed_locked_applies_decision_and_unlocks`, `tests/test_web_review_routes.py::TestPatchDecisionLockedRowGate::test_two_locked_rows_both_named_are_written_and_unlocked`, `tests/test_web_action_routes.py::TestBulkDecideLockedRowGate::test_locked_row_named_in_confirmed_locked_applies_decision`, `tests/test_group_decision.py::test_a_named_locked_file_is_changed_and_unlocked`, `qa/web/scenarios/s36_lock_confirm_destructive_execute.py`, `tests/test_web_execute_routes.py::TestExecuteLockedGate::test_named_lock_unlocks_and_deletes`, `tests/test_web_execute_routes.py::TestPostRestore::test_named_lock_unlocks_and_restores`, `tests/test_web_execute_routes.py::TestPostPrune::test_named_lock_prunes_and_unlocks_locked_singleton`, `tests/test_web_execute_service.py::TestPruneSingletonsLockGate::test_named_lock_prunes_and_unlocks_in_same_write`, `tests/test_web_execute_service.py::TestPruneSingletonsLockGate::test_failed_write_keeps_lock`, `tests/test_web_execute_service.py::TestRestoreToReview::test_named_lock_unlocks_and_restores_in_one_write`, `tests/test_web_execute_service.py::TestLockedRowUnlockOnlyWhenApplied::test_locked_delete_whose_delete_fails_keeps_lock`, `tests/test_web_execute_service.py::TestLockedRowUnlockOnlyWhenApplied::test_locked_delete_of_missing_file_keeps_lock`, `tests/test_web_execute_service.py::TestLockedRowUnlockOnlyWhenApplied::test_locked_skip_whose_outcome_write_fails_keeps_lock`, `tests/test_decision_chokepoint.py::TestHiddenLockedRow::test_confirmed_hidden_locked_row_is_unlocked`
- **Status:** pinned

### R-LOCK-3 — The lock toggle shows the padlock in warm ink when locked and muted ink when unlocked

- **Rule:** The lock toggle draws its padlock in the warm accent colour when the row is locked and in the muted ink colour when the row is unlocked.
- **Owning code:** `frontend/src/components/result/LockToggle.tsx::LockToggle`
- **Pins:** `qa/web/scenarios/s74_daylight_theme.py`, `frontend/src/components/result/LockToggle.test.tsx::"renders the unlocked padlock in ink-muted, not the hairline"`, `frontend/src/components/result/LockToggle.test.tsx::"renders the warm accent when locked"`
- **Status:** pinned

### R-LOCK-4 — An Execute that would delete or skip a locked row is refused with 409

- **Rule:** An Execute whose scope includes a locked row decided `delete` or `ignore` (Skip) answers HTTP 409 code `locked_paths` and writes nothing unless each such locked row is named in `confirmed_locked` (A8); a named row is deleted or set to outcome `ignored`, and its lock is cleared in that same write. A locked row whose action does not apply keeps its lock and stays in review. A row locked after the request was read and before the gate is refused by the gate's own transaction, before any file is touched, with 409 `locked_paths`. A row decided Skip that is locked after the gate, while the deletes run, is left alone when it is not named: the skip batch is one transaction and writes nothing, so that row keeps its lock and stays in review, and every Skip row of the batch is reported in `failed` as `outcome write failed: …` (HTTP 200, not 409, because the deletes that ran before it cannot be undone); when it is named, the skip batch confirms it, sets it to outcome `ignored` and clears its lock. A row decided Delete is re-checked right before its file call (A9, owner ruling D6), on the same connection that writes its outcome, with a plain read and no `BEGIN IMMEDIATE`. A row locked after the gate and not named there, or whose outcome is no longer '' (dismissed or handled meanwhile), or that is no longer decided `delete` ([#1028](https://github.com/jackal998/photo-manager/issues/1028)), is not deleted: it keeps its lock, its outcome and its decision, stays in review, and is listed in the result's `failed` list with a reason (`locked after the gate: not deleted, lock kept`, `dismissed or handled after the gate: not deleted`, or `no longer marked delete: not deleted`). The other rows of the same Execute are still deleted and recorded. A row locked before the gate and named in `confirmed_locked` is deleted as before. For a row decided Delete, naming it confirms only the lock it had at the gate: a named row that was unlocked there and is locked afterwards is not deleted and keeps the new lock ([#1026](https://github.com/jackal998/photo-manager/issues/1026)). Accepted residual window: a lock set after that re-check, while the file call runs, is not seen; `record_deleted` then clears it, because the file is already gone. The register accepts that window and does not claim to close it. A locked row outside the allowed roots is not offered for unlock: it is filtered out before the gate, is not listed in `locked_paths`, and keeps its lock. An Execute whose scope leaves the locked rows out executes the unlocked rows and leaves the locked rows in review, still locked.
- **Owning code:** `core/app_service/execute_service.py::execute_decisions`, `core/app_service/execute_service.py::_gate_execute`, `core/app_service/execute_service.py::_recheck_reason`, `core/app_service/lock_gate.py::refuse_gated_outcome`, `infrastructure/manifest_repository.py::ManifestTxn.transition`
- **Pins:** `tests/test_outcome_chokepoint.py::TestExecuteRowRecheck::test_row_locked_after_the_gate_is_not_deleted_and_keeps_its_lock`, `tests/test_outcome_chokepoint.py::TestExecuteRowRecheck::test_row_dismissed_after_the_gate_is_not_deleted`, `tests/test_outcome_chokepoint.py::TestExecuteRowRecheck::test_row_handled_elsewhere_after_the_gate_is_not_deleted`, `tests/test_outcome_chokepoint.py::TestExecuteRowRecheck::test_row_no_longer_marked_delete_is_not_deleted`, `tests/test_outcome_chokepoint.py::TestExecuteRowRecheck::test_row_named_but_unlocked_at_the_gate_then_locked_is_not_deleted`, `tests/test_outcome_chokepoint.py::TestExecuteRowRecheck::test_row_locked_before_and_named_is_still_deleted`, `tests/test_web_execute_routes.py::TestExecuteLockedGate::test_locked_delete_row_without_force_returns_409`, `tests/test_outcome_chokepoint.py::TestStalePlanCannotWriteLockedRow::test_execute_gate_refuses_a_delete_row_the_plan_saw_as_unlocked`, `tests/test_outcome_chokepoint.py::TestStalePlanCannotWriteLockedRow::test_execute_skip_batch_leaves_a_row_locked_after_the_gate`, `tests/test_web_execute_routes.py::TestExecuteLockedGate::test_locked_skip_row_without_force_returns_409`, `tests/test_web_execute_service.py::TestExecuteDecisions::test_locked_rows_raise_without_force`, `tests/test_web_execute_service.py::TestExecuteLockedSkipRows::test_locked_skip_row_raises_without_force`, `tests/test_web_execute_service.py::TestExecuteLockedSkipRows::test_named_lock_skip_row_unlocks_and_finalises_ignored`, `tests/test_web_execute_service.py::TestExecuteLockedSkipRows::test_locked_skip_row_left_out_of_scope_is_not_finalised`, `tests/test_web_execute_service.py::TestLockedRowUnlockOnlyWhenApplied::test_locked_delete_outside_roots_is_not_gated_and_keeps_lock`, `tests/test_web_execute_service.py::TestLockedRowUnlockOnlyWhenApplied::test_locked_skip_outside_roots_is_not_gated_and_keeps_lock`, `qa/web/scenarios/s34_lock_confirm_at_execute.py`
- **Status:** pinned

### R-LOCK-5 — Skip now with confirmed_locked unlocks the named rows and removes them

- **Rule:** Skip now with the locked rows named in `confirmed_locked` (A8) accepts only the rows inside the allowed roots and only rows still in review; a locked row outside them is not accepted and keeps its lock, and a locked row already dismissed or deleted is left as it is with its lock (no 409). Each accepted locked row is unlocked in the same write that sets it outcome `ignored`, so a row whose write fails keeps its lock.
- **Owning code:** `core/app_service/execute_service.py::remove_from_review`, `infrastructure/manifest_repository.py::ManifestTxn.transition`
- **Pins:** `tests/test_web_execute_service.py::TestRemoveFromReviewLockedRows::test_locked_out_of_root_row_keeps_lock_under_force`, `tests/test_web_execute_service.py::TestRemoveFromReviewLockedRows::test_locked_in_root_row_is_ignored_and_unlocked_under_force`, `tests/test_web_execute_service.py::TestRemoveFromReviewLockedRows::test_failed_ignore_write_keeps_locked_row_locked`, `tests/test_outcome_chokepoint.py::TestStalePlanCannotWriteLockedRow::test_skip_now_refuses_a_row_locked_after_the_plan`, `tests/test_web_execute_service.py::TestRemoveFromReview::test_locked_dismissed_row_keeps_its_lock_under_force`, `tests/test_web_execute_service.py::TestExecuteRecycleLockedRow::test_recycle_success_clears_lock_with_deleted_outcome`
- **Status:** pinned

### R-LOCK-6 — A manifest open never dismisses a row of a group that holds a lock

- **Rule:** The skip-directory reconcile on a manifest load leaves every group that contains a locked row untouched, so no row of such a group is dismissed and a locked row stays in review, locked and visible. The load logs how many skip-directory rows it left in place. The dismissal write re-checks the lock at group level inside the statement, so a lock set on any partner after the candidate read also blocks it. No user action sits behind this write, so it must never clear a lock or hide a locked row (#982). **Side-effect change (A3, BE-20):** a decision write (PATCH /api/decision) no longer runs this reconcile, because it no longer loads the manifest. The reconcile still runs on every manifest open (GET /api/manifest) and on the reloads after Execute, Skip now, prune and restore. The decision write itself still auto-migrates the manifest before it writes (`ManifestRepository.write_txn` runs `ensure_schema`).
- **Owning code:** `infrastructure/manifest_repository.py::ManifestRepository.reconcile_skip_directory_rows`, `infrastructure/manifest_repository.py::ManifestRepository._dismiss_skipped_rows`
- **Pins:** `tests/test_manifest_skip_reconcile.py::TestSkipDirectoryReconcile::test_locked_skip_row_keeps_its_unlocked_group_partner_visible`, `tests/test_manifest_skip_reconcile.py::TestSkipDirectoryReconcile::test_locked_non_skip_partner_keeps_skip_row_visible`, `tests/test_manifest_skip_reconcile.py::TestSkipDirectoryReconcile::test_group_without_a_locked_row_is_dismissed_as_before`, `tests/test_manifest_skip_reconcile.py::TestSkipDirectoryReconcile::test_locked_row_under_skip_directory_stays_in_review_and_locked`, `tests/test_manifest_skip_reconcile.py::TestSkipDirectoryReconcile::test_reconcile_reports_how_many_locked_rows_it_left`, `tests/test_manifest_skip_reconcile.py::TestSkipDirectoryReconcile::test_lock_on_the_partner_after_the_candidate_read_blocks_the_dismiss`, `tests/test_manifest_skip_reconcile.py::TestSkipDirectoryReconcile::test_lock_set_after_the_candidate_read_is_not_dismissed`
- **Status:** pinned

### R-LOCK-7 — The toolbar bulk verbs and the group header's Keep best · delete rest leave locked rows out, with no 409 and no lock-confirm dialog

- **Rule:** A deliberate exception to `R-LOCK-1` (owner decision 2026-10-16: these verbs never act on a locked row, so there is nothing to confirm). Two entry points on the review screen leave locked rows out of their write, raise no 409 and open no lock-confirm dialog: (a) the toolbar's counted bulk verbs **Keep**, **Delete** and **Skip** (the "Set N selected:" group): the browser drops every locked row from the selection before it sends `PATCH /api/decision`, so the request carries no locked path and `confirmed_locked` is empty, and only the selected rows the toolbar filter shows and that are unlocked are written; (b) the group header's **Keep best · delete rest** button: the window leaves the locked rows that would change out of the marks and locks it sends, so the write holds only unlocked rows of that group. In both, each locked row keeps its decision and its lock. The toolbar verbs report the skipped count in their undo toast, including when every selected row is locked. Keep best reports the skipped count in its undo toast; when every row it would write is locked, no mark changes and the group still becomes handled (`R-REVIEW-1`). Not part of this exception; these stay under `R-LOCK-1`: every other decision write, including the right-click **Keep** / **Delete** on a multi-selection (`frontend/src/components/ContextMenu.tsx::handleSetKeep`, `handleSetDelete`) and the **K** / **D** shortcuts on a multi-selection (`frontend/src/hooks/useDecisionShortcuts.ts`); the right-click **Apply best-copy decisions to this group** item (a locked row in its write still gets 409 and the lock-confirm dialog); and the Set Action dialog's bulk apply. The group's **Keep all** / **Done, as marked** button changes no mark, so it has nothing to ask about. One gap in both: a row locked by another surface between the browser's read and the request is not filtered, so the server answers 409 and the lock-confirm dialog opens (the stale-lock path).
- **Owning code:** `frontend/src/store/useAppStore.ts::applyBulkDecision`, `frontend/src/store/groupDecision.ts::createGroupDecisionActions`, `frontend/src/lib/groupState.ts::withoutLocked`, `frontend/src/components/ResultTree.tsx::ResultTree`
- **Pins:** `frontend/src/store/useAppStore.test.ts::"writes only the UNLOCKED rows and never sends the locked one"`, `frontend/src/store/useAppStore.test.ts::"leaves the locked row's decision untouched and reports it in the toast"`, `frontend/src/store/groupDecision.test.ts::"from the header leaves a locked file alone, asks nothing and counts it"`, `qa/web/scenarios/s75_keep_best_button.py`
- **Status:** pinned

## DIALOG

### R-DIALOG-1 — The Action and Execute dialogs do not close on an outside interaction

- **Rule:** The Action and Execute review dialogs stay open when an interaction lands outside them, including the focus return from a lock-confirm dialog that closes on top of them.
- **Owning code:** `frontend/src/components/action/ActionDialog.tsx::ActionDialog`, `frontend/src/components/execute/ExecuteDialog.tsx::ExecuteDialog`
- **Pins:** `qa/web/scenarios/s32_lock_confirm_bulk_regex.py`, `qa/web/scenarios/s34_lock_confirm_at_execute.py`, `frontend/src/components/action/ActionDialog.test.tsx::"an outside pointer-down on the overlay leaves the dialog open"`, `frontend/src/components/execute/ExecuteDialog.test.tsx::"an outside pointer-down on the overlay leaves the dialog open"`
- **Status:** pinned

## EXEC

### R-EXEC-1 — Execute selected commits only the highlighted rows the filter still shows

- **Rule:** Execute selected commits only the highlighted rows that the active filter still shows, and its button is disabled when the filter hides every highlighted row.
- **Owning code:** `frontend/src/components/execute/ExecuteDialog.tsx::visibleSelectedPaths`
- **Pins:** `qa/web/scenarios/s60_execute_filter_by_action_type.py`
- **Status:** pinned

### R-EXEC-2 — Execute skips a row whose group has fewer than two in-review members

- **Rule:** Execute commits only rows whose group still has at least two in-review members, so a lone kept row keeps its pending decision.
- **Owning code:** `core/app_service/execute_service.py::_load_decided_rows`
- **Pins:** `tests/test_web_execute_service.py::TestExecuteDecisions::test_unscoped_execute_skips_actioned_singleton_hidden_from_review`
- **Status:** pinned

### R-EXEC-3 — Execute deletes nothing when the list file is not the list on the screen

- **Rule:** Execute sends the number of the list the window shows (groups, files, marks, locks, handled). When the list file gives another number, the server changes nothing and answers 409 `list_changed`; the window then shows the list as it is now and says that nothing was deleted. A locked row that has to be confirmed is asked about first (`R-LOCK-4`). A row that changes after this check is caught by the re-check just before its file call (`R-LOCK-4`).
- **Owning code:** `core/app_service/execute_service.py::execute_decisions`, `core/app_service/review_service.py::saved_list_state`, `frontend/src/store/useAppStore.ts::executeDecisions`
- **Pins:** `tests/test_web_execute_routes.py::TestExecuteShownList::test_a_mark_another_window_made_stops_the_run`, `frontend/src/store/listWrites.test.ts::"deletes nothing when the file holds another mark than the window shows"`, `qa/web/scenarios/s83_decide_groups.py`
- **Status:** pinned

### R-EXEC-4 — Execute Action (only selected) keeps to the files it was opened with

- **Rule:** Execute Action (only selected) takes the files of the selected rows' whole groups when it opens and keeps to them until it closes, whatever numbers the groups have by then. A file that leaves the list drops out. When none is left, or none was in the list, the dialog says so and both Execute buttons are disabled. It never falls back to the whole list.
- **Owning code:** `frontend/src/store/useAppStore.ts::openExecuteDialog`, `frontend/src/components/execute/ExecuteDialog.tsx::scopedGroups`
- **Pins:** `frontend/src/App.renumbered.test.tsx::"offers nothing more once its files are gone, although another group has their number"`, `frontend/src/App.renumbered.test.tsx::"keeps to its files when the list is read again because it had changed"`, `frontend/src/App.renumbered.test.tsx::"does not offer the whole list when no selected file is in it"`, `qa/web/scenarios/s44_execute_selected_only.py`
- **Status:** pinned

## SKIP

### R-SKIP-1 — Skip now on unlocked rows sets them ignored at once and its undo restores them

- **Rule:** Skip now on rows that include no locked row sets their outcome to `ignored` in one request with no confirmation dialog, deletes no file, and raises an undo toast that restores them to review. A Skip now sent again from the lock-confirm dialog raises the same toast ([#1004](https://github.com/jackal998/photo-manager/issues/1004)), and its Undo brings the rows back as they were: `relock` on POST /api/restore names the rows the skip unlocked, and each one it restores is locked again in the same write ([#1007](https://github.com/jackal998/photo-manager/issues/1007), owner rulings D5 = (a) and D11). Skip now acts only on rows still in review (outcome `''`) at write time: a row already `deleted` or `ignored` is left exactly as it is (same outcome, `executed`, and lock), is not counted in the response, and raises no 409 even when locked. The response counts only the rows actually written.
- **Owning code:** `core/app_service/execute_service.py::remove_from_review`, `core/app_service/execute_service.py::restore_to_review`, `infrastructure/manifest_repository.py::ManifestTxn.transition`, `frontend/src/store/useAppStore.ts::removeFromList`
- **Pins:** `tests/test_web_execute_service.py::TestRemoveFromReview::test_removes_sets_ignored_outcome`, `tests/test_web_execute_service.py::TestRemoveFromReview::test_deleted_row_is_left_as_it_is`, `tests/test_web_execute_service.py::TestRemoveFromReview::test_mixed_batch_writes_only_the_in_review_row`, `tests/test_web_execute_routes.py::TestPostRemove::test_skip_now_reports_and_writes_only_the_in_review_rows`, `tests/test_web_execute_service.py::TestRestoreToReview::test_undoes_a_skip_and_the_rows_come_back_as_they_were`, `tests/test_web_execute_service.py::TestRestoreToReview::test_undo_of_a_forced_skip_brings_the_lock_back`, `tests/test_web_execute_service.py::TestRestoreToReview::test_relock_never_touches_a_row_it_does_not_restore`, `tests/test_web_execute_routes.py::TestPostRestore::test_undo_of_a_forced_skip_relocks_the_row`, `frontend/src/store/useAppStore.test.ts::"Undo sends the rows that were locked, and only those, to be locked again"`, `tests/test_outcome_chokepoint.py::TestBE16OutcomeVerbsWriteNoAuditCsv::test_skip_now_writes_no_delete_csv`, `tests/test_outcome_chokepoint.py::TestBE16OutcomeVerbsWriteNoAuditCsv::test_restore_writes_no_delete_csv`, `qa/web/scenarios/s20_multi_remove_from_list.py`
- **Status:** pinned

## DELETE

### R-DELETE-1 — Executing a delete sends each file to the Recycle Bin by default

- **Rule:** Executing a delete through `execute_decisions` sends each file to the operating system Recycle Bin via send2trash by default, rather than unlinking it.
- **Owning code:** `infrastructure/delete_service.py::delete_to_recycle`, `core/app_service/execute_service.py::execute_decisions`, `infrastructure/manifest_repository.py::ManifestTxn.record_deleted`, `app/web/models.py::ExecuteRequest`, `frontend/src/store/useAppStore.ts::executeDecisions`
- **Pins:** `tests/test_web_execute_service.py::TestExecuteRecycleDefault::test_default_sends_delete_to_recycle_not_unlink`, `tests/test_web_execute_routes.py::TestExecuteRecycleDefault::test_body_without_recycle_key_recycles_each_file`, `tests/test_outcome_chokepoint.py::TestBE15FileDeletedButOutcomeWriteFails::test_deleted_file_with_failed_outcome_write_is_success_and_db_write_failed`, `tests/test_outcome_chokepoint.py::TestRecordDeleted::test_record_deleted_marks_the_row_deleted_and_clears_its_lock`, `frontend/src/store/useAppStore.test.ts::"executeDecisions sends recycle: true by default"`
- **Status:** pinned

## SCAN

### R-SCAN-1 — A new scan source row includes subfolders by default

- **Rule:** A new scan source row has its recursive box ticked, so the scan includes subfolders unless the user unticks it.
- **Owning code:** `frontend/src/components/ScanDialog.tsx::blankSource`
- **Pins:** `qa/web/scenarios/s02_empty_folder.py`
- **Status:** pinned

### R-SCAN-2 — A scan that finds no media files keeps the scan dialog open with a message

- **Rule:** A scan that finds no media files shows the no-files message inside the still-open scan dialog with Start Scan enabled, and loads no manifest.
- **Owning code:** `frontend/src/components/ScanDialog.tsx::ScanDialog`
- **Pins:** `qa/web/scenarios/s02_empty_folder.py`
- **Status:** pinned

### R-SCAN-3 — Start Scan saves the source list and output path for the next opening

- **Rule:** Starting a scan saves the source list and the output path to the settings keys `sources.list` and `sources.output`, and reopening the scan dialog reloads them.
- **Owning code:** `frontend/src/components/ScanDialog.tsx::ScanDialog`, `app/web/routes/settings.py::patch_settings`
- **Pins:** `qa/web/scenarios/s23b_verify_settings.py`
- **Status:** pinned

### R-SCAN-4 — Auto-select stamps a keeper only in a group at or above the confirm threshold and never locks it

- **Rule:** Auto-select stamps the top-scored row of a duplicate group as KEEP only when every row of that group is at or above the confirm threshold (`high` by default). A group with a row below the threshold gets no stamp and is shown under the Needs your look filter. The stamp never sets a lock.
- **Owning code:** `core/services/auto_select.py::plan_auto_select`, `scanner/manifest.py::write_manifest`
- **Pins:** `tests/test_auto_select.py::TestConfidenceThreshold::test_plan_auto_select_auto_stamps_no_keeper_in_a_below_threshold_group`, `tests/test_scan_runner.py::TestAutoSelectPipeline::test_auto_select_enabled_stamps_keeper_without_lock`, `qa/web/scenarios/s80_needs_your_look.py`
- **Status:** pinned

### R-SCAN-5 — Aggressive auto-select never marks a row below the confirm threshold for delete

- **Rule:** The aggressive auto-select delete set excludes every row below the confirm threshold, so a REVIEW near-duplicate (same pHash, pixels differ) is never deleted as a copy at `high`. At `medium` with the people-and-pets rule off, the set is the #517 set unchanged; with it on (`R-SCAN-7`), only EXACT rows are eligible.
- **Owning code:** `core/services/auto_select.py::non_keepers_for_aggressive_delete`
- **Pins:** `tests/test_auto_select.py::TestConfidenceThreshold::test_review_high_not_delete_eligible_when_threshold_high`, `tests/test_auto_select.py::TestConfidenceThreshold::test_review_high_delete_eligible_when_threshold_medium`, `qa/web/scenarios/s80_needs_your_look.py`
- **Status:** pinned

### R-SCAN-6 — With the exact-copies rule off, aggressive auto-select marks no EXACT row for delete

- **Rule:** The exact-copies rule (B3, default on) covers byte copies and files with the same picture data (`R-SCAN-15`). Off leaves them undecided; the keeper stamp is unchanged.
- **Owning code:** `core/services/auto_select.py::non_keepers_for_aggressive_delete`, `core/services/auto_select_rules.py::RuleToggles`
- **Pins:** `tests/test_auto_select.py::TestRuleToggles::test_b3_off_spares_exact_rows`, `tests/test_scan_runner.py::TestAutoSelectPipeline::test_rules_b3_off_writes_no_delete_for_byte_copies`, `qa/web/scenarios/s81_rule_toggles.py`
- **Status:** pinned

### R-SCAN-7 — With the people-and-pets rule on, aggressive auto-select marks only EXACT rows for delete, at either threshold

- **Rule:** Default on. A rule can veto a delete the threshold admits; it never admits a row below the threshold. The one exception is a Live-video follower added by B6 ([R-SCAN-12](#r-scan-12--with-the-live-photo-rule-on-aggressive-auto-select-marks-a-live-video-for-delete-when-its-photo-is-marked)): it is a non-EXACT video, and it joins the delete set after this rule's check.
- **Owning code:** `core/services/auto_select.py::non_keepers_for_aggressive_delete`
- **Pins:** `tests/test_auto_select.py::TestRuleToggles::test_b8_on_excludes_review_at_medium`, `tests/test_auto_select.py::TestRuleToggles::test_b8_on_changes_nothing_at_high`, `qa/web/scenarios/s81_rule_toggles.py`
- **Status:** pinned

### R-SCAN-8 — With the RAW + JPEG rule on, the best non-RAW row of a RAW-kept group is never marked for delete

- **Rule:** Default on. The rule protects the row that would have been keeper among the non-RAW members of a group whose keeper is a RAW. Off drops that protection, so a displaced lossy row can become delete-eligible.
- **Owning code:** `core/services/auto_select.py::_raw_displaced_keepers`
- **Pins:** `tests/test_auto_select.py::TestRuleToggles::test_b4_off_drops_raw_displaced_protection`, `tests/test_auto_select.py::TestNonKeepersForAggressiveDelete::test_raw_keeper_does_not_demote_the_best_lossy_copy`
- **Status:** pinned

### R-SCAN-9 — With the burst rule off, a same-moment burst keeps its classifier verdicts; groups are unchanged

- **Rule:** Default on, which stacks same-moment bursts. Off leaves burst frames with their classifier verdicts and leaves the group ids unchanged. Takes effect at the next scan.
- **Owning code:** `scanner/dedup.py::classify`
- **Pins:** `tests/test_dedup_rule_toggles.py::TestBurstRule::test_burst_off_keeps_classifier_verdicts`, `tests/test_dedup_rule_toggles.py::TestBurstRule::test_burst_off_leaves_group_ids_unchanged`
- **Status:** pinned

### R-SCAN-10 — With the screenshot rule off, a match between two PNGs is not capped at low confidence; shot time is never read

- **Rule:** With the screenshot rule (B7; on in v1, off by default since GROUPING 16) turned off, a match between two PNGs is judged like a photo. Shot time is not read (GROUPING 14: a grouping verdict is decided on content). With the rule on, a pair of PNGs whose pixels are not identical is capped at low too; a pixel-identical pair is `EXACT` (GROUPING 12). Takes effect at the next scan.
- **Owning code:** `scanner/dedup.py::_demotion_note`
- **Pins:** `tests/test_dedup_rule_toggles.py::TestScreenshotRule::test_screenshot_demotion_off_near_dup_png_is_high`, `tests/test_dedup_rule_toggles.py::TestScreenshotRule::test_screenshot_off_near_pngs_group_whatever_the_shot_times`
- **Status:** pinned

### R-SCAN-11 — A stored rule value resolves per rule to its default when unreadable; the API refuses unknown ids and non-boolean values with 422

- **Rule:** `scan.auto_select.rules` resolves per rule id: an unreadable or non-boolean value takes that rule's default, and unknown ids are ignored. The settings PATCH and the scan POST refuse unknown ids and non-boolean values with 422, and nothing is written.
- **Owning code:** `core/services/auto_select_rules.py::resolve_rule_toggles`, `app/web/routes/settings.py::patch_settings`, `app/web/models.py::WebScanRequest`
- **Pins:** `tests/test_auto_select_rules.py::test_resolve_ignores_unknown_and_non_bool`, `tests/test_web_settings_routes.py::TestPatchSettings::test_auto_select_rules_patch_rejects_junk_and_writes_nothing`, `tests/test_web_scan_routes.py::TestRuleTogglesResolution::test_unknown_rule_id_is_422`
- **Status:** pinned

### R-SCAN-12 — With the Live-photo rule on, aggressive auto-select marks a Live video for delete when its photo is marked

- **Rule:** Default on (B6). A Live video follows its photo when every qualifying still (same group, folder and ContentIdentifier; file names are not read) is in the delete set. The video must not be a keeper, nor already in the set, and an EXACT video needs B3 on. A follower is withheld when it would leave its capture with no kept motion clip. With the rule off, the delete set is R-SCAN-5 to R-SCAN-11 alone.
- **Owning code:** `core/services/live_photo.py::live_photo_stills`, `core/services/auto_select.py::_live_video_followers`, `core/services/auto_select.py::_keep_one_motion_clip`
- **Pins:** `tests/test_auto_select.py::TestLiveVideoRule::test_b6_video_follows_deleted_photo`, `tests/test_auto_select.py::TestLiveVideoRule::test_b6_renamed_video_follows_its_still`, `tests/test_auto_select.py::TestLiveVideoRule::test_decision3_video_spared_when_one_still_is_kept`, `tests/test_auto_select.py::TestLiveVideoRule::test_decision2_motion_guard_keeps_last_clip`, `tests/test_auto_select.py::TestLiveVideoRule::test_decision1_exact_video_spared_when_b3_off`, `tests/test_auto_select.py::TestLiveVideoRule::test_b6_never_deletes_a_keeper_video`, `tests/test_auto_select.py::TestLiveVideoRule::test_b6_off_is_today`
- **Status:** pinned

### R-SCAN-13 — A burst joins groups by camera and time, never makes a file a delete candidate, and is off in content mode

- **Rule:** With `scan.burst_grouping` at `camera_run` (the default), stills of one camera make and model with gaps of at most 2 s share one group. A still without a camera model or a date is never a frame. A frame joined only by the burst stays undecided. The best-scoring row of every picture in a burst group is never in the delete set, and scores compare sizes only among the copies of one picture. A burst merges content groups and never splits one. A Live clip brought in with its still counts as in any other group (Live bonus in the score, R-SCAN-12). At `content`, groups are formed on content alone. Takes effect at the next scan.
- **Owning code:** `scanner/dedup.py::_burst_edges`, `scanner/dedup.py::_join_shots`, `scanner/scoring.py::score_group`, `core/services/auto_select.py::_protected_rows`, `core/services/burst_grouping.py::resolve_burst_grouping`
- **Pins:** `tests/test_burst_grouping.py::TestWhichShotsJoin::test_one_camera_two_seconds_apart_is_one_group`, `tests/test_burst_grouping.py::TestWhichShotsJoin::test_not_a_burst`, `tests/test_burst_grouping.py::TestContentMode::test_different_pictures_of_one_burst_stay_apart`, `tests/test_burst_grouping.py::TestDeletesInsideABurst::test_best_copy_of_every_picture_is_protected`, `tests/test_burst_grouping.py::TestDeletesInsideABurst::test_the_mode_adds_no_delete`, `tests/test_burst_grouping.py::TestThroughTheScan::test_keep_best_never_trades_the_full_size_photo_for_a_small_copy`, `tests/test_burst_grouping.py::TestWhichShotsJoin::test_a_burst_never_splits_a_content_group`
- **Status:** pinned

### R-SCAN-14 — Aggressive auto-select marks the scan's original only when the kept file is the very same picture

- **Rule:** The scan names one file of a picture its original (no duplicate action), and the score may keep a copy of it. The original is marked for delete only when a kept file of its group has the same bytes, or differs in nothing but known metadata (edits stored as metadata count as a difference), has the same known capture time, and the original is at most 4 KB larger. Anything unknown keeps it. It is judged as an `EXACT` row, so B3 off spares it. A group that needs a look keeps its original, and a Live video beside its photo is left to B6.
- **Owning code:** `core/services/auto_select.py::identical_to_keeper`, `scanner/picture_digest.py::picture_digest`
- **Pins:** `tests/test_auto_select.py::TestIdenticalToKeeper::test_any_doubt_keeps_it`, `tests/test_auto_select.py::TestIdenticalToKeeper::test_it_must_match_the_file_that_stays`, `tests/test_picture_digest.py::TestPngAndWebp::test_one_changed_pixel_is_another_picture`, `tests/test_picture_digest.py::TestRaw::test_everything_else_counts`, `tests/test_scan_runner.py::TestAutoSelectPipeline::test_the_original_goes_only_for_a_kept_copy_with_its_very_pixels`, `qa/web/scenarios/s57_scan_auto_select_aggressive.py`
- **Status:** pinned

### R-SCAN-15 — Aggressive auto-select marks a file only when a file with the same picture data stays

- **Rule:** The scan calls a file an `EXACT` copy after comparing small grey pictures and mean colours. That is enough to group, not to delete: two colourings of one photo pass, and so does a file saved again at a lower quality. Before auto-select marks an `EXACT` row, a file that stays in its group must have the same bytes, or the same fingerprint of everything but metadata (`R-SCAN-14`; for MP4 and MOV everything but dates, names, places and free space, with the positions of the data checked), hold every date and every place that the row holds (`scanner/facts.py` reads them from EXIF, XMP, IPTC, PNG text and the notes of a video and compares the values: another time zone and coordinates rounded by up to 50 m are the same, a place emptied to 0, 0 is none. A field counts when its name speaks of a date or a place, except when a file was last changed or imported; a value it cannot read must be written alike, and a block it cannot read, or a second EXIF block, leaves no proof; the XMP text of a photo inside a video is read the same way; a row whose metadata could not be read needs the same bytes), name the same time (for videos the notes decide, because their header is rewritten on export), and be at most 4 KB smaller. Otherwise the row gets `match_confidence` low: it is never marked, and its group needs a look. The kept file still gets its keeper stamp, so the review shows which of the two is the better one, unless the kept file is the doubted one. The one exception is the user's own choice to let similar photos be marked (B8 off with the threshold at Medium). A kept `EXACT` file that differs from its original is doubted the same way. A Live video follows its photo (`R-SCAN-12`) only when the same clip stays. The check reads no file again. One file reached by two paths (overlapping sources, a drive and its network path, two shares of one server, a junction) is one row, so it is never its own copy: equal bytes, file number and moment of creation. So are the several names of one file (hard links): as rows of their own, all of them could be marked, and removing one frees no space.
- **Owning code:** `core/services/auto_select.py::doubt_unproven_copies`, `core/services/auto_select.py::_same_picture`, `scanner/movie_digest.py::MovieDigest`, `scanner/facts.py::held_by`, `scanner/repeats.py::without_repeats`
- **Pins:** `tests/test_facts.py::test_something_is_lost`, `tests/test_facts.py::TestVideo::test_something_is_lost`, `tests/test_repeats.py::test_what_the_system_says_decides`, `tests/test_repeats.py::test_two_names_of_one_file_are_one_row`, `tests/test_movie_digest.py::test_the_photo_text_in_a_clip_comes_with_it`, `tests/test_scan_runner.py::TestAutoSelectPipeline::test_a_folder_reached_twice_marks_none_of_its_files`, `tests/test_scan_runner.py::TestAutoSelectPipeline::test_the_better_file_of_two_that_look_alike_is_suggested`, `tests/test_auto_select.py::TestUnprovenCopies::test_anything_else_stays_and_asks_for_a_look`, `tests/test_auto_select.py::TestUnprovenCopies::test_a_proven_copy_goes`, `tests/test_auto_select.py::TestUnprovenCopies::test_the_twin_must_be_a_file_that_stays`, `tests/test_auto_select.py::TestLiveVideoRule::test_a_clip_goes_only_when_the_same_clip_stays`, `tests/test_movie_digest.py::test_what_changes_the_movie_counts`, `tests/test_movie_digest.py::test_a_file_it_cannot_read_has_no_fingerprint`, `tests/test_scan_runner.py::TestAutoSelectPipeline::test_a_lookalike_that_is_no_copy_stays`, `qa/web/scenarios/s57_scan_auto_select_aggressive.py`
- **Status:** pinned

### R-SCAN-17 — Two shots with the camera moved a little share a group, and that never makes a file a delete candidate

- **Rule:** Two pictures with a near pHash and a far dHash share one group when their small grey pictures fit after a small shift, in light and in edges. A PNG is never joined this way. The pair gets no duplicate verdict: a picture joined only this way stays undecided, and the best-scoring row of every picture in the group is never in the delete set. It merges content groups and never splits one. Takes effect at the next scan.
- **Owning code:** `scanner/dedup.py::_moved_edges`, `scanner/dedup.py::_join_shots`, `scanner/camera_moved.py::same_scene`, `core/services/auto_select.py::_protected_rows`
- **Pins:** `tests/test_dedup_camera_moved.py::test_a_small_move_of_the_camera_keeps_two_shots_together`, `tests/test_dedup_camera_moved.py::test_other_things_in_the_same_light_are_another_picture`, `tests/test_dedup_camera_moved.py::test_screens_of_one_app_stay_apart`, `tests/test_dedup_camera_moved.py::test_a_joined_shot_is_never_marked_for_delete`
- **Status:** pinned

### R-SCAN-16 — A smaller copy without a date is named for the review and never marked

- **Rule:** With auto-select on, a near-duplicate without a capture date is compared with the kept file of its group when that file is a camera photo (make, model and exposure time in its EXIF), is dated, and has more pixels and more bytes. When the two show the same, the row's reason says that it looks like a smaller copy. Its action and confidence do not change, so nothing marks it: two versions of one photo that differ only in a tiny detail can pass. Not compared: screenshots, receipts and scans, damaged, transparent or animated files, a copy that also carries a motion clip or a second picture, a copy below 512 or above 2,560 pixels, more than 8 bits per colour, videos, RAW files, and a photo with its own Live video.
- **Owning code:** `core/services/auto_select.py::reduced_copy_candidates`, `scanner/small_copy.py::is_reduced_copy`, `core/app_service/small_copy_pass.py::name_reduced_copies`
- **Pins:** `tests/test_auto_select.py::TestReducedCopyCandidates::test_not_worth_a_look`, `tests/test_small_copy.py::TestAnotherPictureStays::test_one_changed_digit`, `tests/test_small_copy.py::TestCannotTell::test_a_screenshot_or_a_scan_is_not_judged`, `tests/test_scan_runner.py::TestAutoSelectPipeline::test_a_smaller_undated_copy_is_named_and_stays`, `qa/web/scenarios/s57_scan_auto_select_aggressive.py`
- **Status:** pinned

## SORT

### R-SORT-1 — Header clicks sort the result tree by File Name, Size and Action

- **Rule:** Clicking the header of the File Name, Size or Action column sorts the result tree by that column.
- **Owning code:** `frontend/src/lib/resultColumns.ts::COLUMNS`, `frontend/src/lib/resultColumns.ts::makeRowComparator`
- **Pins:** `qa/web/scenarios/s45_sort_persistence.py`, `qa/web/scenarios/s79_decision_sort.py`
- **Status:** pinned

### R-SORT-2 — Similarity, Score, Resolution and Shot Date have no header sort control

- **Rule:** The Similarity, Score, Resolution and Shot Date column headers have no sort control and do not respond to a header click.
- **Owning code:** `frontend/src/lib/resultColumns.ts::COLUMNS`, `frontend/src/components/result/ColumnHeaderRow.tsx::ColumnHeaderRow`
- **Pins:** `frontend/src/lib/resultColumns.test.ts::"marks exactly File Name, Size (s45) and Action (#923) sortable"`, `frontend/src/components/result/ColumnHeaderRow.test.tsx::"clicking a non-sortable header (Similarity) does NOT sort"`
- **Status:** pinned

## LANG

### R-LANG-1 — Choosing a language saves it as the server locale and re-renders the interface

- **Rule:** Choosing a language in any language control saves `ui.locale` as the server setting and re-renders the interface in that language.
- **Owning code:** `frontend/src/i18n/useI18nStore.ts::setLocale`, `frontend/src/components/MenuBar.tsx::MenuBar`
- **Pins:** `qa/web/scenarios/s22_language_switch.py`
- **Status:** pinned

## LOG

### R-LOG-1 — Every guarded write to a row's decision, lock or outcome is recorded once per changed row

- **Rule:** Each write that changes a manifest row's decision, lock or outcome (a decision write, a lock toggle, an outcome transition, an Execute delete, a scan-time auto-select, a skip-directory reconcile) appends one decision-log row per changed row, in the same transaction as the write. A write the guard refused appends nothing and rolls back with its lock; a write that left a row's values unchanged appends nothing for it. The log is append-only: a trigger refuses every UPDATE and DELETE of a log row. A rescan carries the existing log forward, with each row's original id and timestamp. The log has no route or view yet; it is read through `ManifestRepository.decision_log`.
- **Owning code:** `infrastructure/decision_log.py::append_changes`, `infrastructure/manifest_repository.py::ManifestRepository.write_txn`, `infrastructure/manifest_repository.py::ManifestTxn.write_decisions`, `infrastructure/manifest_repository.py::ManifestTxn.transition`, `scanner/manifest.py::write_manifest`
- **Pins:** `tests/test_decision_log.py::TestDecisionWrites::test_refused_locked_write_leaves_no_log_row`, `tests/test_decision_log.py::TestDecisionWrites::test_guarded_update_skip_logs_unlocked_peer_only`, `tests/test_decision_log.py::TestOutcomeVerbs::test_each_outcome_verb_logs_one_row_with_its_verb`, `tests/test_decision_log.py::TestOutcomeVerbs::test_failing_log_insert_rolls_back_the_outcome_write`, `tests/test_decision_log.py::TestRescan::test_rescan_to_same_output_carries_previous_log_rows`, `tests/test_source_probes.py::test_probe_decision_log_writes_go_through_the_chokepoint`
- **Status:** pinned

## REVIEW

### R-REVIEW-1 — A group the user has decided is handled, and only a decision for the whole group and its Undo change that

- **Rule:** A group becomes handled when the user decides it as a whole: **Keep best · delete rest** (header button or right-click item), **Keep all** / **Done, as marked** in the list, or Enter and **Keep all** in **Decide one by one**. The list's **Keep all** and **Done, as marked** change no mark and no lock. The mark is saved in the list file in the same write as the decision, so it survives a reload. A single mark, a lock, a bulk verb or the Set Action dialog never sets or clears it. Undo of the decision puts back the marks, the locks and the handled state of before, and touches no row the decision did not change. **Needs your look** shows and counts the groups that need a look and are not handled; **Handled** shows and counts those that need a look and are; at most one of the two switches is on. Decisions, marks and locks for one list are sent one after the other. A decision that cannot be saved puts the group back as it was and names it in the status bar, and an Execute started before the last mark was saved waits for it and deletes nothing when it was not saved.
- **Owning code:** `core/app_service/group_decision.py::decide_group`, `frontend/src/store/groupDecision.ts::createGroupDecisionActions`, `frontend/src/store/writeQueue.ts::inOrder`, `frontend/src/lib/needsLook.ts::groupLook`
- **Pins:** `frontend/src/store/groupDecision.test.ts::"keeps every mark and lock as it is and only sets Handled"`, `frontend/src/store/groupDecision.test.ts::"of a group decided before keeps it handled"`, `frontend/src/store/groupDecision.test.ts::"go out in order: the second waits for the first answer"`, `frontend/src/store/groupDecision.test.ts::"puts the group back, takes the message away and names the group"`, `frontend/src/store/groupDecision.test.ts::"waits for it, and deletes nothing when it could not be saved"`, `tests/test_group_decision.py::test_the_whole_group_is_handled_and_no_other`, `tests/test_group_decision.py::test_undo_brings_back_exactly_what_was`, `frontend/src/components/StatusBar.test.tsx::"counts what is left and what is handled, and only one of the two is ever on"`, `qa/web/scenarios/s83_decide_groups.py`
- **Status:** pinned

### R-REVIEW-2 — The window shows what the list file holds plus the changes still being saved

- **Rule:** The list on the screen is what the server last said about the open list, with every change that is still waiting for its answer put on top, in the order it was made. An answer, a reload or a failed save makes the picture again from these two. So when nothing is waiting, the window shows exactly what the list file holds. A failure that leaves open whether the change was saved has the list read again; when that fails too, the next change tries it again. Each change belongs to the list it was made in: once another list is open it changes nothing on the screen, asks no question and raises no toast, and when it fails the status bar says so and names the earlier list. On Windows a list opened again with other slashes or capitals is the same list.
- **Owning code:** `frontend/src/store/listOnScreen.ts::createListOnScreen`, `frontend/src/lib/patchGroups.ts::keepSameGroups`
- **Pins:** `frontend/src/store/listWrites.test.ts::"ends with the window showing what the list file holds"`, `frontend/src/store/listWrites.test.ts::"keeps a delete mark on the screen when an earlier Skip answers"`, `frontend/src/store/listWrites.test.ts::"names the group whose decision could not be saved"`
- **Status:** pinned

### R-REVIEW-3 — What was opened on a group or a file acts on that one, also when the list moves

- **Rule:** A group number is a place in the list and changes when a group leaves it. A context menu and the question about locked files therefore keep the files of the group they were opened on: the decision goes to the group with those files, and nothing is written when they are not one group any more. A button in the list that has the keyboard focus stays the button of its file while rows move; when its row leaves the list, it is no other row's button. **Decide one by one** follows the list in the same way: the open group with its pictures, the groups seen, the unsaved choices, Undo, a decision on its way and the group the list returns to stay with their files. When the open group itself has left or has other marks now, Enter waits until the user has seen what is shown.
- **Owning code:** `frontend/src/lib/groupState.ts::findGroup`, `frontend/src/components/ResultTree.tsx::getItemKey`, `frontend/src/lib/decide/followList.ts::followList`
- **Pins:** `frontend/src/App.renumbered.test.tsx::"Keep best on a file decides the group it was opened on"`, `frontend/src/App.renumbered.test.tsx::"Keep best on a group decides the group it was opened on"`, `frontend/src/App.renumbered.test.tsx::"is not another file's button afterwards"`, `frontend/src/store/groupDecision.test.ts::"decides nothing when the number is another group by now"`, `frontend/src/components/decide/DecideView.renumbered.test.tsx::"the same pictures stay, and Enter marks those files"`, `frontend/src/components/decide/DecideView.renumbered.test.tsx::"P and N go to the groups seen, and each keeps its unsaved choice"`, `frontend/src/components/decide/DecideView.renumbered.test.tsx::"the answer to the lock question is for the files it was asked about"`, `frontend/src/components/decide/DecideView.renumbered.test.tsx::"it has left the list: the next one opens, and Enter waits for a look at it"`
- **Status:** pinned

### R-REVIEW-4 — In the list, Enter opens the group in "Decide one by one" and Space collapses or expands a header

- **Rule:** Enter opens **Decide one by one** at the group of the cursor's row, or at the group of the header that has the focus, collapsed or not. It does so only for a group that needs a look, handled or not, and only when the focus is on the list or nowhere, with no dialog or menu open. A held Enter opens the view once and saves nothing in it. Space collapses or expands the header at the cursor and never opens anything. A button reached with Tab keeps its own Enter and Space; a button that was only clicked with the mouse gives the focus back, so the next Enter is the list's. While the view is open the list takes no key.
- **Owning code:** `frontend/src/components/result/useOpenDecideView.ts::useOpenDecideView`, `frontend/src/components/result/GroupRow.tsx::GroupRow`, `frontend/src/components/ResultTree.tsx::ResultTree`, `frontend/src/hooks/useClickKeepsFocus.ts::useClickKeepsFocus`
- **Pins:** `frontend/src/App.decide.test.tsx::"Enter opens the view at the group of the row with the frame"`, `frontend/src/App.decide.test.tsx::"also when nothing has the focus; a held Enter opens it once and saves nothing"`, `frontend/src/App.decide.test.tsx::"on a header, open or collapsed, Enter opens and Space collapses"`, `frontend/src/App.decide.test.tsx::"does nothing on a group that needs no look, without a frame, and in a text field"`, `frontend/src/App.decide.test.tsx::"does not take the next Enter"`, `frontend/src/App.decide.test.tsx::"the keys of the list do nothing, and no toast lies on the pictures"`, `qa/web/scenarios/s40_results_tree_double_click.py`, `qa/web/scenarios/s84_decide_one_by_one.py`
- **Status:** pinned

### R-REVIEW-5 — In "Decide one by one" one key press decides one group, and only after its pictures were visible

- **Rule:** Nothing is marked before the user presses Enter or A, or clicks one of the two buttons. Such a press decides the open group only, and a held key never decides. It does nothing until all large pictures of the group were visible for 0.3 s, where a picture that cannot be read counts as visible. Keeping no file needs a second Enter; any other key takes the first one back. A locked file never changes without the lock question. The last clip of a kept Live Photo is not marked. While the keys panel, a question or a menu is open the view decides nothing. A decision that cannot be saved is named, and its group is undecided again with the choice it had, also when the view was closed meanwhile. Nothing is deleted from the view.
- **Owning code:** `frontend/src/store/decideView.ts::useDecideView`, `frontend/src/components/decide/useDecideKeys.ts::useDecideKeys`, `frontend/src/lib/decide/request.ts::buildRequest`, `frontend/src/lib/decide/clips.ts::clipMarks`
- **Pins:** `frontend/src/components/decide/DecideView.safety.test.tsx::"a held-down Enter decides one group"`, `frontend/src/components/decide/DecideView.safety.test.tsx::"the time counts from when the last large picture is there"`, `frontend/src/components/decide/DecideView.safety.test.tsx::"a picture that cannot be read does not hold up the group"`, `frontend/src/components/decide/DecideView.safety.test.tsx::"needs a second Enter, and any other key takes the first one back"`, `frontend/src/components/decide/DecideView.safety.test.tsx::"the view asks before it changes one, and Cancel saves nothing"`, `frontend/src/components/decide/DecideView.safety.test.tsx::"the only remaining clip of a kept picture is not marked"`, `frontend/src/components/decide/DecideView.safety.test.tsx::"a failed save is shown, and the group is undecided with its choice"`, `frontend/src/components/decide/DecideView.safety.test.tsx::"closing the view while a save runs loses nothing"`, `frontend/src/components/decide/DecideView.safety.test.tsx::"are off while a question or a menu lies on top"`, `qa/web/scenarios/s84_decide_one_by_one.py`
- **Status:** pinned

## LAYOUT

### R-LAYOUT-1 — A column or preview-pane width set by dragging survives a reload

- **Rule:** A column width or preview-pane width set by dragging is still in effect after the page reloads.
- **Owning code:** `frontend/src/store/useAppStore.ts::setColumnWidth`, `frontend/src/store/useAppStore.ts::setPreviewWidth`
- **Pins:** `qa/web/scenarios/s47_column_layout_persist.py`, `qa/web/scenarios/s39_layout_persist.py`
- **Status:** pinned

### R-LAYOUT-2 — A preview-pane drag writes its final width once, when the drag ends

- **Rule:** Dragging the preview-pane divider writes the final width to localStorage once, when the drag ends, and writes nothing on each intermediate move.
- **Owning code:** `frontend/src/App.tsx::endDrag`, `frontend/src/store/useAppStore.ts::setPreviewWidth`
- **Pins:** `frontend/src/App.previewResize.test.tsx::"widens the pane live during the drag and persists the width once on mouseup"`
- **Status:** pinned

## SELECT

### R-SELECT-1 — A bulk verb acts only on the selected rows the filter still shows

- **Rule:** On the review screen, a verb that acts on the selection acts only on the selected rows that the toolbar filter and the **Needs your look** / **Handled** switches still show (owner decision D1, 2026-12-23). A group that was decided and has left the list is therefore out of reach of every such verb. This covers the toolbar's counted verbs, the file-row menu (Keep, Delete, Skip now, Lock, Unlock, Execute Action (only selected)), the `d` / `k` shortcuts, **List → Skip Selected now** and **Action → Execute Action (only selected)…**. When the filter hides every selected row, the two menu-bar entries are disabled and the shortcuts do nothing. The selection itself survives the filter: clearing the filter gives the hidden picks back. Execute Action (only selected) still opens with the whole groups of those rows, hidden members included, because its dialog lists them. The Execute dialog has its own selection and filter (`R-EXEC-1`).
- **Owning code:** `frontend/src/lib/rowFilter.ts::visibleSelection`, `frontend/src/App.tsx::handleContextMenu`, `frontend/src/hooks/useDecisionShortcuts.ts::useDecisionShortcuts`, `frontend/src/store/useAppStore.ts::applyBulkDecision`
- **Pins:** `frontend/src/App.test.tsx::"right-click Delete and Keep"`, `frontend/src/App.test.tsx::"right-click Lock"`, `frontend/src/App.test.tsx::"right-click Skip now"`, `frontend/src/App.test.tsx::"right-click Execute (only selected)"`, `frontend/src/App.test.tsx::"List → Skip Selected now"`, `frontend/src/App.test.tsx::"the menu-bar entries are disabled when the filter hides every selected row"`, `frontend/src/hooks/useDecisionShortcuts.test.ts::"leaves a selected row the filter hides alone (#1008)"`, `frontend/src/lib/rowFilter.test.ts::"a group that was decided and has left the list is out of reach of every verb"`, `qa/web/scenarios/s20_multi_remove_from_list.py`, `qa/web/scenarios/s76_toolbar_status_density.py`
- **Status:** pinned

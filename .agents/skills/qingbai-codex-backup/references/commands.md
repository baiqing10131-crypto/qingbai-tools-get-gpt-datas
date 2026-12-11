# CLI reference

Run from the verified tool root. All bracketed paths below are placeholders to replace with user-selected absolute paths. Prefer `runtime/python.exe`; otherwise replace `& $Python -B` with `py -3.14 -B`. The installed Skill alone does not include the tool. Check each command's `--help` if the installed tool version differs.

## Backup and ZIP

```powershell
& $Python -B .\codex_data.py scan --home "<source-home>"
& $Python -B .\codex_data.py export --home "<source-home>" --output "<new-backup-directory>"
& $Python -B .\codex_data.py verify "<backup-directory>" --deep
& $Python -B .\codex_data.py pack "<backup-directory>" --output "<new-archive.zip>"
& $Python -B .\codex_data.py verify-zip "<archive.zip>"
```

Repeat `--home` only for requested additional sources. Separate homes remain separate profiles. Preserve both ZIP and same-name `.zip.sha256`; ZIP is unencrypted. Export does not include source-code repositories or login credentials. Logs may include private paths; keep them local.

## New-directory restore

```powershell
& $Python -B .\codex_data.py unpack "<selected.zip>" --output "<new-unpacked-directory>"
& $Python -B .\codex_data.py verify "<unpacked-directory>" --deep
& $Python -B .\codex_data.py preview "<unpacked-directory>" --target "<nonexistent-target>" --profile profile-001 --account-state "<target-account-state.json>"
& $Python -B .\codex_data.py restore-test "<unpacked-directory>" --target "<nonexistent-target>" --profile profile-001 --account-state "<target-account-state.json>"
```

Select `profile` from `manifest.json`; with several entries require an explicit choice. The account view is from the intended target computer/instance after normal login, not the original computer or backup. Optional repeated `--map "OLD=NEW"` maps code paths only; it does not move code. Do not choose mappings unless locations actually changed. New-directory restore does not copy login credentials. To view that copy, the client must actually launch with that data directory; merely opening the normal default client does not load it.

## Replace the default instance

```powershell
& $Python -B .\default_restore.py preview "<verified-backup-directory>" --profile profile-001
```

Only after the user confirms this exact replacement and the client/Cockpit are fully stopped:

```powershell
& $Python -B .\default_restore.py restore "<verified-backup-directory>" --profile profile-001 --confirm-replace
```

The target is the current Windows user's `%USERPROFILE%\.codex`. There is no custom target argument. Inspect `default_blockers`, `running_clients`, `can_restore`, `target_only_threads` and backup time; replacing can exclude existing or newer target records from the active directory, although the whole original is retained. The CLI rechecks conditions before applying. Never substitute `restore-test` with the default path or overwrite-copy into `.codex`.

## Single-directory visibility repair

The following commands require a tool version that includes the Skill's repair CLI. Check `local_repair.py --help` first; if unavailable, use an updated checkout or the existing repair GUI rather than inventing flags.

```powershell
& $Python -B .\local_repair.py prepare --output "<new-repair-backup-directory>" --archives "<zip-directory>" --plan "<new-plan.json>"
```

`prepare` creates a backup, ZIP and a new plan JSON, and checks compatibility; it does not replace the default directory. The plan must be outside live data and separate from backup/ZIP directories. Existing plan files are refused. Review `can_restore`, `conversation_statistics`, `source_home`, `target`, `zip`, `backup_created_at` and blockers. Only after explicit confirmation:

```powershell
& $Python -B .\local_repair.py apply "<plan.json>" --confirm-repair
```

Keep the exact plan unchanged; do not fabricate or edit markers. Changes since preparation require a fresh preparation with new output names. Repair preserves non-display database values, history payloads, model settings, credentials, cloud metadata and other saved account state. It does not merge independent homes. Do not claim the prepared plan is itself a data backup.

## Rollback and cleanup

```powershell
& $Python -B .\default_restore.py rollback "<matching-transaction-file>"
```

If current data has changed, explain that it will be preserved as another whole directory; only with user confirmation use:

```powershell
& $Python -B .\default_restore.py rollback "<matching-transaction-file>" --preserve-changes
```

Never delete `.codex.qingbai-before-*`, `after-*`, `stage-*` or transactions to bypass a guard. The tool's GUI “备份与清理说明” is a read-only inventory, not deletion authorization.

## Results

`conversation_statistics.main_chats` includes archived chats. `threads` includes internal conversations, so it is not the user's chat count. `assigned_threads` is project membership, not the total restored chats. For default changes preserve `rollback_backup` and `transaction`; for rollback preserve `preserved_after_directory`. Stop on nonzero exit. A successful result validates the on-disk copy, not all behavior in a future client version.

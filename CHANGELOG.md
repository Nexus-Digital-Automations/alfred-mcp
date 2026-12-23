# Changelog

## [2.0.0] - 2026-12-23

A rewrite after a security review. See [SECURITY-REVIEW.md](SECURITY-REVIEW.md).

### Added

- Add, edit, remove, connect and disconnect nodes
- Workflow variables and user configuration, with secrets hidden
- A verified snapshot before every change, and restoring one
- Validation of one workflow or all of them
- Duplicate a workflow; inspect and import `.alfredworkflow` files
- Read and delete files inside a workflow
- `dry_run` on edits, and `old_text` to change part of a script or file
- Tests, type checks and a locked dependency tree

### Changed

- Workflows are matched exactly, never by part of a name
- `alfred_delete_workflow` needs `confirm=true`
- `alfred_run_trigger` takes `identifier` instead of `bundleid`
- `alfred_create_workflow` takes `language` instead of `script_type`, no longer takes
  `category`, and `hotkey_trigger` is now `hotkey_script`
- `alfred_export_workflow` never replaces a file, leaves out the user's settings and
  blanks secret variables, and configuration defaults with a secret-looking name
  (except in menus) or value
- Needs Python 3.13 or newer

### Removed

- `install.sh` and `--install`, which edited other apps' settings
- `fastmcp` and `send2trash`

## [1.0.0] - 2026-08-17

The original release by [saihgupr](https://github.com/saihgupr/alfred-mcp).

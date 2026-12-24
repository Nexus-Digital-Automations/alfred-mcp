# Alfred 5 workflows MCP

Lets Claude Code list, read, build, edit, trigger and import
[Alfred 5](https://www.alfredapp.com) workflows on a Mac.

This is a security-focused rewrite of
[saihgupr/alfred-mcp](https://github.com/saihgupr/alfred-mcp). What was wrong and how it
was fixed is in [SECURITY-REVIEW.md](SECURITY-REVIEW.md).

## Setup

You need Alfred 5 with the Powerpack, a macOS version that has `/usr/bin/trash`,
[uv](https://docs.astral.sh/uv/) and Claude Code.

```sh
git clone https://github.com/Nexus-Digital-Automations/alfred-mcp.git
cd alfred-mcp
uv sync --locked --no-dev --python 3.13
claude mcp add --scope user alfred -- "$PWD/.venv/bin/alfred-mcp"
```

Start a new Claude Code session and ask it to list your Alfred workflows. The first time it
contacts Alfred, macOS may ask to let your terminal control Alfred. You can change that in
System Settings > Privacy & Security > Automation.

To remove it, run `claude mcp remove --scope user alfred`.

## How changes work

1. The workflow is matched by exact ID, bundle ID or name.
2. The new version is built and checked in memory. With `dry_run`, you get the diff and
   nothing else happens.
3. The whole workflow folder is copied to a snapshot.
4. The file is replaced in one step, and Alfred is told to reload the workflow.

To undo a change, ask for its snapshot to be restored. That also works for deleted
workflows. The newest 20 snapshots of each workflow are kept in
`~/Library/Application Support/alfred-mcp/snapshots`.

## Tools

| Tool | What it does |
|---|---|
| **Read** | |
| `alfred_list_workflows` | List or search workflows |
| `alfred_get_workflow` | Nodes, scripts, connections and files |
| `alfred_get_variables` | Variables and user configuration, secrets hidden |
| `alfred_read_file` | Read a text file in a workflow |
| `alfred_list_node_types` | Node types, their settings, and script languages |
| `alfred_validate_workflow` | Find broken connections, missing scripts and clashes |
| `alfred_inspect_archive` | Look inside an `.alfredworkflow` file |
| `alfred_list_snapshots` | List snapshots |
| **Build and edit** | |
| `alfred_create_workflow` | New workflow, empty or from a template |
| `alfred_update_workflow_info` | Name, description, bundle ID, enabled state and so on |
| `alfred_add_node`, `alfred_edit_node`, `alfred_remove_node` | Change nodes |
| `alfred_connect_nodes`, `alfred_disconnect_nodes` | Change connections, with modifiers and branches |
| `alfred_update_script_node` | Change an inline script |
| `alfred_edit_file`, `alfred_delete_file` | Change files in a workflow |
| `alfred_set_variable`, `alfred_delete_variable` | Workflow variables |
| `alfred_set_config` | The user's value for a configuration field |
| `alfred_define_config_field`, `alfred_remove_config_field` | The fields themselves |
| **Whole workflows** | |
| `alfred_duplicate_workflow` | Copy, disabled and without hotkeys |
| `alfred_import_workflow` | Install a file, disabled; needs `confirm` |
| `alfred_delete_workflow` | Move to the Trash; needs `confirm` |
| `alfred_restore_snapshot` | Undo |
| **Alfred** | |
| `alfred_run_trigger` | Start a workflow by external trigger |
| `alfred_reload_workflow`, `alfred_reveal_workflow` | Reload it, or show it in Alfred |

## Good to know

- **Workflows are code.** Anything created, edited or imported here can run as you.
- **Sync folders.** The server uses the preferences folder Alfred is using now. If that is in
  `~/Library/CloudStorage` (Google Drive, Dropbox, OneDrive) or in iCloud Drive, it
  refuses, because it may be a backup. If it really is your live folder, add
  `--env ALFRED_MCP_ALLOW_CLOUD_STORAGE=1` when you register the server.
- **Close the workflow in Alfred Preferences** before asking for edits, so that its editor
  does not save an older version over them.
- **To share a workflow**, export it in Alfred. This server has no export, because it could
  not promise to find every secret in the file. Check scripts and files for secrets first.
- **Hotkeys and snippets** are best recorded in Alfred itself.
- **Logs** are JSON lines on standard error. They never contain arguments or workflow
  content.

## Development

```sh
uv sync --locked
uv run pytest
uv run ruff check . && uv run black --check . && uv run mypy
```

The tests build a made-up bundle in a temporary folder and never contact Alfred. To try the
server on a copy of your own bundle, set `ALFRED_MCP_SUPPORT_DIR` to a folder with a
`prefs.json` whose `current` points at the copy, and `ALFRED_MCP_STATE_DIR` to an empty
folder. Never commit your own workflows.

## License

MIT, as the original. See [LICENSE](LICENSE).

# Security review

Reviewed: [saihgupr/alfred-mcp](https://github.com/saihgupr/alfred-mcp) at
`fb395906550f8f51526be987b2b6dab0f6480e4b`, on 2026-12-23. All of `server.py`,
`install.sh`, `pyproject.toml`, `requirements.txt` and the workflow templates were read.

**Nothing malicious was found.** The original has no network code, no obfuscation and no
hidden commands. It does have flaws that make it unsafe to point at real workflows, so
this fork replaces the server instead of patching it.

"Reproduced" means the original function was run against a throwaway home folder, with
its dependencies and `osascript` replaced by stubs. "Read" means it is plain from the
source. All findings below are fixed.

## Findings in the original

| # | Severity | Finding | Evidence |
|---|---|---|---|
| 1 | High | Files can be written anywhere | Reproduced |
| 2 | High | AppleScript injection runs any command | Reproduced |
| 3 | High | Exports leak secrets and linked files | Reproduced |
| 4 | High | Delete and edit act on partial name matches | Reproduced |
| 5 | High | A failed save destroys the workflow | Reproduced |
| 6 | Medium | Secrets are returned to the AI client | Reproduced |
| 7 | Medium | The wrong preferences folder can be used | Reproduced |
| 8 | Medium | The installer changes other apps' settings | Read |
| 9 | Medium | Unpinned dependencies and a committed binary | Read |
| 10 | Medium | Workflow text is not marked as untrusted | Read |
| 11 | Medium | Wrong script languages | Reproduced |
| 12 | Low | Failures that look like success | Reproduced |

### 1. Files can be written anywhere

`alfred_edit_file` joined `filename` to the workflow folder unchecked. `../../../escape.sh`
and an absolute path both wrote outside it, and both files became executable. Links
inside a workflow were followed. `info.plist` could be overwritten with garbage.

**Fix:** `bundle.file_in` accepts only plain relative paths, refuses links, and checks the
resolved result. `info.plist` and `prefs.plist` can only be changed by their own tools.
Files become executable only when asked.

The same unchecked join in `resolve_workflow_path` did not escape in our attempts, but
the ID format is now checked as well.

### 2. AppleScript injection

`alfred_run_trigger` built a script from its arguments. A trigger ID containing a quote
and a new line added a `do shell script` command. In `argument`, a backslash before a
quote ended the string early.

**Fix:** the script text is constant, is sent on standard input, and values are passed as
arguments. The trigger must exist in an enabled workflow. Calls time out.

### 3. Exports leak secrets and linked files

The exported file contained variables marked "Don't Export", the user's settings
(`prefs.plist`), and the contents of files that links pointed to outside the workflow. The
workflow name could steer the output path, and an existing file was replaced.

**Fix:** `prefs.plist` and links are left out, and "Don't Export" or secret-looking variables
are blanked. File names are cleaned, files are never replaced, and only existing local
folders in the home folder are allowed. The result lists places that may still hold a
secret, such as one written into a script.

### 4. Partial name matches

Deleting `lph` deleted "Alpha Tool". `confirm` defaulted to true, so delete confirmed
itself.

**Fix:** IDs, bundle IDs and names must match exactly. A name shared by two workflows is
refused. `confirm` defaults to false and then only shows what would be deleted.

### 5. A failed save destroys the workflow

`info.plist` was opened for writing before the new content was ready, so an error left a
truncated file. There was no backup.

**Fix:** the content is built and read back first. A verified snapshot of the whole folder is
taken, then the file is replaced in one step. Several files are saved together or not at all.
If Alfred changed the workflow meanwhile, the save stops.

### 6. Secrets are returned to the AI client

`alfred_get_workflow` returned every variable value.

**Fix:** values are hidden when the name looks secret, when the variable is marked "Don't
Export", or when the value has a well-known key format. The same values are hidden in
scripts, files and diffs. Hidden text cannot be saved back over the original.

### 7. The wrong preferences folder can be used

The original tried fixed paths, then a preferences file that Alfred 5 does not have, then
created an empty folder.

**Fix:** the folder is read from `current` in Alfred's `prefs.json`. If that fails, so does the
tool, and nothing is created. Bundles in `~/Library/CloudStorage` are refused by default,
because such a copy may be a backup.

### 8. The installer changes other apps' settings

`install.sh` and `server.py --install` edited the Claude Desktop, Cursor and Antigravity
settings.

**Fix:** removed.

### 9. Supply chain

Dependencies used `>=`, and `__pycache__/server.cpython-314.pyc` was committed. Python may
run such a file instead of the source, and nobody can review it. It was deleted without
being loaded.

**Fix:** there is one direct dependency, the official `mcp` SDK. It is pinned, and `uv.lock`
fixes the whole tree with hashes. `fastmcp` (61 packages) and `send2trash` are gone; macOS's
own `/usr/bin/trash` is used.

### 10. Workflow text is not marked as untrusted

Workflows are written by third parties and could contain instructions aimed at an AI.

**Fix:** the server tells the client to treat workflow content as data. Imports are shown for
review first and arrive disabled. **This lowers the risk but cannot remove it.**

### 11. Wrong script languages

`python` was saved as type 2, which is Ruby. Multi-line `python3` code was saved as zsh, and
one-line code broke if it contained a single quote. Unknown languages silently became zsh.

**Fix:** the numbers were measured by running each type in Alfred 5.8.2: 0 bash, 1 php,
2 ruby, 4 perl, 5 zsh, 6 AppleScript, 7 JavaScript, 8 external file, 9 python3, 10 swift,
11 `zsh --no-rcs`. PHP is not installed on the test Mac, so 1 comes from existing PHP
workflows. Type 3 ran none of the test scripts and is not offered. Unknown names are
refused.

### 12. Failures that look like success

A keyword change was ignored if the node had none, the `hotkey_trigger` template made an
empty workflow, a script could be saved to a node that runs an external file, and
unreadable workflows were left out of the list.

**Fix:** each case is now an error or is reported.

## Audit of the rewritten server

Separate AI review agents audited the new code on 2026-12-23 and tried to
break it. File names, IDs, archives and `osascript` arguments held up. It found the
problems below. Each was reproduced with a test that failed, then fixed; the tests are in
`tests/test_audit.py`.

| Severity | Problem | Fix |
|---|---|---|
| High | A duplicate-keyword warning showed secret variables | Secret variables are not filled in, and all messages are redacted |
| Medium | Editing the name beside a secret revealed it, and `old_text` confirmed guesses | Text hidden in either version is hidden in both; `old_text` cannot touch a secret |
| Medium | Unquoted secrets were missed, and exports included `.env` files | More patterns; `.env` files are left out and all text is checked |
| Medium | The import review cut scripts without saying so and left out other nodes | Every node is shown and cuts are marked |
| Medium | An archive could mark its own code as secret, so the review hid it | The archive has no say in what is hidden, and its variables and connections are shown |
| High | Exporting a workflow and inspecting the file showed secrets in its scripts | Values that are secret in an installed workflow are hidden in the review |
| Medium | Export blanked a secret variable but kept copies of its value, which an import then showed | Such exports are refused; large and binary files are checked too, and configuration defaults with a secret-looking name or value are blanked (a menu's default only if its value looks secret) |
| Medium | The check for exposed secrets missed partly exposed ones and ones with Windows line endings, and a file name could switch part of it off | Every character is compared, line endings are kept, and settings are kept apart from files |
| Medium | Editing beside a secret, or changing its variable, could expose a copy of it | Such edits are refused |
| Medium | An archive could unpack far more into memory than it declared | It is read in small pieces, and unusual compression is refused |
| Medium | A name could match another workflow's bundle ID | Refused as ambiguous |
| Medium | File edits and restores could overwrite a change made at the same moment | Checked again just before writing |
| Medium | A malformed workflow could be installed although the tool reported failure | Checked before installing |
| Medium | Long runs of letters could hang the server | The pattern now takes linear time |
| Low | `PREFS.PLIST` and folder names in other letter case passed the checks | Compared the way the disk does; iCloud Drive counts as cloud storage |
| Low | A full disk could leave half a change | All new files are written before the first one is replaced |
| Low | Failed saves pushed out good snapshots | Old snapshots are dropped only after a success |
| Low | Restoring could rename a folder or repeat a bundle ID silently | Exact IDs only; clashes are reported |
| Low | Text on connections and configuration fields was not redacted | Redacted |
| Low | An empty `ALFRED_MCP_SUPPORT_DIR` edited the live bundle without a reload | Treated as not set |
| Unknown | A trigger may start another workflow with the same bundle ID | Refused; which one Alfred would run was not tested |

## Remaining risks

- **Creating, importing or editing a workflow installs code** that runs as you. Read what
  the client proposes, and keep approval prompts on for the tools that change things.
- **Hiding secrets is best effort.** It cannot recognise a secret with an ordinary name and
  an ordinary-looking value, or an old key left in a file after its variable was changed
  outside this server. Secret values shorter than six characters are hidden in their own
  variable, but not where they are repeated elsewhere.
  A client that already guesses a whole secret can confirm the guess by writing it into a
  script, because it then comes back hidden or is refused.
  A client that may edit workflows could also write a script that reads the secret.
- **An exported file still contains secrets written directly into scripts, readmes or
  files.** The export lists where it recognises one. Once the original workflow is changed,
  deleted or unreadable, inspecting or importing the file can show them.
- **Export only finds exact copies of a blanked value.** It misses one that was changed, such
  as a decoded Basic login, part of a private key, or a copy inside a nested zip file. From
  a login in a URL it looks for the password, unless that is only letters or shorter than
  six characters, but not the user name.
- **The review of an archive hides a URL login of an installed workflow only as a whole.** The
  password on its own stays readable, because hiding placeholders such as "password" would
  hide ordinary words.
- **An installed workflow can hide text in the review of another archive**, by marking that
  text as its own secret. The review gives the ID and name of each workflow responsible.
- **The import review does not show the contents of extra files** in the archive, only
  their names.
- **A crash in the middle of a restore** can leave a hidden `.alfred-mcp-…` folder among the
  workflows. The snapshot taken just before still holds the workflow.
- **A new secret passes through the AI client** if you ask it to set one. Type secrets into
  Alfred yourself.
- **Snapshots contain the same secrets as the workflows.** They are in a folder only your
  account can open.

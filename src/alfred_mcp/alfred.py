"""The only module that talks to Alfred or runs a program."""

import subprocess
from pathlib import Path

from .bundle import is_live
from .errors import AlfredError

APP = 'tell application id "com.runningwithcrayons.Alfred" to '
# Values arrive as arguments, never as script text, so they cannot run as code.
RELOAD = f"on run argv\n{APP}reload workflow (item 1 of argv)\nend run"
REVEAL = f"on run argv\n{APP}reveal workflow (item 1 of argv)\nend run"
TRIGGER = (
    f"on run argv\n{APP}run trigger (item 1 of argv) in workflow (item 2 of argv) "
    "with argument (item 3 of argv)\nend run"
)


def osascript(script: str, *args: str) -> None:
    if not is_live():
        raise AlfredError("Alfred is not contacted while a test bundle is in use.")
    if any("\0" in arg for arg in args):
        raise AlfredError("Values may not contain a null character.")
    try:
        # Fixed program, fixed script text, no shell: args are only ever data.
        done = subprocess.run(  # noqa: S603
            ["/usr/bin/osascript", "-", *args],
            input=script,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise AlfredError(
            "Alfred did not answer within 20 seconds. Check System Settings > Privacy "
            "& Security > Automation for a pending permission."
        ) from exc
    if done.returncode:
        raise AlfredError(f"Alfred refused: {done.stderr.strip()}")


def reload(folder_id: str) -> str:
    """Ask Alfred to re-read a workflow. The save has already succeeded by now."""
    if not is_live():
        return "skipped (test bundle)"
    try:
        osascript(RELOAD, folder_id)
    except AlfredError as exc:
        return f"failed: {exc}"
    return "ok"


def trash(path: Path) -> None:
    # Fixed program, no shell; the path is an absolute workflow folder.
    done = subprocess.run(  # noqa: S603
        ["/usr/bin/trash", "--stopOnError", str(path)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if done.returncode or path.exists():
        raise AlfredError(f"Could not move to Trash: {done.stderr.strip()}")

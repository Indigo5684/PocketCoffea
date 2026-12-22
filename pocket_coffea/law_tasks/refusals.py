"""The tasks' own refusals, shown as their message only.

A wrong value on the command line (a parameter, a preparation still running, more jobs
than allowed) is refused by a ValueError or RuntimeError that a task raises while law
works out what to run: in the task's constructor, ``complete()`` or ``requires()``.
luigi logs it with the whole traceback, of which only the last line helps. ``install()``
(done when the tasks are imported) shortens that log to the message.

Only errors that a ``raise`` in PocketCoffea made are shortened; those of anything else
(a bug, a library) and of a task that was already running keep their traceback. Set
POCKET_COFFEA_LAW_TRACEBACK=1 to keep every traceback.
"""

import logging
import os
import re
import traceback
from pathlib import Path

TRACEBACK_ENV = "POCKET_COFFEA_LAW_TRACEBACK"
PACKAGE_DIR = Path(__file__).resolve().parents[1]
# luigi's messages of an error before any task runs: one raised while the task asked for
# is made, and one in a task's complete() or requires() (luigi's deps())
BEFORE_RUNNING = ("Uncaught exception in luigi", "Will not run ")
FRAME = re.compile(r'^  File "(?P<file>[^"]+)", line \d+', re.MULTILINE)
REFUSAL = re.compile(r"^(?:[\w.]+\.)?(?:ValueError|RuntimeError): ", re.MULTILINE)


def _in_package(path):
    try:
        Path(path).resolve().relative_to(PACKAGE_DIR)
        return True
    except ValueError:
        return False


def refusal(text):
    """The message of the refusal a formatted traceback ``text`` ends with: a ValueError
    or RuntimeError that a ``raise`` in PocketCoffea made. None for any other error."""
    frames = list(FRAME.finditer(text))
    if not frames or not _in_package(frames[-1]["file"]):
        return None
    _, _, rest = text[frames[-1].end():].partition("\n")
    found = REFUSAL.search(rest)
    if found is None or not rest.lstrip().startswith("raise "):
        return None
    return rest[found.end():].strip()


class ShortRefusals(logging.Filter):
    """Replaces the traceback in luigi's log of a refusal (BEFORE_RUNNING) by its
    message; every record is kept."""

    def filter(self, record):
        if os.environ.get(TRACEBACK_ENV):
            return True
        said = record.getMessage()
        if not said.startswith(BEFORE_RUNNING):
            return True
        text = said
        if record.exc_info and record.exc_info[0] is not None:
            text = "".join(traceback.format_exception(*record.exc_info))
        message = refusal(text)
        if message is not None:
            task = re.match(r"Will not run (.+?) or any dependencies", said)  # which task: luigi goes on with others
            record.msg = (
                (f"{task[1]} does not run: " if task else "")
                + f"{message}\n({TRACEBACK_ENV}=1 shows the traceback)"
            )
            record.args = None
            record.exc_info = record.exc_text = None
            record.levelno, record.levelname = logging.ERROR, "ERROR"
        return True


def install():
    """Shorten the refusals luigi logs in this process, once."""
    log = logging.getLogger("luigi-interface")
    if not any(isinstance(found, ShortRefusals) for found in log.filters):
        log.addFilter(ShortRefusals())

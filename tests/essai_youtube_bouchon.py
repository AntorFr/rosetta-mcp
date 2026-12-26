"""Launcher of the trial command in its own process, against the fake Google (not collected by pytest).

    python tests/essai_youtube_bouchon.py <setup.json> <journal.json> [arguments of the command]

The script is run as the operator runs it (`__main__`, its own argv, its exit code). Only the hooks of
AD-essai-6 are replaced. The journal receives the requests made to Google, the consent addresses opened and
the files the process left behind after opening them for writing.
"""

from __future__ import annotations

import asyncio
import atexit
import json
import os
import runpy
import sys
from pathlib import Path

TESTS = Path(__file__).parent
sys.path.insert(0, str(TESTS))

from google_simule import START, GoogleSimule  # noqa: E402

from rosetta.addons import _youtube_export as export  # noqa: E402


class Patch:
    setattr = staticmethod(setattr)


def main() -> None:
    setup = json.loads(Path(sys.argv[1]).read_text())
    journal = Path(sys.argv[2])
    google = GoogleSimule([Path(path).read_bytes() for path in setup.pop("archives")])
    pause = setup.pop("pause", 0.0)  # real seconds per wait of the command, so that a test can cut it
    elapsed = setup.pop("elapsed", 0.0)  # fake seconds gone by since START (a later run)
    google.jobs = {job: START for job in setup.pop("jobs", [])}
    google.time = START + elapsed
    for name, value in setup.items():
        setattr(google, name, value)
    google.install(Patch)

    async def sleep(seconds: float) -> None:
        if seconds > 1:
            await asyncio.sleep(pause)  # yields, as a real wait does: a Ctrl-C is taken here
        await GoogleSimule.sleep(google, seconds)

    export._sleep = sleep

    written: set[str] = set()

    def audit(event: str, args: tuple) -> None:
        if event == "open" and isinstance(args[0], (str, bytes)) and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
            written.add(os.path.abspath(os.fsdecode(args[0])))

    def report() -> None:
        left = sorted(path for path in written if os.path.isfile(path))
        journal.write_text(json.dumps({"requests": google.requests, "opened": google.opened, "left": left}))

    atexit.register(report)
    sys.addaudithook(audit)
    script = TESTS.parent / "scripts" / "essai_youtube.py"
    sys.argv = [str(script), *sys.argv[3:]]
    runpy.run_path(str(script), run_name="__main__")


if __name__ == "__main__":
    main()

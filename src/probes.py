"""Opt-in barriers for a student's backend. Place hit() at the actual algorithm boundary."""

import json
import os
import signal
import time
import uuid
from pathlib import Path

from .evidence import dump


def arm(folder, phase):
    token = uuid.uuid4().hex
    dump(folder / "armed.json", {"phase": phase, "token": token})
    return token


def hit(node_folder, phase, **observations):
    folder = Path(node_folder)
    try:
        armed = json.loads((folder / "armed.json").read_text())
    except FileNotFoundError:
        return
    if armed["phase"] != phase:
        return
    # Publish the matching PID and token before parking. Only the supervisor sends SIGKILL.
    (folder / "armed.json").unlink()
    dump(
        folder / (armed["token"] + ".hit"),
        {
            **armed,
            "pid": os.getpid(),
            "time_ns": time.monotonic_ns(),
            "observations": observations,
        },
    )
    while True:
        signal.pause()

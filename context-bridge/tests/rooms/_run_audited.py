"""Run `cb join` in this (child) process with an audit hook that records every write-like file operation.
argv: <fakebrain.json> <runner args...>. Prints one JSON line {rc, writes} to stderr at the end."""
import json
import os
import sys

WRITES = []


def hook(event, args):
    if event == "open":
        path, mode, flags = (list(args) + [None, None, None])[:3]
        wr = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND))
        if wr:
            WRITES.append(["open", str(path), str(mode)])
    elif event in ("os.remove", "os.rename", "os.replace", "os.mkdir", "os.rmdir", "os.truncate", "os.chmod", "os.symlink", "os.link", "shutil.rmtree", "os.utime"):
        WRITES.append([event, str(args[0])[:300]])


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fakebrain import FakeBrain  # noqa: E402
from contextbridge.rooms.client import RetryPolicy  # noqa: E402
from contextbridge.rooms.runner import main  # noqa: E402
import contextbridge.injection  # noqa: E402,F401  (import before the hook: .pyc writes are not the runner's)

# argv[1] == "-": the runner opens the real brain itself (--brain DIR); else a fakebrain.json
brain = None if sys.argv[1] == "-" else FakeBrain.from_file(sys.argv[1], spawn_probe=os.environ.get("E2_SPAWN_PROBE") == "1")
if brain is None:
    import contextbridge.brain  # noqa: F401  (imports before the hook)
    import contextbridge.backends.mock  # noqa: F401
sys.addaudithook(hook)
rc = main(sys.argv[2:], brain=brain, retry=RetryPolicy(attempts=3, backoff=0.05, timeout=3.0))
sys.stderr.write("\n" + json.dumps({"rc": rc, "writes": WRITES, "probe": brain.probe_outputs if brain else []}) + "\n")

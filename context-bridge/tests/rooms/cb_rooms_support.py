"""Helpers for tests/rooms (uniquely named: `from conftest import ...` would pick another folder's conftest when
pytest collects several test folders in one run)."""
import io
import threading

from contextbridge.rooms.client import RetryPolicy
from contextbridge.rooms.runner import main

FAST = dict(attempts=3, backoff=0.05, timeout=2.0)


class Run:
    def __init__(self, argv, brain, retry=None, ask_owner=None):
        self.argv, self.brain = argv, brain
        self.out, self.err = io.StringIO(), io.StringIO()
        self.rc = None
        self.retry = retry or RetryPolicy(**FAST)
        self.ask_owner = ask_owner
        self.t = threading.Thread(target=self._go, daemon=True)

    def _go(self):
        self.rc = main(self.argv, brain=self.brain, stdout=self.out, stderr=self.err, retry=self.retry,
                       ask_owner=self.ask_owner)

    def start(self):
        self.t.start()
        return self

    def join(self, timeout=30):
        self.t.join(timeout)
        assert not self.t.is_alive(), "runner did not finish"
        return self

    @property
    def stdout(self):
        return self.out.getvalue()

    @property
    def stderr(self):
        return self.err.getvalue()


def runner(srv, code, brain, name, *extra, wait=1, retry=None, brain_dir=None, ask_owner=None):
    argv = [code, "--server", srv.base, "--brain", str(brain_dir or "."), "--name", name, "--wait", str(wait), *extra]
    return Run(argv, brain, retry, ask_owner)

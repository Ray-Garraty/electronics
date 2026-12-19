"""One background thread that serializes every session operation.

The GUI never touches the serial transport itself. The controller submits each
operation here; the thread runs them one at a time, so a job, a probe and a
manual command can never race for the port or the journal (plan 007 D-9).
"""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable

Task = Callable[[], object]
DoneCallback = Callable[[object], None]
ErrorCallback = Callable[[Exception], None]


class _Submission:
    __slots__ = ("on_done", "on_error", "task")

    def __init__(
        self,
        task: Task,
        on_done: DoneCallback | None,
        on_error: ErrorCallback | None,
    ) -> None:
        self.task = task
        self.on_done = on_done
        self.on_error = on_error


class SerialWorker:
    """A single daemon thread with a FIFO task queue."""

    def __init__(self, name: str = "cnc-sender-worker") -> None:
        self._queue: queue.Queue[_Submission | None] = queue.Queue()
        self._thread = threading.Thread(target=self._loop, name=name, daemon=True)
        self._lock = threading.Lock()
        self._pending = 0
        self._started = False

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
        self._thread.start()

    def submit(
        self,
        task: Task,
        *,
        on_done: DoneCallback | None = None,
        on_error: ErrorCallback | None = None,
    ) -> None:
        with self._lock:
            if not self._started:
                raise RuntimeError("the serial worker is not running")
            self._pending += 1
            self._queue.put(_Submission(task, on_done, on_error))

    def stop(
        self,
        timeout: float = 5.0,
        *,
        cancel: Callable[[], None] | None = None,
        finalize: Callable[[], None] | None = None,
    ) -> None:
        with self._lock:
            if not self._started:
                return
            self._started = False
            dropped = 0
            while True:
                try:
                    item = self._queue.get_nowait()
                except queue.Empty:
                    break
                if item is not None:
                    dropped += 1
            self._pending -= dropped
            if finalize is not None:
                self._pending += 1
                self._queue.put(_Submission(finalize, None, None))
            self._queue.put(None)
        if cancel is not None:
            cancel()
        self._thread.join(timeout)

    @property
    def pending(self) -> int:
        with self._lock:
            return self._pending

    @property
    def busy(self) -> bool:
        return self.pending > 0

    @property
    def alive(self) -> bool:
        return self._thread.is_alive()

    def wait_idle(self, timeout: float = 5.0) -> bool:
        """Block until the queue is empty; return false on timeout. Tests only."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.busy:
                return True
            time.sleep(0.001)
        return not self.busy

    def _loop(self) -> None:
        while True:
            submission = self._queue.get()
            if submission is None:
                return
            result: object = None
            failure: Exception | None = None
            try:
                result = submission.task()
            except Exception as exc:
                failure = exc
            finally:
                with self._lock:
                    self._pending -= 1
            if failure is not None:
                if submission.on_error is not None:
                    submission.on_error(failure)
            elif submission.on_done is not None:
                submission.on_done(result)


__all__ = ["SerialWorker"]

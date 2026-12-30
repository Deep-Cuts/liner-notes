"""Background work: one queue per lane, one job at a time per lane.

Lanes keep unrelated work apart: a long history sync ("wiki") never delays
a file going to a handheld ("device"), and reads a person is waiting on
("wiki-now": a game page opening, a pin) never wait behind the sync. Lanes
only decide what runs; how fast Wikimedia is asked is the shared gate's
business (``wiki.client.Gate``), so two wiki lanes are still one stream. A
job of the same name that is already queued or running is not queued twice.
"""

from __future__ import annotations

import itertools
import queue
import threading
import time
import traceback


class Job:
    _ids = itertools.count(1)

    def __init__(self, lane: str, name: str, title: str, fn, key: str = ""):
        self.id = next(self._ids)
        self.key = key  # the game it is about, if any, so the page can refresh it
        self.lane = lane
        self.name = name
        self.title = title
        self.fn = fn
        self.state = "queued"
        self.progress = ""
        self.result = None
        self.error = ""
        self.created = time.time()
        self.started = None
        self.finished = None
        self.stop = threading.Event()
        self.pause = None  # () -> (why, until) while the running job waits, else None

    def view(self) -> dict:
        return {"id": self.id, "lane": self.lane, "name": self.name, "title": self.title,
                "key": self.key, "state": self.state, "progress": self.progress, "error": self.error,
                **self._pause(),
                "created": self.created, "started": self.started, "finished": self.finished,
                "result": self.result if isinstance(self.result, (dict, list, str, int)) else None}

    def _pause(self) -> dict:
        """Why the job waits, in words, and until when (epoch seconds): the
        page writes the time in the reader's own time zone."""
        why, until = "", None
        if self.pause is not None and self.state == "running":
            try:
                why, until = self.pause() or ("", None)
            except Exception:  # a note must never break the jobs list
                why, until = "", None
        return {"pause": why, "pause_until": until}


class Runner:
    def __init__(self, store=None, keep: int = 50):
        self.store = store
        self.keep = keep
        self._lock = threading.Lock()
        self._queues: dict[str, queue.Queue] = {}
        self._jobs: list[Job] = []

    def submit(self, lane: str, name: str, title: str, fn, key: str = "") -> Job:
        """Queue fn(job). Returns the existing job if one of that name is pending."""
        with self._lock:
            for j in self._jobs:
                if j.name == name and j.state in ("queued", "running") and not j.stop.is_set():
                    return j
            job = Job(lane, name, title, fn, key)
            self._jobs.append(job)
            self._jobs = [j for j in self._jobs if j.state in ("queued", "running")] + \
                [j for j in self._jobs if j.state not in ("queued", "running")][-self.keep:]
            q = self._queues.get(lane)
            if q is None:
                q = self._queues[lane] = queue.Queue()
                threading.Thread(target=self._work, args=(q,), daemon=True,
                                 name=f"jobs-{lane}").start()
        q.put(job)
        return job

    def _work(self, q: queue.Queue):
        while True:
            job: Job = q.get()
            if job.stop.is_set():
                job.state = "stopped"
                job.finished = time.time()
                continue
            job.state = "running"
            job.started = time.time()
            # The final state goes up last, so "finished" means every write
            # the job makes (its log line too) has happened.
            try:
                job.result = job.fn(job)
                final = "stopped" if job.stop.is_set() else "done"
            except Exception as e:  # report, keep the lane alive
                final = "stopped" if job.stop.is_set() else "failed"
                job.error = str(e) or e.__class__.__name__
                if self.store is not None and final == "failed":
                    self._log(f"{job.title} failed: {job.error}\n" + traceback.format_exc(limit=3))
            if self.store is not None and final == "done":
                self._log(f"{job.title}: done")
            job.finished = time.time()
            job.state = final

    def _log(self, message: str) -> None:
        try:
            self.store.log("job", message)
        except Exception:  # a log line must never take the lane down
            pass

    def list(self) -> list[dict]:
        with self._lock:
            return [j.view() for j in reversed(self._jobs)]

    def get(self, job_id: int) -> Job | None:
        with self._lock:
            return next((j for j in self._jobs if j.id == job_id), None)

    def pending(self, key: str, lane: str) -> Job | None:
        """A queued or running job in `lane` about this game, if there is one."""
        with self._lock:
            return next((j for j in self._jobs if key and j.key == key and j.lane == lane
                         and j.state in ("queued", "running") and not j.stop.is_set()), None)

    def queued(self, lane: str) -> list[Job]:
        """Jobs waiting to start in `lane`, oldest first."""
        with self._lock:
            return [j for j in self._jobs if j.lane == lane and j.state == "queued"
                    and not j.stop.is_set()]

    def cancel(self, job_id: int) -> bool:
        j = self.get(job_id)
        if not j or j.state not in ("queued", "running"):
            return False
        j.stop.set()
        return True

    def drain(self, timeout: float = 10) -> bool:
        """Stop every job and wait until none is queued or running: whatever a job writes is
        written before its owner goes away. False if one is still at it after `timeout` seconds."""
        with self._lock:
            for j in self._jobs:
                if j.state in ("queued", "running"):
                    j.stop.set()
        end = time.monotonic() + timeout
        while self.busy():
            if time.monotonic() > end:
                return False
            time.sleep(0.01)
        return True

    def going(self, lane: str) -> bool:
        """Whether `lane` has a job that wasn't told to stop. One that was may take a while to end, and
        a job started now waits its turn behind it."""
        with self._lock:
            return any(j.lane == lane and j.state in ("queued", "running") and not j.stop.is_set()
                       for j in self._jobs)

    def busy(self, lane: str | None = None) -> bool:
        with self._lock:
            return any(j.state in ("queued", "running") and (lane is None or j.lane == lane)
                       for j in self._jobs)

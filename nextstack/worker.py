"""Run registered background handlers, one job at a time per worker process."""

import argparse
import logging
import os
import re
import signal
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, nullcontext
from importlib import import_module
from threading import Event, Thread

import psycopg

from nextstack.jobs import Job, claim, extend, settle

logger = logging.getLogger(__name__)
Publish = Callable[[psycopg.Connection], None]
Handler = Callable[[Job], Publish | AbstractContextManager[Publish] | None]


class JobFailure(Exception):
    """Report a stable error code without storing exception text or job input."""

    def __init__(self, code: str, *, retry: bool = True):
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,79}", code):
            raise ValueError("Use a short machine-readable job error code")
        self.code = code
        self.retry = retry
        super().__init__(code)


class SupersededJob(Exception):
    """The source was removed or a newer version made this job obsolete."""


class Worker:
    def __init__(self, database_url: str, queue: str, handlers: Mapping[str, Handler], *, lease_seconds: int = 60):
        if not handlers or any(not callable(handler) for handler in handlers.values()):
            raise ValueError("Register at least one callable background handler")
        if not 1 <= lease_seconds <= 3600:
            raise ValueError("Lease length must be between 1 and 3600 seconds")
        self.database_url = database_url
        self.queue = queue
        self.handlers = dict(handlers)
        self.lease_seconds = lease_seconds

    def connect(self):
        return psycopg.connect(self.database_url, connect_timeout=5, options="-c statement_timeout=10000")

    def heartbeat(self, job: Job, done: Event):
        interval = self.lease_seconds / 3
        while not done.wait(interval):
            try:
                with self.connect() as db:
                    if not extend(db, job, self.lease_seconds):
                        return
            except psycopg.Error:
                logger.warning("Unable to extend lease for job %s", job.id)

    def finish(self, job: Job, outcome: str, reason: str | None = None, publish: Publish | None = None):
        with self.connect() as db:
            if not settle(db, job, outcome, reason):
                logger.info("Lease lost for job %s", job.id)
                return
            if publish is not None:
                publish(db)

    def run_once(self) -> bool:
        with self.connect() as db:
            job = claim(db, self.queue, list(self.handlers), self.lease_seconds)
        if job is None:
            return False
        done = Event()
        heartbeat = Thread(target=self.heartbeat, args=(job, done), daemon=True)
        heartbeat.start()
        try:
            result = self.handlers[job.kind](job)
            # A staged handler can retain its temporary files through publication and clean up on lease loss.
            with result if isinstance(result, AbstractContextManager) else nullcontext(result) as publish:
                self.finish(job, "succeeded", publish=publish)
        except SupersededJob:
            self.finish(job, "superseded")
        except JobFailure as error:
            self.finish(job, "retry" if error.retry else "failed", reason=error.code)
        except Exception as error:
            logger.warning("Background job %s failed (%s)", job.id, type(error).__name__)
            self.finish(job, "retry", reason="handler_error")
        finally:
            done.set()
            heartbeat.join()
        return True

    def run(self, stop: Event, poll_seconds: float):
        while not stop.is_set():
            try:
                if self.run_once():
                    continue
            except psycopg.Error as error:
                logger.warning("Queue connection failed (%s)", type(error).__name__)
            stop.wait(poll_seconds)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queue", required=True)
    parser.add_argument("--handlers", required=True, help="Trusted local Python module exporting HANDLERS")
    parser.add_argument("--lease-seconds", type=int, default=60)
    parser.add_argument("--poll-seconds", type=float, default=2)
    args = parser.parse_args()
    if not 0.1 <= args.poll_seconds <= 60:
        parser.error("--poll-seconds must be between 0.1 and 60")
    logging.basicConfig(level=logging.INFO)
    worker = Worker(
        os.environ["BLACKLODGE_WORKER_DATABASE_URL"],
        args.queue,
        import_module(args.handlers).HANDLERS,
        lease_seconds=args.lease_seconds,
    )
    stop = Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: stop.set())
    worker.run(stop, args.poll_seconds)


if __name__ == "__main__":
    # Use the same exception classes as handlers imported through nextstack.worker.
    from nextstack.worker import main as run

    run()

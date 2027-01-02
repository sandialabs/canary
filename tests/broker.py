# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""The process that starts a session's jobs."""

import os
import pickle
import select
import signal
import time
from multiprocessing import Pipe
from multiprocessing.connection import wait
from typing import Any
from typing import cast

import pytest

from _canary import config
from _canary.execution.broker import Broker
from _canary.execution.broker import JobEvents
from _canary.util import multiprocessing as mp


class _Job:
    def __init__(self, id: str) -> None:
        self.id = id


def sleep(job, queue, seconds: float = 0.0, **kwargs) -> None:
    queue.put({"event": "pid", "pid": os.getpid()})
    time.sleep(seconds)


def die(job, queue, **kwargs) -> None:
    os.kill(os.getpid(), signal.SIGKILL)


@pytest.fixture
def start(monkeypatch):
    brokers, queues = [], []

    def _start(executor) -> Broker:
        queues.append(mp.Queue(-1, ctx=mp.get_context("spawn")))
        brokers.append(Broker(executor, queues[-1], config.snapshot()))
        return brokers[-1]

    yield _start
    for broker in brokers:
        if not broker.events.closed:
            broker.stop()


def events_until_exit(broker: Broker, n: int = 1) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    while sum(e["event"] == "job_exited" for e in events) < n:
        assert wait([broker.events], timeout=30.0)
        events.append(broker.events.recv())
    return events


def test_each_job_has_a_process_of_its_own_and_says_when_it_ends(start):
    broker = start(sleep)
    for i in range(8):
        broker.start_job(cast(Any, _Job(str(i))), {}, kill_after=60.0)
    events = events_until_exit(broker, 8)
    assert len({e["pid"] for e in events if e["event"] == "pid"}) == 8
    for i in range(8):
        mine = [e for e in events if e["job_id"] == str(i)]
        assert [e["event"] for e in mine] == ["pid", "job_finished", "job_exited"]
        assert mine[-1]["exitcode"] == 0


def test_a_killed_job_exits_without_finishing(start):
    broker = start(die)
    broker.start_job(cast(Any, _Job("a")), {}, kill_after=60.0)
    (event,) = events_until_exit(broker)
    assert event["exitcode"] == -signal.SIGKILL and not event["overdue"]


def test_an_overdue_job_is_stopped(start):
    broker = start(sleep)
    began = time.monotonic()
    broker.start_job(cast(Any, _Job("a")), {"seconds": 60.0}, kill_after=0.5)
    assert events_until_exit(broker)[-1]["overdue"]
    assert time.monotonic() - began < 30.0


def test_stopping_the_broker_ends_its_jobs(start):
    broker = start(sleep)
    broker.start_job(cast(Any, _Job("a")), {"seconds": 60.0}, kill_after=100.0)
    assert wait([broker.events], timeout=30.0)
    pid = broker.events.recv()["pid"]
    broker.stop()
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_an_event_too_large_to_write_at_once_is_not_sent():
    reader, writer = Pipe(duplex=False)
    events = JobEvents(writer, "a")
    events.put({"event": "job_updated", "detail": "x" * select.PIPE_BUF})
    events.put({"event": "job_updated", "detail": "y"})
    assert pickle.loads(reader.recv_bytes())["detail"] == "y"

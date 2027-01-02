# Copyright NTESS. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: MIT
"""The process that starts a session's jobs."""

import os
import pickle
import select
import signal
import struct
import time
from multiprocessing import Pipe
from multiprocessing.connection import wait
from pathlib import Path
from typing import Any
from typing import cast

import pytest

from _canary import config
from _canary.execution.broker import Broker
from _canary.execution.broker import JobEvents
from _canary.execution.broker import _kill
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
    # The broker's process imports this module, by the name pytest gave it.
    monkeypatch.syspath_prepend(Path(__file__).parents[1])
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
        broker.start_job(cast(Any, _Job(str(i))), {}, stop_after=60.0)
    events = events_until_exit(broker, 8)
    assert len({e["pid"] for e in events if e["event"] == "pid"}) == 8
    for i in range(8):
        mine = [e for e in events if e["job_id"] == str(i)]
        assert [e["event"] for e in mine] == ["pid", "job_finished", "job_exited"]
        assert mine[-1]["exitcode"] == 0


def test_a_killed_job_exits_without_finishing(start):
    broker = start(die)
    broker.start_job(cast(Any, _Job("a")), {}, stop_after=60.0)
    (event,) = events_until_exit(broker)
    assert event["exitcode"] == -signal.SIGKILL and not event["overdue"]


def test_an_overdue_job_is_stopped(start):
    broker = start(sleep)
    began = time.monotonic()
    broker.start_job(cast(Any, _Job("a")), {"seconds": 60.0}, stop_after=0.5)
    assert events_until_exit(broker)[-1]["overdue"]
    assert time.monotonic() - began < 30.0


def test_stopping_the_broker_ends_its_jobs(start):
    broker = start(sleep)
    broker.start_job(cast(Any, _Job("a")), {"seconds": 60.0}, stop_after=100.0)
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


def _ignore_sigterm(ready) -> None:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    ready.send(None)
    time.sleep(60.0)


def test_multiprocessing_sees_that_a_process_was_killed():
    reader, writer = Pipe(duplex=False)
    proc = cast(Any, mp.get_context("fork")).Process(target=_ignore_sigterm, args=(writer,))
    proc.start()
    reader.recv()
    _kill(proc)
    proc.join(timeout=5.0)
    assert proc.exitcode == -signal.SIGKILL


def chatter(job, queue, **kwargs) -> None:
    for _ in range(4):
        queue.put({"event": "job_updated", "detail": "x" * 100})


def test_jobs_can_be_sent_while_their_events_wait_to_be_read(start):
    broker = start(chatter)
    for i in range(300):
        broker.start_job(cast(Any, _Job(str(i))), {"padding": "x" * 20000}, stop_after=60.0)
    events = events_until_exit(broker, 300)
    # Each is whole, though the jobs wrote them at the same time.
    assert sum(e["event"] == "job_updated" and e["detail"] == "x" * 100 for e in events) == 1200


def test_the_broker_ends_if_canary_dies_while_sending(start):
    broker = start(sleep)
    broker.start_job(cast(Any, _Job("a")), {"seconds": 60.0}, stop_after=100.0)
    assert wait([broker.events], timeout=30.0)
    os.write(broker._requests.fileno(), struct.pack("!i", 1000) + b"part of a request")
    broker._unsent.put(None)
    broker.process.join(timeout=20.0)
    assert not broker.process.is_alive()

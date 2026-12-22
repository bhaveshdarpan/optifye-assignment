import threading
import time
from collections import namedtuple

import cv2
import numpy as np
import pytest
from kafka import TopicPartition

import consumer
from consumer import BatchConsumer, PermanentError, TemporaryError, process_batch

Record = namedtuple("Record", "topic partition offset timestamp headers value")
JPEG = cv2.imencode(".jpg", np.zeros((64, 64, 3), np.uint8))[1].tobytes()
NO_BOXES = {"boxes": []}


def records(count, partition=0, start=0, value=JPEG):
    headers = [("stream_id", b"demo"), ("captured_at", b"1766361600000")]
    return [Record("t", partition, start + i, 0, headers, value) for i in range(count)]


class FakeS3:
    def __init__(self):
        self.keys = []

    def put_object(self, **kwargs):
        self.keys.append(kwargs["Key"])


class FakeKafka:
    def __init__(self, polls):
        self.polls, self.commits, self.paused = list(polls), [], set()

    def poll(self, **_): return self.polls.pop(0) if self.polls else {}
    def commit(self, offsets): self.commits += [(tp.partition, o.offset) for tp, o in offsets.items()]
    def pause(self, tp): self.paused.add(tp)
    def resume(self, tp): self.paused.discard(tp)
    def assignment(self): return set()


def step_until(batches, condition):
    deadline = time.time() + 5
    while not condition():
        assert time.time() < deadline
        batches.step()


def test_key_depends_only_on_the_batch():
    assert consumer.s3_key(records(1, 2, 50)[0]) == "annotated/demo/2025-12-22/p2-o000000000050.jpg"


def test_temporary_errors_are_retried(monkeypatch):
    outcomes = [TemporaryError("a"), TemporaryError("b"), [NO_BOXES] * 25]

    def infer(_frames):
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(consumer, "call_inference", infer)
    s3 = FakeS3()
    process_batch(records(25), s3, sleep=lambda _: None)
    assert len(s3.keys) == 1


def test_exhausted_retries_raise(monkeypatch):
    def infer(_frames): raise TemporaryError("down")
    monkeypatch.setattr(consumer, "call_inference", infer)
    with pytest.raises(TemporaryError):
        process_batch(records(25), FakeS3(), sleep=lambda _: None)


def test_permanent_error_is_skipped(monkeypatch):
    def infer(_frames): raise PermanentError("bad request")
    monkeypatch.setattr(consumer, "call_inference", infer)
    s3 = FakeS3()
    process_batch(records(25), s3)
    assert s3.keys == []


def test_annotation_uses_the_matching_frame():
    box = dict(x1=5, y1=30, x2=60, y2=60, class_id=1, class_name="car", confidence=0.9)
    image = consumer.annotate([b"corrupt", JPEG], [NO_BOXES, {"boxes": [box]}])
    assert cv2.imdecode(np.frombuffer(image, np.uint8), 1).max() > 100


def test_commit_only_after_processing_and_only_full_batches():
    tp, release, sizes = TopicPartition("t", 0), threading.Event(), []

    def process(batch):
        sizes.append(len(batch))
        release.wait(5)

    kafka = FakeKafka([{tp: records(30)}])
    batches = BatchConsumer(kafka, process, threading.Event())
    batches.step()
    batches.step()
    assert kafka.commits == [] and tp in kafka.paused
    release.set()
    step_until(batches, lambda: kafka.commits)
    batches.step()
    assert kafka.commits == [(0, 25)] and sizes == [25] and not kafka.paused
    assert len(batches.buffers[tp]) == 5


def test_partitions_are_processed_in_parallel():
    barrier = threading.Barrier(3, timeout=5)  # passes only if 3 batches run at once
    kafka = FakeKafka([{TopicPartition("t", p): records(25, p)} for p in range(3)])
    batches = BatchConsumer(kafka, lambda _: barrier.wait(), threading.Event())
    step_until(batches, lambda: len(kafka.commits) == 3)


def test_failed_batch_is_not_committed():
    def process(_batch): raise TemporaryError("down")
    kafka = FakeKafka([{TopicPartition("t", 0): records(25)}])
    batches = BatchConsumer(kafka, process, threading.Event())
    with pytest.raises(TemporaryError):
        step_until(batches, lambda: False)
    assert kafka.commits == []


def test_rebalance_drops_uncommitted_work():
    kafka = FakeKafka([{TopicPartition("t", 0): records(30)}])
    batches = BatchConsumer(kafka, lambda _: None, threading.Event())
    batches.step()
    batches.on_partitions_revoked([])
    batches.step()
    assert kafka.commits == [] and not batches.buffers

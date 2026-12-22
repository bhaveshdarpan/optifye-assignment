import threading

import numpy as np
from kafka.errors import KafkaTimeoutError

import publisher
from publisher import FramePublisher, FrameSampler, partition_index


def test_blocks_of_25_share_a_partition_and_rotate():
    partitions = [partition_index(seq, 3, 25) for seq in range(100)]
    assert partitions == [0] * 25 + [1] * 25 + [2] * 25 + [0] * 25


def test_sampler_reduces_rate():
    sampler = FrameSampler(fps=5)
    assert sum(sampler.is_due(i / 25) for i in range(250)) == 50


def test_sampler_does_not_burst_after_a_stall():
    sampler = FrameSampler(fps=5)
    sampler.is_due(0)
    assert [sampler.is_due(t) for t in (10, 10.04, 10.08, 10.2)] == [True, False, False, True]


def test_frame_is_dropped_when_kafka_is_unavailable():
    class DeadProducer:
        def partitions_for(self, _topic):
            raise KafkaTimeoutError()

    pub = FramePublisher(DeadProducer(), threading.Event())
    pub.publish(np.zeros((8, 8, 3), np.uint8), 0)
    assert (pub.dropped, pub.frame_seq) == (1, 0)


def test_message_is_a_jpeg_with_headers(monkeypatch):
    calls = []

    class Future:
        def add_callback(self, _): return self
        def add_errback(self, _): return self

    class Producer:
        def partitions_for(self, _topic): return {2, 0, 1}
        def send(self, topic, **kwargs):
            calls.append(kwargs)
            return Future()

    pub = FramePublisher(Producer(), threading.Event())
    pub.frame_seq = 25
    pub.publish(np.zeros((8, 8, 3), np.uint8), 1.5)
    assert calls[0]["value"][:2] == b"\xff\xd8"
    assert calls[0]["partition"] == 1
    assert dict(calls[0]["headers"]) == {
        "stream_id": publisher.STREAM_ID.encode(), "frame_seq": b"25", "captured_at": b"1500"}

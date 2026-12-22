"""Reads an RTSP stream and publishes one Kafka message per sampled frame."""
import logging
import os
import signal
import threading
import time

import cv2
from kafka import KafkaProducer
from kafka.errors import KafkaError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logging.getLogger("kafka").setLevel(logging.WARNING)
logger = logging.getLogger("publisher")

RTSP_URL = os.getenv("RTSP_URL", "rtsp://localhost:8554/media")
KAFKA_BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP", "").strip()
KAFKA_TOPIC = os.getenv("KAFKA_TOPIC", "video-frames-demo")
# SSL for MSK, PLAINTEXT for a local broker
KAFKA_SECURITY_PROTOCOL = os.getenv("KAFKA_SECURITY_PROTOCOL", "SSL")
STREAM_ID = os.getenv("STREAM_ID", "demo")
BATCH_SIZE = int(os.getenv("BATCH_SIZE", "25"))
FPS = float(os.getenv("FPS", "5"))
JPEG_QUALITY = 85

# Checked by the Kubernetes probes
ALIVE_FILE = "/tmp/alive"
LAST_SENT_FILE = "/tmp/last_sent"

# Must be set before OpenCV opens the stream
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")


def touch(path):
    with open(path, "w"):
        pass


def partition_index(frame_seq, partition_count, batch_size=BATCH_SIZE):
    """Keep each block of batch_size frames together, rotating blocks over the partitions."""
    return (frame_seq // batch_size) % partition_count


class FrameSampler:
    """Selects frames at the target rate from a stream that is read at full speed."""

    def __init__(self, fps):
        self.interval = 1.0 / fps
        self.next_due = None

    def is_due(self, now):
        if self.next_due is None or now - self.next_due > 1.0:
            self.next_due = now  # first frame, or the stream stalled: do not send a catch-up burst
        if now < self.next_due:
            return False
        self.next_due += self.interval
        return True


class FramePublisher:
    def __init__(self, producer, stop):
        self.producer = producer
        self.stop = stop
        self.frame_seq = 0
        self.sent = 0
        self.dropped = 0

    def connect(self):
        """Open the stream, retrying with backoff. Returns None when stopping."""
        delay = 1
        while not self.stop.is_set():
            touch(ALIVE_FILE)
            logger.info("Connecting to %s", RTSP_URL)
            cap = cv2.VideoCapture(
                RTSP_URL,
                cv2.CAP_FFMPEG,
                [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 5000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 5000],
            )
            if cap.isOpened():
                logger.info("Stream opened")
                return cap
            cap.release()
            logger.warning("Stream unavailable, retrying in %ss", delay)
            self.stop.wait(delay)
            delay = min(delay * 2, 30)
        return None

    def _on_sent(self, _metadata):
        self.sent += 1
        touch(LAST_SENT_FILE)
        if self.sent % 100 == 0:
            logger.info("Sent %d frames, dropped %d", self.sent, self.dropped)

    def _on_error(self, error):
        self.dropped += 1
        logger.error("Frame dropped: %r", error)

    def publish(self, frame, captured_at):
        ok, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
        if not ok:
            self._on_error("JPEG encoding failed")
            return
        try:
            partitions = sorted(self.producer.partitions_for(KAFKA_TOPIC))
            self.producer.send(
                KAFKA_TOPIC,
                value=jpeg.tobytes(),
                headers=[
                    ("stream_id", STREAM_ID.encode()),
                    ("frame_seq", str(self.frame_seq).encode()),
                    ("captured_at", str(int(captured_at * 1000)).encode()),
                ],
                partition=partitions[partition_index(self.frame_seq, len(partitions))],
            ).add_callback(self._on_sent).add_errback(self._on_error)
        except KafkaError as error:
            # Kafka unreachable or send buffer full. This is live video, so drop the frame.
            self._on_error(error)
            return
        self.frame_seq += 1

    def run(self):
        sampler = FrameSampler(FPS)
        cap = self.connect()
        while cap is not None and not self.stop.is_set():
            touch(ALIVE_FILE)
            ok, frame = cap.read()
            if not ok:
                logger.warning("Stream lost, reconnecting")
                cap.release()
                self.stop.wait(1)
                cap = self.connect()
                continue
            if sampler.is_due(time.monotonic()):
                self.publish(frame, time.time())
        if cap is not None:
            cap.release()


def create_producer():
    return KafkaProducer(
        bootstrap_servers=KAFKA_BOOTSTRAP.split(","),
        security_protocol=KAFKA_SECURITY_PROTOCOL,
        acks="all",
        retries=5,
        max_in_flight_requests_per_connection=1,  # keeps frames in order when a send is retried
        linger_ms=10,
        max_block_ms=2000,
    )


def main():
    if not KAFKA_BOOTSTRAP:
        raise SystemExit("Missing required environment variable: KAFKA_BOOTSTRAP")
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())

    producer = create_producer()
    publisher = FramePublisher(producer, stop)
    try:
        publisher.run()
    finally:
        producer.close(timeout=10)
        logger.info("Stopped. Sent %d frames, dropped %d", publisher.sent, publisher.dropped)


if __name__ == "__main__":
    main()

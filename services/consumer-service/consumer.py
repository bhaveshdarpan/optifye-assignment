"""Groups Kafka frames into batches, calls inference, and uploads one annotated image per batch.

Each partition has at most one batch in flight. Its offsets are committed only after the S3
upload, and the S3 key depends only on the batch, so reprocessing after a crash is harmless.
"""
import base64
import logging
import os
import signal
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timezone

import boto3
import cv2
import httpx
import numpy as np
from botocore.exceptions import BotoCoreError, ClientError
from kafka import ConsumerRebalanceListener, KafkaConsumer
from kafka.errors import CommitFailedError
from kafka.structs import OffsetAndMetadata

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
for noisy in ("kafka", "httpx"):
    logging.getLogger(noisy).setLevel(logging.WARNING)
logger = logging.getLogger("consumer")

KAFKA_BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP", "").strip()
KAFKA_TOPIC = os.getenv("KAFKA_TOPIC", "video-frames-demo")
KAFKA_CONSUMER_GROUP = os.getenv("KAFKA_CONSUMER_GROUP", "inference-consumer-group")
# SSL for MSK, PLAINTEXT for a local broker
KAFKA_SECURITY_PROTOCOL = os.getenv("KAFKA_SECURITY_PROTOCOL", "SSL")
INFERENCE_URL = os.getenv("INFERENCE_URL", "http://inference-service:8000").rstrip("/")
S3_BUCKET = os.getenv("S3_BUCKET", "").strip()
AWS_REGION = os.getenv("AWS_REGION", "ap-south-1")
BATCH_SIZE = int(os.getenv("BATCH_SIZE", "25"))
# Match the topic's partition count and KEDA's maxReplicaCount
MAX_PARALLEL_BATCHES = int(os.getenv("MAX_PARALLEL_BATCHES", "3"))
HTTP_TIMEOUT = float(os.getenv("INFERENCE_HTTP_TIMEOUT", "60"))
CONFIDENCE_THRESHOLD = float(os.getenv("CONFIDENCE_THRESHOLD", "0.5"))
MAX_ATTEMPTS = 5
SHUTDOWN_TIMEOUT = 60

# Checked by the Kubernetes probes
ALIVE_FILE = "/tmp/alive"
READY_FILE = "/tmp/ready"

COLORS = [
    (255, 0, 0), (0, 255, 0), (0, 0, 255),
    (255, 255, 0), (255, 0, 255), (0, 255, 255),
    (128, 0, 0), (0, 128, 0), (0, 0, 128),
]


class PermanentError(Exception):
    """The batch can never succeed, so it is skipped."""


class TemporaryError(Exception):
    """Worth retrying."""


def touch(path):
    with open(path, "w"):
        pass


def draw_boxes(image, boxes):
    for box in boxes:
        if box["confidence"] < CONFIDENCE_THRESHOLD:
            continue
        x1, y1, x2, y2 = (int(box[k]) for k in ("x1", "y1", "x2", "y2"))
        color = COLORS[box["class_id"] % len(COLORS)]
        label = f"{box['class_name']}: {box['confidence']:.2f}"
        (width, height), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 1)
        top = max(y1, height + 10)  # keep the label inside the image
        cv2.rectangle(image, (x1, y1), (x2, y2), color, 2)
        cv2.rectangle(image, (x1, top - height - 10), (x1 + width, top), color, -1)
        cv2.putText(image, label, (x1, top - 5), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
    return image


def call_inference(frames):
    payload = {"frames": [base64.b64encode(frame).decode() for frame in frames]}
    try:
        # A new connection per batch: kept-alive connections would pin traffic to old pods.
        response = httpx.post(f"{INFERENCE_URL}/infer", json=payload, timeout=HTTP_TIMEOUT)
    except httpx.TransportError as error:
        raise TemporaryError(f"inference unreachable: {error!r}") from error
    if response.status_code >= 500 or response.status_code in (408, 429):
        raise TemporaryError(f"inference returned {response.status_code}")
    if response.status_code != 200:
        raise PermanentError(f"inference returned {response.status_code}: {response.text[:200]}")
    predictions = response.json()["predictions"]
    if len(predictions) != len(frames):
        raise PermanentError(f"{len(predictions)} predictions for {len(frames)} frames")
    return predictions


def s3_key(record):
    headers = {key: value.decode() for key, value in record.headers}
    captured_ms = int(headers.get("captured_at", record.timestamp))
    day = datetime.fromtimestamp(captured_ms / 1000, timezone.utc).strftime("%Y-%m-%d")
    stream = headers.get("stream_id", record.topic)
    return f"annotated/{stream}/{day}/p{record.partition}-o{record.offset:012d}.jpg"


def annotate(frames, predictions):
    """Annotate the first frame that can be decoded."""
    for frame, prediction in zip(frames, predictions):
        image = cv2.imdecode(np.frombuffer(frame, np.uint8), cv2.IMREAD_COLOR) if frame else None
        if image is not None:
            _, jpeg = cv2.imencode(".jpg", draw_boxes(image, prediction["boxes"]))
            return jpeg.tobytes()
    raise PermanentError("no frame in the batch could be decoded")


def upload(s3, key, body, metadata):
    try:
        s3.put_object(Bucket=S3_BUCKET, Key=key, Body=body, ContentType="image/jpeg", Metadata=metadata)
    except (BotoCoreError, ClientError) as error:
        raise TemporaryError(f"S3 upload failed: {error}") from error


def process_batch(records, s3, sleep=time.sleep):
    """Run one batch to completion. Raises TemporaryError once retries are exhausted."""
    key = s3_key(records[0])
    frames = [record.value or b"" for record in records]
    predictions = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            if predictions is None:
                predictions = call_inference(frames)
            detections = sum(len(p["boxes"]) for p in predictions)
            upload(s3, key, annotate(frames, predictions),
                   {"frame_count": str(len(frames)), "detections": str(detections)})
            logger.info("Uploaded %s (%d frames, %d detections)", key, len(frames), detections)
            return
        except PermanentError as error:
            logger.error("Skipping batch %s: %s", key, error)
            return
        except TemporaryError as error:
            logger.warning("Batch %s, attempt %d of %d: %s", key, attempt, MAX_ATTEMPTS, error)
            if attempt == MAX_ATTEMPTS:
                raise
            sleep(2 ** (attempt - 1))


class BatchConsumer(ConsumerRebalanceListener):
    """Only the main thread touches the Kafka consumer. Worker threads run process_batch."""

    def __init__(self, consumer, process, stop):
        self.consumer = consumer
        self.process = process
        self.stop = stop
        self.buffers = {}
        self.in_flight = {}  # partition -> (future, offset to commit)
        self.executor = ThreadPoolExecutor(MAX_PARALLEL_BATCHES)

    def on_partitions_revoked(self, revoked):
        # Nothing here was committed, so the next owner reads these frames again.
        self.buffers.clear()
        self.in_flight.clear()

    def on_partitions_assigned(self, assigned):
        logger.info("Assigned partitions %s", sorted(tp.partition for tp in assigned))

    def collect_finished(self):
        for partition, (future, next_offset) in list(self.in_flight.items()):
            if not future.done():
                continue
            future.result()  # retries exhausted: exit without committing, so the pod restarts
            del self.in_flight[partition]
            try:
                self.consumer.commit({partition: OffsetAndMetadata(next_offset, "", -1)})
            except CommitFailedError:
                logger.warning("Partition %s was reassigned, batch will be reprocessed", partition)
                continue
            self.consumer.resume(partition)

    def start_ready(self):
        for partition, buffer in self.buffers.items():
            if partition in self.in_flight or len(buffer) < BATCH_SIZE:
                continue
            batch = buffer[:BATCH_SIZE]
            del buffer[:BATCH_SIZE]
            self.in_flight[partition] = (self.executor.submit(self.process, batch), batch[-1].offset + 1)
            self.consumer.pause(partition)

    def step(self):
        for partition, records in self.consumer.poll(timeout_ms=200, max_records=BATCH_SIZE).items():
            self.buffers.setdefault(partition, []).extend(records)
        self.collect_finished()
        self.start_ready()
        touch(ALIVE_FILE)
        if self.consumer.assignment():
            touch(READY_FILE)

    def run(self):
        try:
            while not self.stop.is_set():
                self.step()
            logger.info("Stopping, finishing %d batches", len(self.in_flight))
            wait([future for future, _ in self.in_flight.values()], timeout=SHUTDOWN_TIMEOUT)
            self.collect_finished()
        finally:
            self.executor.shutdown(wait=False, cancel_futures=True)
            self.consumer.close(autocommit=False)


def create_consumer():
    return KafkaConsumer(
        bootstrap_servers=KAFKA_BOOTSTRAP.split(","),
        group_id=KAFKA_CONSUMER_GROUP,
        security_protocol=KAFKA_SECURITY_PROTOCOL,
        enable_auto_commit=False,
        auto_offset_reset="earliest",
        metadata_max_age_ms=30000,  # notice a newly created topic quickly
    )


def main():
    missing = [name for name in ("KAFKA_BOOTSTRAP", "S3_BUCKET") if not globals()[name]]
    if missing:
        raise SystemExit(f"Missing required environment variables: {', '.join(missing)}")
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())

    s3 = boto3.client("s3", region_name=AWS_REGION)
    consumer = create_consumer()
    batches = BatchConsumer(consumer, lambda records: process_batch(records, s3), stop)
    consumer.subscribe([KAFKA_TOPIC], listener=batches)
    logger.info("Consuming %s, inference at %s, uploading to %s", KAFKA_TOPIC, INFERENCE_URL, S3_BUCKET)
    batches.run()


if __name__ == "__main__":
    main()

"""Object detection service: YOLOv8n on ONNX Runtime, CPU only."""
import ast
import base64
import binascii
import logging
import os
import threading
from contextlib import asynccontextmanager
from typing import List, Optional

import cv2
import numpy as np
import onnxruntime as ort
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("inference")

MODEL_PATH = os.getenv("MODEL_PATH", "yolov8n.onnx")
MAX_FRAMES = int(os.getenv("MAX_FRAMES", "32"))
# Match the container's CPU limit. ONNX Runtime would otherwise use every core of the node.
THREADS = int(os.getenv("INFERENCE_THREADS", "1"))
INPUT_SIZE = 640
STRIDE = 32
CONFIDENCE = 0.25
IOU = 0.7


class Detector:
    def __init__(self, path):
        options = ort.SessionOptions()
        options.intra_op_num_threads = THREADS
        self.session = ort.InferenceSession(path, options, providers=["CPUExecutionProvider"])
        self.input_name = self.session.get_inputs()[0].name
        self.names = ast.literal_eval(self.session.get_modelmeta().custom_metadata_map["names"])

    def detect(self, image):
        # Letterbox: fit the longer side to 640, keep the aspect ratio, and pad with grey only up
        # to a multiple of 32. A widescreen frame needs far fewer pixels than a 640x640 square.
        height, width = image.shape[:2]
        scale = min(INPUT_SIZE / height, INPUT_SIZE / width)
        new_w, new_h = max(round(width * scale), 1), max(round(height * scale), 1)
        pad_w, pad_h = -new_w % STRIDE, -new_h % STRIDE
        left, top = pad_w // 2, pad_h // 2
        canvas = np.full((new_h + pad_h, new_w + pad_w, 3), 114, np.uint8)
        canvas[top:top + new_h, left:left + new_w] = cv2.resize(image, (new_w, new_h))
        tensor = canvas[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255

        # One row per candidate: centre x, centre y, width, height, then one score per class
        rows = self.session.run(None, {self.input_name: tensor})[0][0].T
        class_ids = rows[:, 4:].argmax(1)
        scores = rows[np.arange(len(rows)), class_ids + 4]
        keep = scores > CONFIDENCE
        rows, class_ids, scores = rows[keep], class_ids[keep], scores[keep]
        if not len(rows):
            return []

        x1 = (rows[:, 0] - rows[:, 2] / 2 - left) / scale
        y1 = (rows[:, 1] - rows[:, 3] / 2 - top) / scale
        boxes = np.stack([x1, y1, rows[:, 2] / scale, rows[:, 3] / scale], 1)
        chosen = cv2.dnn.NMSBoxesBatched(boxes.tolist(), scores.tolist(), class_ids.tolist(), CONFIDENCE, IOU)
        return [
            BoundingBox(
                x1=max(float(boxes[i, 0]), 0),
                y1=max(float(boxes[i, 1]), 0),
                x2=min(float(boxes[i, 0] + boxes[i, 2]), width),
                y2=min(float(boxes[i, 1] + boxes[i, 3]), height),
                class_id=int(class_ids[i]),
                class_name=self.names[int(class_ids[i])],
                confidence=float(scores[i]),
            )
            for i in chosen
        ]


class InferenceRequest(BaseModel):
    frames: List[str]


class BoundingBox(BaseModel):
    x1: float
    y1: float
    x2: float
    y2: float
    class_id: int
    class_name: str
    confidence: float


class FramePrediction(BaseModel):
    frame_idx: int
    boxes: List[BoundingBox]
    error: Optional[str] = None


class InferenceResponse(BaseModel):
    predictions: List[FramePrediction]


detector = None
one_batch_at_a_time = threading.Lock()


@asynccontextmanager
async def lifespan(_app):
    global detector
    cv2.setNumThreads(THREADS)
    detector = Detector(MODEL_PATH)
    logger.info("Model loaded")
    yield


app = FastAPI(title="Inference Service", lifespan=lifespan)


def decode(frame_b64):
    try:
        data = np.frombuffer(base64.b64decode(frame_b64), np.uint8)
    except (binascii.Error, ValueError):
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None


@app.get("/health")
async def health():
    if detector is None:
        raise HTTPException(status_code=503, detail="Model not loaded")
    return {"status": "ok"}


@app.post("/infer", response_model=InferenceResponse)
def infer(request: InferenceRequest):
    """Always returns one prediction per frame, in order. A model failure is a 500."""
    if len(request.frames) > MAX_FRAMES:
        raise HTTPException(status_code=413, detail=f"More than {MAX_FRAMES} frames")
    predictions = []
    with one_batch_at_a_time:
        for idx, frame_b64 in enumerate(request.frames):
            image = decode(frame_b64)
            if image is None:
                predictions.append(FramePrediction(frame_idx=idx, boxes=[], error="cannot decode frame"))
            else:
                predictions.append(FramePrediction(frame_idx=idx, boxes=detector.detect(image)))
    return InferenceResponse(predictions=predictions)

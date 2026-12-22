"""Contract tests. They use a fake model, so no model file is needed."""
import base64

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

import app as service

GOOD = base64.b64encode(cv2.imencode(".jpg", np.zeros((8, 8, 3), np.uint8))[1]).decode()


class FakeDetector:
    def __init__(self, _path=None): pass
    def detect(self, _image): return []


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(service, "Detector", FakeDetector)
    with TestClient(service.app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.mark.parametrize("bad", ["", "x", base64.b64encode(b"not a jpeg").decode()])
def test_bad_frame_keeps_its_place(client, bad):
    predictions = client.post("/infer", json={"frames": [bad] + [GOOD] * 24}).json()["predictions"]
    assert [p["frame_idx"] for p in predictions] == list(range(25))
    assert [p["error"] is not None for p in predictions] == [True] + [False] * 24


def test_model_failure_is_a_500(client, monkeypatch):
    def fail(_image): raise RuntimeError("model failed")
    monkeypatch.setattr(service.detector, "detect", fail)
    assert client.post("/infer", json={"frames": [GOOD]}).status_code == 500


def test_too_many_frames(client):
    assert client.post("/infer", json={"frames": [GOOD] * 33}).status_code == 413


def test_health_needs_a_loaded_model(client, monkeypatch):
    assert client.get("/health").status_code == 200
    monkeypatch.setattr(service, "detector", None)
    assert client.get("/health").status_code == 503

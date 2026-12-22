"""Fill <PLACEHOLDER> values in the Kubernetes templates from environment variables.

Usage: render_manifests.py OUTPUT_DIR
"""
import os
import re
import sys
from pathlib import Path

DEFAULTS = {
    "KAFKA_TOPIC": "video-frames",
    "KAFKA_CONSUMER_GROUP": "inference-consumer-group",
    "INFERENCE_URL": "http://inference-service:8000",
    "BATCH_SIZE": "25",
    "FPS": "30",
}
TEMPLATES = Path(__file__).resolve().parent.parent / "infrastructure" / "kubernetes"

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
missing = set()


def value(match):
    name = match.group(1)
    found = os.environ.get(name) or DEFAULTS.get(name)
    if not found:
        missing.add(name)
    return found or ""


for template in sorted(TEMPLATES.glob("*.yaml")):
    if template.name.endswith("-final.yaml"):
        continue
    (out / template.name).write_text(re.sub(r"<([A-Z0-9_]+)>", value, template.read_text()))

if missing:
    sys.exit("Missing values: " + ", ".join(sorted(missing)))

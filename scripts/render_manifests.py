"""Fill <PLACEHOLDER> values in the Kubernetes templates from environment variables.

Usage: render_manifests.py OUTPUT_DIR
"""
import hashlib
import os
import re
import sys
from pathlib import Path

DEFAULTS = {
    "STREAM_ID": "demo",
    "KAFKA_TOPIC": "video-frames-demo",
    "KAFKA_CONSUMER_GROUP": "inference-consumer-group",
    "INFERENCE_URL": "http://inference-service:8000",
    "BATCH_SIZE": "25",
    "FPS": "5",
}
TEMPLATES = Path(__file__).resolve().parent.parent / "infrastructure" / "kubernetes"

missing = set()


def render(text):
    def value(match):
        name = match.group(1)
        found = os.environ.get(name) or DEFAULTS.get(name)
        if not found:
            missing.add(name)
        return found or ""

    # Changes whenever any setting does, so pods restart to pick up a new ConfigMap.
    digest = hashlib.sha256(re.sub(r"<(?!CONFIG_HASH)([A-Z0-9_]+)>", value, text).encode()).hexdigest()[:12]
    return re.sub(r"<([A-Z0-9_]+)>", value, text.replace("<CONFIG_HASH>", digest))


if len(sys.argv) != 2:
    sys.exit(__doc__)
rendered = {template.name: render(template.read_text()) for template in sorted(TEMPLATES.glob("*.yaml"))}
if missing:
    sys.exit("Missing values: " + ", ".join(sorted(missing)))
out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
for name, text in rendered.items():
    (out / name).write_text(text)

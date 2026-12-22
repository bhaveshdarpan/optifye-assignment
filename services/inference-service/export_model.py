"""Build step: exports YOLOv8n to ONNX, with class names stored in the model metadata."""
from ultralytics import YOLO

YOLO("yolov8n.pt").export(format="onnx", imgsz=640, dynamic=True, opset=17)

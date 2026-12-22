# Stage 1: export the model. PyTorch is only needed here.
FROM python:3.11-slim AS export
WORKDIR /export
COPY requirements-export.txt .
# Ultralytics pulls in the GUI build of OpenCV, which needs system libraries this image lacks
RUN pip install --no-cache-dir -r requirements-export.txt \
    && pip uninstall -y opencv-python \
    && pip install --no-cache-dir --no-deps opencv-python-headless==4.9.0.80
COPY export_model.py .
RUN python export_model.py

# Stage 2: the service
FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --from=export /export/yolov8n.onnx .
COPY app.py .
RUN useradd -m -u 1000 appuser
USER appuser
EXPOSE 8000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]

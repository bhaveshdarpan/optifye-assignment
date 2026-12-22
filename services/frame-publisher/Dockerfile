FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY publisher.py .
RUN useradd -m -u 1000 appuser
USER appuser
CMD ["python", "-u", "publisher.py"]

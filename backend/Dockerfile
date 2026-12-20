FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt requirements-server.txt requirements-ocr.txt ./
# INSTALL_OCR=true adds CPU torch + ONNX Runtime + transformers (several GB). Default off:
# captures are still stored and end in status=error ("OCR dependencies are not installed").
ARG INSTALL_OCR=false
RUN pip install --no-cache-dir -r requirements-server.txt \
 && if [ "$INSTALL_OCR" = "true" ]; then \
      pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.16.0 \
      && pip install --no-cache-dir -r requirements-ocr.txt; \
    fi \
 && useradd --uid 10001 --create-home appuser
COPY app ./app
COPY alembic.ini ./alembic.ini
COPY alembic ./alembic
# Models are never copied into the image; mount them read-only at /models/room_ocr.
RUN mkdir -p /app/data/room_captures /models/room_ocr && chown -R appuser:appuser /app/data
USER appuser
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=2)" || exit 1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

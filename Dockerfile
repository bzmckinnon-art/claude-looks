FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg nodejs fonts-noto-color-emoji fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
# rapidocr pulls in opencv-python 5.x, which has no face cascades: keep only the headless 4.x build
RUN pip install --no-cache-dir -r requirements.txt \
    && pip uninstall -y opencv-python opencv-python-headless \
    && pip install --no-cache-dir "opencv-python-headless<5"
COPY engine engine
COPY ui ui
COPY fonts fonts
COPY models models
RUN mkdir -p out/orders plans uploads work
ENV PORT=8080 \
    VET_WORKERS=1 \
    OMP_NUM_THREADS=1 \
    MALLOC_ARENA_MAX=2
EXPOSE 8080
CMD ["python3", "ui/server.py"]

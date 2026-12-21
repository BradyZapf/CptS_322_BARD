# Public demo of the Canvas Getter web page, for the deploy assignment (Docker Hub + Railway).
#
# It shows ONLY a made-up demo archive, built below by deploy/make_demo_archive.py. Never
# copy a real archive (~/Canvas Getter) or a Canvas token into this image: mission rules 2 and 7.
#
# Build and run locally:
#   docker build -t bard-demo .
#   docker run --rm -p 8080:8080 -e CANVAS_GETTER_WEB_SECRET=<32+ characters> bard-demo
#   then open http://localhost:8080/<the same secret>/
#
# Two stages. S3-12: the first installs OCR (torch and the Xiaomi-OCR-0 model, about 3 GB) and
# builds the demo archive, so the scanned handout in it is really read with OCR. The page only
# shows that finished archive and never runs OCR, so the second stage copies the archive into a
# small image without torch or the model.

# ---- Stage 1: build the demo archive, with OCR
FROM python:3.11-slim AS demo-archive

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY pyproject.toml ./
COPY code/backend/src ./code/backend/src
# torch and torchvision from PyTorch's CPU index: the default Linux wheels add about 2.5 GB of
# NVIDIA libraries the demo cannot use. Versions pinned to the ones tested (2026-12-06).
RUN pip install torch==2.15.0 torchvision==0.29.2 --index-url https://download.pytorch.org/whl/cpu \
    && pip install ".[ocr]" transformers==5.24.0 pillow==13.0.0 pypdfium2==5.15.2
# The one-time model download, here at build time. It also reads a check image, so a broken
# model fails the build instead of leaving the handout unread.
RUN python -m canvas_getter ocr download

ENV CANVAS_GETTER_HOME=/home/canvas-getter/demo-archive
COPY deploy/make_demo_archive.py ./deploy/make_demo_archive.py
RUN python deploy/make_demo_archive.py "$CANVAS_GETTER_HOME"

# ---- Stage 2: the image Railway runs
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Only what the package needs: the source, not the tests, docs or .git. No [ocr] extra.
COPY pyproject.toml ./
COPY code/backend/src ./code/backend/src
RUN pip install .

# Run as an ordinary user, not root.
RUN useradd --create-home --uid 10001 canvas-getter
USER canvas-getter

# The archive canvas-getter-web shows (User reads CANVAS_GETTER_HOME), and the container settings
# canvas-getter-web reads. CANVAS_GETTER_WEB_SECRET is NOT set here: it is a secret, so the platform
# (Railway) supplies it at run time, and canvas-getter-web refuses to start without it.
ENV CANVAS_GETTER_HOME=/home/canvas-getter/demo-archive \
    CANVAS_GETTER_WEB_HOST=0.0.0.0 \
    PORT=8080

COPY --from=demo-archive --chown=canvas-getter /home/canvas-getter/demo-archive /home/canvas-getter/demo-archive

EXPOSE 8080
CMD ["canvas-getter-web"]

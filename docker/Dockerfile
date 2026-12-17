# Stage 1: Build frontend (production only; dev uses node directly via compose)
FROM node:25-alpine AS frontend-builder

WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/ .
RUN npm run build

# Stage 2: Build the TGS encoder natively for both amd64 and arm64.
FROM rust:1.92.0-slim-bookworm AS sticker-builder
ADD --checksum=sha256:93c0a2cb9da6fd0a3356bfbad65c324deff9ba64cbaa1eb97af820dacf0abaa5 https://static.crates.io/crates/svg2lottie/svg2lottie-0.1.2.crate /tmp/svg2lottie.crate
RUN tar -xzf /tmp/svg2lottie.crate && cd svg2lottie-0.1.2 && \
    cargo build --release --locked && cp target/release/svg2lottie /usr/local/bin/

# Stage 3: Shared by the runtime and extended backend tests
FROM python:3.13-slim AS backend-deps

# https://github.com/kovidgoyal/calibre/releases
ARG CALIBRE_VERSION="9.20.0"
ARG CALIBRE_SHA_AMD64="7627722d7357a35fa5bf5524ea5f9ae2f11a08b46a9ec58d3120aa6412fa700e"
ARG CALIBRE_SHA_ARM64="6c4edc6946a2582281a8759e40b156ae22cf53de357acfc5d8c989205a98661b"
# https://github.com/jgm/pandoc/releases
ARG PANDOC_VERSION="3.14"
ARG PANDOC_SHA_AMD64="c5f4720cdefb3f7bdc5d07202ef579feef0d1370773c873804dd8fdaa8c4f1b8"
ARG PANDOC_SHA_ARM64="c692f3d78a415741bbbac4cdbbbe26fa7edca1f43d2301b982fbf4009cc8cf7f"
# https://github.com/jgraph/drawio-desktop/releases
ARG DRAWIO_VERSION="32.8.8"
ARG DRAWIO_SHA_AMD64="7860ada2c05ae432295a837f361876e16a54c674ecef9d089aa55825b3093ab5"
ARG DRAWIO_SHA_ARM64="cfdb4ec21d81444d02182075a558d570f712f583a0bda753c9b30f666aa94149"

# Set working directory
WORKDIR /app

ENV LANG=C.UTF-8
ENV LC_ALL=C.UTF-8
# Headless OpenGL: pyrender renders meshes offscreen via OSMesa (software Mesa).
ENV PYOPENGL_PLATFORM=osmesa
# onnxruntime>=1.30 (via pymupdf4llm -> pymupdf-layout) phones home to mobile.events.data.microsoft.com on Linux.
ENV ORT_DISABLE_TELEMETRY=1

# Install python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt
# pyrender hard-pins PyOpenGL==3.1.0, but its OSMesa backend imports
# OSMesaCreateContextAttribs, which only exists in PyOpenGL>=3.1.6. Override the
# pin (--no-deps so nothing else is touched, --force-reinstall to replace 3.1.0).
RUN pip install --no-cache-dir --no-deps --force-reinstall "PyOpenGL==3.1.7"

# Install additional system dependencies
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
    assimp-utils \
    ffmpeg \
    ghostscript \
    inkscape \
    tesseract-ocr \
    libsm6 \
    libxext6 \
    libopengl0 \
    libegl1 \
    libosmesa6 \
    libseccomp2 \
    libmagic1 \
    wget \
    xvfb \
    libpango-1.0-0 \
    libpangocairo-1.0-0 \
    libgdk-pixbuf-2.0-0 \
    libffi-dev \
    libcairo2 \
    librsvg2-bin \
    tar \
    xz-utils \
    unrar-free \
    libreoffice-impress \
    libreoffice-writer \
    libreoffice-calc \
    libreoffice-common \
    && rm -rf /var/lib/apt/lists/*

RUN printf '%s\n' \
    '#!/bin/sh' \
    'set -eu' \
    'expected_sha="$1"' \
    'artifact_path="$2"' \
    'artifact_name="$3"' \
    '[ -n "$expected_sha" ] || { echo "Missing SHA256 for ${artifact_name}" >&2; exit 1; }' \
    'echo "${expected_sha}  ${artifact_path}" | sha256sum -c -' \
    > /usr/local/bin/verify-sha256 && \
    chmod +x /usr/local/bin/verify-sha256

# Intel GPU video encoding for TRANSMUTE_FFMPEG_ACCEL=qsv / vaapi (amd64 only;
# Intel media drivers are not built for arm64). Debian's ffmpeg already ships
# h264_qsv and h264_vaapi, but without a VA driver and the oneVPL GPU runtime
# neither can open the GPU.
# - intel-media-va-driver-non-free: iHD VA-API driver. The non-free build is
#   needed because the free one only exposes the low-power (VDEnc) H.264
#   entrypoint, on which QSV's ICQ rate control (-global_quality) fails.
# - libmfx-gen1.2: oneVPL GPU runtime used by h264_qsv.
# non-free is enabled only for this step: the original APT sources are
# restored afterwards so later installs can't pull in non-free packages.
RUN ARCH="${TARGETARCH:-$(dpkg --print-architecture)}" && \
    if [ "$ARCH" = "amd64" ]; then \
        cp /etc/apt/sources.list.d/debian.sources /tmp/debian.sources.orig && \
        sed -i 's/^Components: main$/Components: main non-free/' /etc/apt/sources.list.d/debian.sources && \
        apt-get update && \
        apt-get install -y --no-install-recommends \
            intel-media-va-driver-non-free \
            libmfx-gen1.2 && \
        mv /tmp/debian.sources.orig /etc/apt/sources.list.d/debian.sources && \
        rm -rf /var/lib/apt/lists/*; \
    fi

# Inkscape's EPS import extension (ps_input.py) requires numpy and lxml
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
    python3-numpy \
    python3-lxml \
    python3-tinycss2 \
    python3-cssselect \
    && rm -rf /var/lib/apt/lists/*

# Install Pandoc from upstream GitHub releases to avoid stale distro packages.
RUN ARCH="${TARGETARCH:-$(dpkg --print-architecture)}" && \
    case "$ARCH" in \
            amd64) PANDOC_ARCH="amd64"; PANDOC_SHA="$PANDOC_SHA_AMD64" ;; \
            arm64) PANDOC_ARCH="arm64"; PANDOC_SHA="$PANDOC_SHA_ARM64" ;; \
      *) echo "Unsupported architecture for pandoc: $ARCH" >&2; exit 1 ;; \
    esac && \
    PANDOC_URL="https://github.com/jgm/pandoc/releases/download/${PANDOC_VERSION}/pandoc-${PANDOC_VERSION}-linux-${PANDOC_ARCH}.tar.gz" && \
    wget --tries=3 --waitretry=5 --retry-connrefused \
            "$PANDOC_URL" -O /tmp/pandoc.tar.gz && \
        /usr/local/bin/verify-sha256 "$PANDOC_SHA" /tmp/pandoc.tar.gz pandoc && \
    tar -xzf /tmp/pandoc.tar.gz -C /tmp && \
    cp /tmp/pandoc-${PANDOC_VERSION}/bin/pandoc /usr/local/bin/pandoc && \
    chmod +x /usr/local/bin/pandoc && \
    rm -rf /tmp/pandoc.tar.gz /tmp/pandoc-${PANDOC_VERSION}


# Install Draw.io from upstream GitHub releases to avoid stale distro packages.
RUN ARCH="${TARGETARCH:-$(dpkg --print-architecture)}" && \
    case "$ARCH" in \
            amd64) DRAWIO_ARCH="amd64"; DRAWIO_SHA="$DRAWIO_SHA_AMD64" ;; \
            arm64) DRAWIO_ARCH="arm64"; DRAWIO_SHA="$DRAWIO_SHA_ARM64" ;; \
      *) echo "Unsupported architecture for drawio: $ARCH" >&2; exit 1 ;; \
    esac && \
    DRAWIO_URL="https://github.com/jgraph/drawio-desktop/releases/download/v${DRAWIO_VERSION}/drawio-${DRAWIO_ARCH}-${DRAWIO_VERSION}.deb"; \
    wget --tries=3 --waitretry=5 --retry-connrefused \
            "$DRAWIO_URL" -O /tmp/drawio.deb && \
        /usr/local/bin/verify-sha256 "$DRAWIO_SHA" /tmp/drawio.deb drawio && \
    apt-get update && apt-get install -y /tmp/drawio.deb && \
    rm /tmp/drawio.deb && \
    rm -rf /var/lib/apt/lists/*

# Install Calibre from official download site to avoid stale distro packages.
RUN ARCH="${TARGETARCH:-$(dpkg --print-architecture)}" && \
    case "$ARCH" in \
            amd64) CALIBRE_ARCH="x86_64"; CALIBRE_SHA="$CALIBRE_SHA_AMD64" ;; \
            arm64) CALIBRE_ARCH="arm64"; CALIBRE_SHA="$CALIBRE_SHA_ARM64" ;; \
      *) echo "Unsupported architecture for calibre: $ARCH" >&2; exit 1 ;; \
    esac && \
    CALIBRE_URL="https://download.calibre-ebook.com/${CALIBRE_VERSION}/calibre-${CALIBRE_VERSION}-${CALIBRE_ARCH}.txz" && \
    wget --tries=3 --waitretry=5 --retry-connrefused \
            "$CALIBRE_URL" -O /tmp/calibre.txz && \
        /usr/local/bin/verify-sha256 "$CALIBRE_SHA" /tmp/calibre.txz calibre && \
    mkdir -p /opt/calibre && \
    tar -xJf /tmp/calibre.txz -C /opt/calibre && \
    ln -sf /opt/calibre/ebook-convert /usr/bin/ebook-convert && \
    rm -f /tmp/calibre.txz

# Security patches: upgrade vulnerable packages to patched versions
RUN apt-get update && \
    apt-get install -y --only-upgrade \
    libnss3 \
    && apt-get purge -y \
    imagemagick \
    imagemagick-7-common \
    libmagickcore-7.q16-10 \
    libmagickcore-7.q16-10-extra \
    libmagickwand-7.q16-10 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=sticker-builder /usr/local/bin/svg2lottie /usr/local/bin/

# Development backend (selected explicitly by dev Compose)
FROM backend-deps AS backend-dev

COPY requirements-dev.txt .
RUN pip install --no-cache-dir -r requirements-dev.txt
ENV XDG_CACHE_HOME=/tmp/transmute-cache

# Mirrors the production Xvfb setup, but wraps
# `python backend/main.py` so the whole process restarts on code changes
COPY --chmod=755 docker/entrypoint.dev.sh /app/entrypoint.dev.sh

# Expose port
EXPOSE 3313

# Start the application in dev mode
ENTRYPOINT ["/bin/bash", "/app/entrypoint.dev.sh"]

# Stage 4: Runtime
FROM backend-deps AS runtime

ARG BUILD_VERSION="dev"
ENV APP_VERSION=$BUILD_VERSION

# Copy backend code
COPY backend/ ./backend/

# Remove tests from backend to reduce image size
RUN rm -rf /app/backend/tests

# Copy built frontend from builder stage
COPY --from=frontend-builder /app/frontend/dist ./frontend/dist

# Copy entrypoint script with executable permission
COPY --chmod=755 docker/entrypoint.sh /app/entrypoint.sh

# Ensure copied application files are always traversable/readable regardless of host umask.
RUN chmod -R a+rX /app/backend /app/frontend
ENV XDG_CACHE_HOME=/tmp/transmute-cache

# Expose port
EXPOSE 3313

# Start the application
ENTRYPOINT ["/bin/bash", "/app/entrypoint.sh"]

# Image metadata (OCI labels)
ARG BUILD_DATE=""
ARG VCS_REF=""
LABEL org.opencontainers.image.title="Transmute"
LABEL org.opencontainers.image.description="Convert anything, anywhere. Self hosted file converter for images, video, audio, json, excel and more!"
LABEL org.opencontainers.image.source="https://github.com/transmute-app/transmute"
LABEL org.opencontainers.image.url="https://github.com/transmute-app/transmute"
LABEL org.opencontainers.image.licenses="MIT"
LABEL org.opencontainers.image.version="$BUILD_VERSION"
LABEL org.opencontainers.image.revision="$VCS_REF"
LABEL org.opencontainers.image.created="$BUILD_DATE"
LABEL description="Convert anything, anywhere. Self hosted file converter for images, video, audio, json, excel and more!"

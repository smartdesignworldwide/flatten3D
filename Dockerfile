# ---------------------------------------------------------------------------
# flatten3d — STEP assembly flattener web service
#
# Base: miniforge3 (conda-forge default channel + mamba solver; pythonocc-core
# pip wheels are incomplete on Linux — conda-forge is the reliable install path).
# ---------------------------------------------------------------------------
FROM condaforge/miniforge3:26.1.1-3

# Keep Python output unbuffered so Flask logs appear immediately in docker logs
ENV PYTHONUNBUFFERED=1 \
    PORT=5000

# Install pythonocc-core and Flask in a single mamba layer to minimise image size
RUN mamba install -y \
        pythonocc-core \
        flask \
        gunicorn \
    && mamba clean -afy

WORKDIR /app

# Copy only the application code (not data/, source/, build/, etc.)
COPY app/ .

EXPOSE 5000

CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--timeout", "600", "--workers", "2", "server:app"]

# ── Stage 1: builder ─────────────────────────────────────────
FROM python:3.11-slim AS builder

WORKDIR /app

# Install dependencies into a virtual environment
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt


# ── Stage 2: runner ──────────────────────────────────────────
FROM python:3.11-slim AS runner

WORKDIR /app

# Copy venv from builder
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Copy project files
COPY generate_synthetic_data.py .
COPY schema.sql .
COPY etl_pipeline.py .
COPY analytics_queries.sql .
COPY dashboard.py .

# Copy source data if present (optional; can be mounted as volume)
COPY data/ ./data/

# Entrypoint: run full pipeline then launch dashboard
# Override CMD to run individual steps:
#   docker run qt-holding-challenge python generate_synthetic_data.py
#   docker run qt-holding-challenge python etl_pipeline.py
#   docker run -p 8501:8501 qt-holding-challenge streamlit run dashboard.py

EXPOSE 8501

CMD ["sh", "-c", \
     "python generate_synthetic_data.py && \
      python etl-pipeline.py && \
      streamlit run dashboard.py --server.address=0.0.0.0 --server.port=8501"]

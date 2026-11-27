FROM python:3.10-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/opt/hf \
    TOKENIZERS_PARALLELISM=false

WORKDIR /app

# CPU-only torch first (the grading box has no GPU; CUDA wheels would add ~2 GB).
RUN pip install "typing-extensions>=4.8" \
 && pip install torch==2.1.2 --index-url https://download.pytorch.org/whl/cpu
COPY requirements.txt .
#RUN pip install -r requirements.txt
RUN pip install --default-timeout=300 --retries=10 --no-cache-dir -r requirements.txt

# Bake the multilingual embedding model into the image: `docker compose run` has no network
# except the two model APIs, so nothing may be downloaded at run time.
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('intfloat/multilingual-e5-small', device='cpu')"
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1

COPY src/coder /app/coder

# Build-time smoke test: fails the build if assets or imports are broken.
RUN printf '{"id":"smoke","text":"A: Uncomplicated falciparum malaria."}\n' > /tmp/smoke.jsonl \
 && CODER_PROVIDER=none python -m coder /tmp/smoke.jsonl /tmp/smoke.out \
 && cat /tmp/smoke.out && rm /tmp/smoke.*

ENTRYPOINT ["python", "-m", "coder"]

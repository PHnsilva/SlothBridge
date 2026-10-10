FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.lock pyproject.toml README.md ./
RUN pip install --no-cache-dir -r requirements.lock
COPY slothbridge ./slothbridge
RUN pip install --no-cache-dir --no-deps . \
    && useradd --create-home --uid 10001 slothbridge \
    && mkdir -p /app/data && chown slothbridge:slothbridge /app/data
USER slothbridge
EXPOSE 8000
CMD ["uvicorn", "slothbridge.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

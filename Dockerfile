FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/src
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir .
COPY policies ./policies
COPY web ./web
RUN useradd --uid 10001 --create-home appuser && mkdir -p /app/data && chown -R appuser:appuser /app/data
USER appuser
EXPOSE 8000
CMD ["uvicorn", "dispute_app.api:app", "--host", "0.0.0.0", "--port", "8000"]

FROM python:3.12-slim

WORKDIR /app

COPY shopflow/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY shopflow/ /app/

ENV PYTHONPATH=/app
EXPOSE 8001 8002 8003 8004

# Default: api-gateway. Compose overrides `command` per service.
CMD ["uvicorn", "services.gateway.main:app", "--host", "0.0.0.0", "--port", "8001"]

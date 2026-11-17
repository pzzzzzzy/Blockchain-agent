FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY btc_risk_agent ./btc_risk_agent
RUN pip install --no-cache-dir .

EXPOSE 8000
CMD ["uvicorn", "btc_risk_agent.main:app", "--host", "0.0.0.0", "--port", "8000"]

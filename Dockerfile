# One image for the dashboard (Cloud Run service), the push API and the ingestion jobs. Non-root, no secrets baked in.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv

RUN useradd --system --uid 10001 --home /srv app
COPY requirements.txt requirements-cloud.txt ./
RUN pip install -r requirements.txt -r requirements-cloud.txt

COPY app ./app
COPY src ./src
COPY pipeline ./pipeline
COPY models ./models
COPY reports ./reports
COPY .streamlit ./.streamlit

USER 10001
EXPOSE 8080
# Default: the dashboard. The API and the jobs override this command (see infra/terraform/cloudrun.tf).
CMD ["sh", "-c", "exec streamlit run app/main.py --server.port ${PORT:-8080} --server.address 0.0.0.0 --server.headless true --browser.gatherUsageStats false"]

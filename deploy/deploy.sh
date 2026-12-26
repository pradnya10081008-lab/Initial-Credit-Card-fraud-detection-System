#!/usr/bin/env bash
# One-time bootstrap and manual deploy. Requires gcloud auth and the variables below.
set -euo pipefail
: "${PROJECT_ID:?set PROJECT_ID}" "${REGION:=europe-west1}"
SHORT_SHA="${SHORT_SHA:-$(git rev-parse --short HEAD 2>/dev/null || date +%s)}"
REPO=fraud
IMAGE="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO}/fraud:${SHORT_SHA}"

gcloud config set project "$PROJECT_ID" >/dev/null
gcloud services enable artifactregistry.googleapis.com cloudbuild.googleapis.com >/dev/null
gcloud artifacts repositories describe "$REPO" --location="$REGION" >/dev/null 2>&1 || \
  gcloud artifacts repositories create "$REPO" --repository-format=docker --location="$REGION"

gcloud builds submit --config=cloudbuild.yaml \
  --substitutions="_REGION=${REGION},_REPO=${REPO},SHORT_SHA=${SHORT_SHA},_ENV=${ENV:-prod},_DB_HOST=${DB_HOST:?set DB_HOST},_VPC_CONNECTOR=${VPC_CONNECTOR:-fraud-connector},_IAP_AUDIENCE=${IAP_AUDIENCE:-},_ALLOWED_EMAILS=${ALLOWED_EMAILS:-}" \
  .
echo "Deployed image: ${IMAGE}"
gcloud run services describe fraud-dashboard --region="$REGION" --format='value(status.url)' 2>/dev/null || true

FROM node:22-slim AS frontend
WORKDIR /web
COPY package*.json ./
RUN npm ci
COPY index.html vite.config.js ./
COPY frontend ./frontend
COPY public ./public
ARG VITE_GOOGLE_MAPS_EMBED_KEY
RUN npm run build

FROM python:3.11-slim AS addresses
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir osmium==4.2.0
COPY backend/scripts/build_address_index.py /build_address_index.py
RUN python /build_address_index.py /work && mkdir /map && mv /work/places.sqlite /map/

FROM python:3.11-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1
RUN groupadd -g 10001 civicai && useradd -r -u 10001 -g civicai civicai \
    && install -d -o 10001 -g 10001 -m 0700 /data
COPY backend/requirements.txt backend/requirements-ml.txt /app/backend/
RUN pip install --no-cache-dir -r backend/requirements.txt -r backend/requirements-ml.txt
COPY backend /app/backend
ADD backend/civicai-models.tar.gz /app/release-models/
RUN python backend/scripts/install_evidence_model.py /app/release-models/evidence-clip
RUN python backend/scripts/install_language_models.py /app/release-models
COPY --from=frontend /web/dist /app/dist
COPY --from=addresses /map /app/map
USER 10001:10001
EXPOSE 8000
CMD ["sh", "/app/backend/start-render.sh"]

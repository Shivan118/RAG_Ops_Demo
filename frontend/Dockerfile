# syntax=docker/dockerfile:1.7
# ---------------------------------------------------------------------------
# RAG frontend image: build the React app with Node, serve it with nginx.
# The final image contains only nginx + static files (~50 MB), no Node.js.
# ---------------------------------------------------------------------------

# ============================ build stage ==================================
FROM node:22-alpine AS build
WORKDIR /app

# Install dependencies first (cached unless package files change).
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund

COPY . .
# Empty = call the API on the same origin (/api/...), which nginx proxies to the backend.
ARG VITE_API_URL=""
ENV VITE_API_URL=${VITE_API_URL}
RUN npm run build

# ============================ runtime stage ================================
# nginx-unprivileged runs as a non-root user and listens on 8080.
FROM nginxinc/nginx-unprivileged:1.27-alpine AS runtime

LABEL org.opencontainers.image.title="rag-frontend" \
      org.opencontainers.image.description="PDF RAG chatbot web UI (nginx)"

# Where nginx forwards /api requests. Overridable at run time (docker run -e / k8s env).
ENV BACKEND_URL=http://rag-backend:8000

# Files in /etc/nginx/templates are rendered with envsubst at container start.
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html

EXPOSE 8080

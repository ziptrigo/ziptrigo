# Build stage
FROM node:26-alpine AS build

WORKDIR /app

COPY package.json package-lock.json ./

RUN npm ci

COPY . .

RUN npm run generate

# Runtime stage (static)
FROM nginx:1.30-alpine AS runtime

COPY nginx.conf /etc/nginx/conf.d/default.conf
# Rewrites the production URLs at start when the container sets others (staging).
COPY --chmod=755 docker/40-site-urls.sh /docker-entrypoint.d/
COPY --from=build /app/.output/public /usr/share/nginx/html

EXPOSE 8005

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD wget --quiet --tries=1 --spider http://127.0.0.1:8005/healthz || exit 1

CMD ["nginx", "-g", "daemon off;"]

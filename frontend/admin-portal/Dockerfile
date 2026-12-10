FROM node:22.14.0-alpine AS build
WORKDIR /app
COPY package*.json ./
RUN npm ci
COPY . .
# Gateway URL baked in at build time; empty = local default (http://localhost:8080/api)
ARG VITE_API_BASE_URL=
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.27-alpine
# Alpine security updates (needs root for this step only; USER 101 below)
USER root
# changes daily in CI (OS_UPDATES=<date>) so the OS-update layer below is never a stale cached copy
ARG OS_UPDATES=local
RUN apk upgrade --no-cache
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 5174
# nginx-unprivileged's non-root nginx user (uid 101); explicit so scanners and readers see it
USER 101
CMD ["nginx", "-g", "daemon off;"]

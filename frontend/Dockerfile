# Web front end: build the React app, serve it with nginx (non-root, port 8080),
# and forward /api/* to the API container. Run with a read-only filesystem;
# nginx's scratch space (/tmp) is an in-memory tmpfs (see compose.yaml).
FROM node:24-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.29-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080

# 1. Build the website into plain HTML, CSS and JavaScript files
FROM node:22-alpine AS build
WORKDIR /website
# Same optional certificates as the backend (see README)
COPY --from=certs . /certs/
RUN cat /certs/*.crt > /certs/all.pem 2>/dev/null || true
ENV NODE_EXTRA_CA_CERTS=/certs/all.pem
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund --fetch-retries=5
COPY . .
RUN npm run build

# 2. nginx serves the files and passes /api to the backend
FROM nginx:1.29-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /website/dist /usr/share/nginx/html

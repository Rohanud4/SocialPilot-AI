FROM node:22-bookworm-slim
WORKDIR /srv
COPY package*.json ./
RUN npm ci
COPY . .
ENV API_URL=http://backend:8000 NEXT_TELEMETRY_DISABLED=1
RUN npm run build
CMD ["npm","start"]

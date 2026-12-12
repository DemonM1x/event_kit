FROM node:24.11.1-bookworm-slim AS development

WORKDIR /app/frontend
COPY package.json package-lock.json .npmrc ./
RUN npm ci --no-audit --no-fund && chown -R node:node /app/frontend
COPY --chown=node:node . .
USER node
EXPOSE 5173
CMD ["npm", "run", "dev"]

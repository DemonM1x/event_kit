FROM node:24.11.1-alpine3.22 AS development

WORKDIR /app/frontend
RUN chown node:node /app/frontend
COPY --chown=node:node package.json package-lock.json .npmrc ./
USER node
RUN --mount=type=cache,target=/home/node/.npm,uid=1000,gid=1000 npm ci --no-audit --no-fund
COPY --chown=node:node . .
EXPOSE 5173
CMD ["node", "node_modules/vite/bin/vite.js"]

# syntax=docker/dockerfile:1
FROM node:24-bookworm-slim
WORKDIR /app
ENV NODE_ENV=production
COPY --chown=node:node sandbox/supabase/package.json sandbox/supabase/package-lock.json ./sandbox/supabase/
RUN --mount=type=secret,id=npm_ca \
    if [ -r /run/secrets/npm_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/npm_ca; fi; \
    npm ci --prefix sandbox/supabase --omit=dev --ignore-scripts --no-audit --no-fund \
    && npm cache clean --force
COPY --chown=node:node index.html math24-rules.js theme.css singleplayer.css multiplayer.html multiplayer.js multiplayer.css ./
COPY --chown=node:node sandbox/lobby.html sandbox/lobby.js ./sandbox/
COPY --chown=node:node sandbox/supabase/competition.cjs sandbox/supabase/adapter.js sandbox/supabase/hosted-site.cjs ./sandbox/supabase/
USER node
EXPOSE 10000
ENV PORT=10000
CMD ["node", "sandbox/supabase/competition.cjs"]

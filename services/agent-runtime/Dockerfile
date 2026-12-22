# ---- Stage 1: Base ----
FROM node:22-alpine AS base

ARG ALPINE_MIRROR=dl-cdn.alpinelinux.org

RUN sed -i "s|dl-cdn.alpinelinux.org|${ALPINE_MIRROR}|g" /etc/apk/repositories && apk add --no-cache libc6-compat
RUN corepack enable && corepack prepare pnpm@10.28.0 --activate

WORKDIR /app

# ---- Stage 2: Dependencies ----
FROM base AS deps

COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY packages/ ./packages/
COPY scripts/ ./scripts/

RUN pnpm install --frozen-lockfile

# ---- Stage 3: Builder ----
FROM base AS builder

ARG AISECEDU_INTEGRATED=true
ARG NEXT_PUBLIC_AISECEDU_INTEGRATED=true
ARG NEXT_PUBLIC_BASE_PATH=/agent-runtime
ENV AISECEDU_INTEGRATED=$AISECEDU_INTEGRATED
ENV NEXT_PUBLIC_AISECEDU_INTEGRATED=$NEXT_PUBLIC_AISECEDU_INTEGRATED
ENV NEXT_PUBLIC_BASE_PATH=$NEXT_PUBLIC_BASE_PATH

COPY --from=deps /app/node_modules ./node_modules
COPY --from=deps /app/packages ./packages
COPY . .

RUN pnpm build

# ---- Stage 4: Runner ----
FROM node:22-alpine AS runner

ARG ALPINE_MIRROR=dl-cdn.alpinelinux.org

WORKDIR /app

ENV NODE_ENV=production
ENV HOSTNAME=0.0.0.0
ENV PORT=3000

RUN sed -i "s|dl-cdn.alpinelinux.org|${ALPINE_MIRROR}|g" /etc/apk/repositories && apk add --no-cache libc6-compat

RUN addgroup --system --gid 1001 nodejs && \
    adduser --system --uid 1001 nextjs && \
    install -d -o nextjs -g nodejs /app/data

COPY --from=builder --chown=nextjs:nodejs /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static
# Next.js output tracing cannot discover files whose paths are assembled at
# runtime with process.cwd(). These immutable assets are required by lesson
# materialization, curriculum lookup, and the cybersecurity generators.
COPY --from=builder --chown=nextjs:nodejs /app/lib/prompts ./lib/prompts
COPY --from=builder --chown=nextjs:nodejs /app/lib/curriculum ./lib/curriculum
COPY --from=builder --chown=nextjs:nodejs /app/lib/security ./lib/security

RUN test -s lib/prompts/templates/slide-plan/system.md && \
    test -s lib/curriculum/curriculum.json && \
    test -s lib/security/knowledge-base.json && \
    test -s lib/security/templates/sqli-lab.html

RUN node -e "const {Linter}=require('eslint'); if(new Linter().verify('missingFunction();',{rules:{'no-undef':'error'}}).length!==1) process.exit(1)"

USER nextjs

EXPOSE 3000

CMD ["node", "server.js"]

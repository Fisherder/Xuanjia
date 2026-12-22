FROM node:24-bookworm-slim AS compiler-builder
WORKDIR /build
RUN mkdir -p services/deepseek-harness && cd services/deepseek-harness && \
    npm install --no-save --no-audit --no-fund esbuild@0.25.12 zod@4.3.5 katex@0.16.33
COPY services/agent-runtime/tsconfig.json services/agent-runtime/tsconfig.json
COPY services/agent-runtime/lib/ services/agent-runtime/lib/
COPY services/agent-runtime/packages/@openmaic/dsl/src/ services/agent-runtime/packages/@openmaic/dsl/src/
COPY services/agent-runtime/public/vendor/ services/agent-runtime/public/vendor/
COPY services/deepseek-harness/build-courseware-compiler.mjs services/deepseek-harness/courseware-compiler.ts services/deepseek-harness/cinematic-workshop.ts services/deepseek-harness/
RUN node services/deepseek-harness/build-courseware-compiler.mjs

FROM node:24-bookworm-slim
# Load the locked native addon from the read-only image. Shared tmpfs is noexec.
ENV NARB_DISABLE_NATIVE_CACHE=1
WORKDIR /service
COPY services/deepseek-harness/package.json services/deepseek-harness/package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund
RUN ln -s /service/node_modules/.bin/dsh /usr/local/bin/dsh
COPY services/deepseek-harness/*.mjs ./
COPY --from=compiler-builder /build/services/deepseek-harness/courseware-compiler.mjs ./courseware-compiler.mjs
USER node
EXPOSE 3081
CMD ["node", "server.mjs"]

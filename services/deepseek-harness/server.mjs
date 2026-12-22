import { timingSafeEqual } from 'node:crypto';
import { createServer } from 'node:http';
import { TextDecoder } from 'node:util';
import {
  materialTurnPath, maxMaterialTurnBytes, validateMaterialTurn, TeachingMaterialTurnError,
} from './teaching-material.mjs';
import { coursewarePath, maxCoursewareBytes, validateCoursewareTurn } from './courseware.mjs';
import { workshopPath, workshopByteLimit, validateWorkshop, validCinematicCopy, WorkshopTurnError } from './teaching-workshop.mjs';

const pluginsPath = '/v1/plugins';
const compilerPath = '/v1/courseware-compile';
const cinematicCompilerPath = '/v1/cinematic-compile';
const cinematicProofPath = '/v1/cinematic-proof';
const maxBodyBytes = 1024 * 1024;
const maxMessages = 128;
const defaultMaxTurns = Math.max(1, Number(process.env.HARNESS_MAX_CONCURRENT_TURNS || 128) || 128);
const defaultMaxImageTurns = Math.max(1, Number(process.env.HARNESS_MAX_IMAGE_TURNS || 24) || 24);
const defaultMaxQueued = Math.max(0, Number(process.env.HARNESS_MAX_QUEUED || 512) || 512);
const defaultQueueWaitMs = Math.max(100, Number(process.env.HARNESS_QUEUE_WAIT_MS || 30_000) || 30_000);
const turnTimeout = 90_000;
const longTurnTimeout = 210_000;
const utf8 = new TextDecoder('utf-8', { fatal: true });

class TurnAdmissionQueue {
  constructor({ maxConcurrent, maxImageConcurrent, maxQueued, waitTimeoutMs }) {
    this.maxConcurrent = maxConcurrent;
    this.maxImageConcurrent = maxImageConcurrent;
    this.maxQueued = maxQueued;
    this.waitTimeoutMs = waitTimeoutMs;
    this.active = 0;
    this.activeImages = 0;
    this.waiting = [];
  }

  #canStart(withImages) {
    if (this.active >= this.maxConcurrent) return false;
    if (withImages && this.activeImages >= this.maxImageConcurrent) return false;
    return true;
  }

  #drain() {
    for (let i = 0; i < this.waiting.length; ) {
      const item = this.waiting[i];
      if (!this.#canStart(item.withImages)) {
        i += 1;
        continue;
      }
      this.waiting.splice(i, 1);
      item.cleanup();
      if (item.signal?.aborted) continue;
      this.active += 1;
      if (item.withImages) this.activeImages += 1;
      item.resolve();
    }
  }

  acquire(withImages, signal) {
    if (signal?.aborted) return Promise.reject(new RequestError(499, 'Client disconnected'));
    if (this.#canStart(withImages)) {
      this.active += 1;
      if (withImages) this.activeImages += 1;
      return Promise.resolve();
    }
    if (this.waiting.length >= this.maxQueued) {
      return Promise.reject(new RequestError(503, 'Service is busy'));
    }
    return new Promise((resolve, reject) => {
      const item = { withImages, signal, resolve, reject, cleanup: () => {} };
      const remove = error => {
        const index = this.waiting.indexOf(item);
        if (index < 0) return;
        this.waiting.splice(index, 1);
        item.cleanup();
        reject(error);
      };
      const onAbort = () => remove(new RequestError(499, 'Client disconnected'));
      const timer = setTimeout(() => remove(new RequestError(503, 'Service is busy')), this.waitTimeoutMs);
      item.cleanup = () => {
        clearTimeout(timer);
        signal?.removeEventListener('abort', onAbort);
      };
      this.waiting.push(item);
      signal?.addEventListener('abort', onAbort, { once: true });
    });
  }

  release(withImages) {
    this.active = Math.max(0, this.active - 1);
    if (withImages) this.activeImages = Math.max(0, this.activeImages - 1);
    this.#drain();
  }
}

class RequestError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

function json(response, status, payload) {
  response.writeHead(status, { 'content-type': 'application/json', 'cache-control': 'no-store' });
  response.end(JSON.stringify(payload));
}

function validate(value, withImages) {
  const messages = value?.messages;
  if (
    typeof value !== 'object' || value === null || Object.keys(value).length !== (withImages ? 2 : 1)
    || !Array.isArray(messages) || messages.length === 0 || messages.length > maxMessages
    || messages.at(-1)?.role !== 'user'
    || messages.some((item, index) => (
      typeof item !== 'object' || item === null || Object.keys(item).length !== 2
      || (item.role !== 'user' && item.role !== 'assistant' && !(index === 0 && item.role === 'system'))
      || typeof item.content !== 'string' || item.content.trim() === ''
    ))
  ) {
    throw new RequestError(400, 'Expected text messages ending in a user message');
  }
  if (!withImages) return { messages };
  if (Buffer.byteLength(JSON.stringify(messages)) > maxBodyBytes) {
    throw new RequestError(413, 'Teaching text is too large');
  }
  if (!Array.isArray(value.images) || !value.images.length || value.images.length > 2) {
    throw new RequestError(400, 'Expected one or two teaching images');
  }
  const images = value.images.map(image => {
    if (!image || Object.keys(image).length !== 2 || !['image/png', 'image/jpeg', 'image/webp'].includes(image.mediaType)
        || typeof image.data !== 'string' || !image.data.length || image.data.length > 2796204) {
      throw new RequestError(400, 'Invalid teaching image');
    }
    const data = Buffer.from(image.data, 'base64');
    if (data.length > 2 * 1024 * 1024 || data.toString('base64') !== image.data) {
      throw new RequestError(400, 'Invalid teaching image encoding');
    }
    return { data, mediaType: image.mediaType };
  });
  return { messages, images };
}

async function readTurn(request, { withImages, withMaterials, withCourseware, withWorkshop, compiling, cinematic }) {
  if (!/^application\/json(?:\s*;|$)/i.test(request.headers['content-type'] ?? '')) {
    throw new RequestError(415, 'Expected application/json');
  }

  const maxBytes = withWorkshop ? workshopByteLimit : withCourseware ? maxCoursewareBytes :
    withMaterials ? maxMaterialTurnBytes : withImages ? 7 * maxBodyBytes : maxBodyBytes;
  const chunks = [];
  let size = 0;
  for await (const chunk of request.iterator({ destroyOnReturn: false })) {
    size += chunk.length;
    if (size > maxBytes) throw new RequestError(413, 'Request body is too large');
    chunks.push(chunk);
  }

  let payload;
  try {
    payload = JSON.parse(utf8.decode(Buffer.concat(chunks)));
  } catch {
    throw new RequestError(400, 'Invalid JSON');
  }
  if (compiling) {
    if (!payload || Object.keys(payload).length !== 1 || !Array.isArray(payload.pages)) {
      throw new RequestError(400, 'Expected native courseware pages');
    }
    return { pages: payload.pages };
  }
  if (cinematic) return payload;
  if (withCourseware) {
    const courseware = validateCoursewareTurn(payload);
    if (!courseware) throw new RequestError(400, 'Expected a bounded courseware request');
    return { courseware };
  }
  if (withWorkshop) {
    const workshop = validateWorkshop(payload);
    if (!workshop) throw new RequestError(400, 'Expected a bounded teaching workshop request');
    return { workshop };
  }
  if (!withMaterials) return validate(payload, withImages);
  const validated = validateMaterialTurn(payload);
  if (!validated) throw new RequestError(400, 'Expected a bounded teaching question and material excerpts');
  return validated;
}

export function createService({
  secret, engine, allowImages = true, timeoutMs = turnTimeout,
  dialogueTimeoutMs = longTurnTimeout,
  maxConcurrentTurns = defaultMaxTurns,
  maxImageTurns = defaultMaxImageTurns,
  maxQueued = defaultMaxQueued,
  queueWaitTimeoutMs = defaultQueueWaitMs,
}) {
  if (typeof secret !== 'string' || !secret.trim()) throw new Error('HARNESS_SERVICE_SECRET is required');
  const token = Buffer.from('Bearer ' + secret);
  const queue = new TurnAdmissionQueue({
    maxConcurrent: maxConcurrentTurns,
    maxImageConcurrent: maxImageTurns,
    maxQueued,
    waitTimeoutMs: queueWaitTimeoutMs,
  });
  return createServer({ requestTimeout: 30_000, headersTimeout: 10_000 }, async (request, response) => {
    if (request.method === 'GET' && request.url === '/health') {
      json(response, 200, { status: 'ok', active: queue.active, queued: queue.waiting.length });
      return;
    }
    const withImages = request.url === '/v1/teaching-image-turn';
    const imageCapability = withImages && request.method === 'GET';
    const pluginListing = request.url === pluginsPath && request.method === 'GET';
    const withMaterials = request.url === materialTurnPath;
    const withCourseware = request.url === coursewarePath;
    const withWorkshop = request.url === workshopPath;
    const compiling = request.url === compilerPath;
    const cinematicCompile = request.url === cinematicCompilerPath;
    const cinematicProof = request.url === cinematicProofPath;
    if (!imageCapability && !pluginListing && (request.method !== 'POST' ||
        (!withImages && !withMaterials && !withCourseware &&
          !withWorkshop && !compiling && !cinematicCompile && !cinematicProof && request.url !== '/v1/turn'))) {
      json(response, 404, { error: 'Not found' });
      return;
    }
    const supplied = Buffer.from(request.headers.authorization ?? '');
    if (supplied.length !== token.length || !timingSafeEqual(supplied, token)) {
      response.setHeader('www-authenticate', 'Bearer');
      json(response, 401, { error: 'Unauthorized' });
      return;
    }
    if (pluginListing) {
      const payload = typeof engine?.listPlugins === 'function'
        ? engine.listPlugins()
        : { driver: null, provider: null, model: null, hostPlugins: [], profiles: [] };
      json(response, 200, payload);
      return;
    }
    if (imageCapability) {
      json(response, 200, { allowed: allowImages });
      return;
    }
    if (withImages && !allowImages) {
      json(response, 503, { error: 'The configured teaching model has no image input' });
      return;
    }

    // Serve local CPU compilers above the WAN LLM turn gate so slow LLM calls never 503 slide compiles
    if (cinematicCompile || cinematicProof || compiling) {
      try {
        if (cinematicCompile || cinematicProof) {
          const input = await readTurn(request, { cinematic: true });
          if (cinematicCompile && (!input || !validCinematicCopy(input.profile, input.copy))) {
            throw new RequestError(400, 'Invalid teaching scene input');
          }
          if (cinematicProof && (typeof input?.sceneWire !== 'string' || !input.receipt)) {
            throw new RequestError(400, 'Missing scene or browser inspection');
          }
          try {
            const { compileTeachingCinematic, verifyTeachingCinematic } = await import('./courseware-compiler.mjs');
            json(response, 200, cinematicCompile ? compileTeachingCinematic(input.profile, input.copy)
              : verifyTeachingCinematic(input.sceneWire, input.receipt));
          } catch {
            throw new RequestError(422, 'Scene or browser proof did not meet the production renderer contract');
          }
          return;
        }
        const { pages } = await readTurn(request, { compiling });
        let slides;
        try {
          const { compileTeachingSlides } = await import('./courseware-compiler.mjs');
          slides = compileTeachingSlides(pages);
        } catch {
          throw new RequestError(422, 'Invalid native courseware');
        }
        json(response, 200, { slides });
      } catch (error) {
        if (response.destroyed) return;
        if (error instanceof RequestError) {
          if (error.status === 413) response.setHeader('connection', 'close');
          json(response, error.status, { error: error.message });
        } else {
          json(response, 500, { error: 'Compilation failed' });
        }
      }
      return;
    }

    const disconnect = new AbortController();
    const abort = () => disconnect.abort();
    response.once('close', abort);
    let acquired = false;
    let deadline;
    try {
      const { messages, images, question, materials, courseware, workshop } = await readTurn(request, {
        withImages, withMaterials, withCourseware, withWorkshop,
      });
      await queue.acquire(withImages, disconnect.signal);
      acquired = true;
      deadline = AbortSignal.timeout(withCourseware || withWorkshop ? dialogueTimeoutMs : timeoutMs);
      const signal = AbortSignal.any([disconnect.signal, deadline]);
      let result;
      if (withCourseware) result = await engine.coursewareTurn(courseware, signal);
      else if (withWorkshop) result = await engine.workshopTurn(workshop, signal);
      else if (withMaterials) result = await engine.materialTurn(question, materials, signal);
      else if (withImages) result = await engine.imageTurn(messages, signal, images);
      else result = await engine.turn(messages, signal);
      if (!response.destroyed) json(response, 200, result);
    } catch (error) {
      if (response.destroyed) return;
      if (error instanceof RequestError) {
        if (error.status === 413) response.setHeader('connection', 'close');
        json(response, error.status, { error: error.message });
      } else if (error?.name === 'AttachmentError') {
        json(response, 400, { error: 'Teaching image could not be read within the configured limits' });
      } else if (withMaterials && error instanceof TeachingMaterialTurnError) {
        json(response, deadline?.aborted ? 504 : 502, {
          error: deadline?.aborted ? 'Model turn timed out' : 'Teaching material turn failed',
          ...error.receipt,
        });
      } else if (withWorkshop && error instanceof WorkshopTurnError) {
        json(response, deadline?.aborted ? 504 : 502, { error: 'Workshop action failed', errorCode: error.code });
      } else if (deadline?.aborted) {
        json(response, 504, { error: 'Model turn timed out' });
      } else {
        json(response, 502, { error: 'Model turn failed' });
      }
    } finally {
      if (acquired) queue.release(withImages);
      response.off('close', abort);
    }
  });
}

export function validateProviderURL(value) {
  const baseURL = value?.trim() || 'https://api.deepseek.com/anthropic';
  const parsed = new URL(baseURL);
  const authority = /^https?:\/\/([^/?#]+)/i.exec(baseURL)?.[1];
  const exactLoopback = /^(127\.0\.0\.1|\[::1\]|localhost)(?::[0-9]+)?$/i.test(authority ?? '');
  if (
    parsed.username || parsed.password || /[?#]/.test(baseURL) ||
    (parsed.protocol !== 'https:' && !(parsed.protocol === 'http:' && exactLoopback))
  ) {
    throw new Error('Provider URL must use HTTPS or an explicit loopback HTTP fixture, with no credentials, query, or fragment');
  }
  return parsed.href.replace(/\/+$/, '');
}

async function main() {
  const {
    HARNESS_SERVICE_SECRET: secret,
    DEEPSEEK_API_KEY: key,
    DEEPSEEK_MODEL: model,
    DEEPSEEK_BASE_URL: baseURL,
    DSH_LLM_DRIVER: driver = 'deepseek-api-key',
    DSH_EXTRA_PLUGINS: rawExtraPlugins = '',
    PORT: rawPort = '3081',
  } = process.env;
  if (!secret?.trim() || !model?.trim() || !key?.trim()) {
    throw new Error('HARNESS_SERVICE_SECRET, DEEPSEEK_MODEL and DEEPSEEK_API_KEY are required');
  }
  const { parseExternalPluginSpecs } = await import('./plugin-host.mjs');
  const extraPlugins = parseExternalPluginSpecs(rawExtraPlugins);
  const port = Number(rawPort);
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('Invalid PORT');
  const providerURL = validateProviderURL(baseURL);
  const endpoint = new URL(providerURL.replace(/\/+$/, '') + '/v1/messages');
  const transport = globalThis.fetch;
  // The provider supports uploading persistent Files before a Messages call. This service
  // only permits Messages, so the stock adapter sends its normalized image inline.
  globalThis.fetch = (input, init) => {
    const url = new URL(input instanceof Request ? input.url : input);
    const method = init?.method ?? (input instanceof Request ? input.method : 'GET');
    if (url.href !== endpoint.href || method !== 'POST') {
      throw new Error('Only the configured Messages endpoint is available');
    }
    return transport(input, { ...init, redirect: 'error' });
  };
  const { createEngine } = await import('./engine.mjs');
  const engine = await createEngine({
    model: model.trim(),
    baseURL: providerURL,
    driver: driver.trim() || 'deepseek-api-key',
    extraPlugins,
  });
  const imageSetting = (process.env.DEEPSEEK_IMAGE_INPUT || 'auto').toLowerCase();
  const allowImages = imageSetting === 'auto' ? ['deepseek-flash', 'deepseek-v4.1-flash'].includes(model.trim()) : imageSetting === 'true';
  const server = createService({ secret, engine, allowImages });
  server.once('error', () => {
    console.error('Harness service could not listen');
    process.exitCode = 1;
    void engine.close();
  });
  server.listen(port, '0.0.0.0', () => console.log('Harness service listening on port ' + port));
  const close = () => server.close(() => { void engine.close(); });
  process.once('SIGINT', close);
  process.once('SIGTERM', close);
}

if (import.meta.main) {
  main().catch(() => {
    console.error('Harness service startup failed. Check required environment and provider configuration.');
    process.exitCode = 1;
  });
}

import { randomUUID } from 'node:crypto';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { Context } from '@deepseek-ai/cordis';
import AgentRegistry from '@deepseek-ai/dsh-agent';
import AgentLoop from '@deepseek-ai/dsh-agent-loop';
import LlmRuntime, {
  createAssistantMessage, createSystemMessage, createUserMessage,
} from '@deepseek-ai/dsh-llm';
import SessionStore, { SessionId } from '@deepseek-ai/dsh-session';
import SessionProjectionRegistry from '@deepseek-ai/dsh-session-projection';
import SystemPrompt from '@deepseek-ai/dsh-system-prompt';
import ToolRuntime from '@deepseek-ai/dsh-tools';
import {
  materialSystemPrompt, teachingMaterialPlugin, TeachingMaterialTurnError,
} from './teaching-material.mjs';
import { coursewarePlugin, coursewareSystem, validateCoursewareTurn } from './courseware.mjs';
import { NativeQuestions, validateWorkshop, workshopPlugin, workshopSystem, WorkshopTurnError } from './teaching-workshop.mjs';
import {
  createBuiltinProfiles, createLlmDriverPlugin, loadExternalPlugin,
} from './plugin-host.mjs';

function textBlock(text) {
  return [{ type: 'text', text }];
}

function userMessage(content, images = []) {
  return createUserMessage({
    content: [...textBlock(content), ...images.map(attachment => ({ type: 'image', attachment }))],
    source: { kind: 'user' },
  });
}

function installHistory(session, { system, history, model, provider }) {
  const surface = { surfaceOp: 'append' };
  session.append('system/message', {
    turn: 0, step: 0, message: createSystemMessage(system),
  }, surface);

  for (const { role, content } of history) {
    if (role === 'user') {
      session.append('user/message', userMessage(content), surface);
    } else {
      session.append('assistant/message', {
        turn: 0,
        step: 0,
        message: createAssistantMessage({ content: textBlock(content), source: { provider, model } }),
        stream: [],
      }, surface);
    }
  }
}

function formatUsage(usage) {
  if (usage === undefined || usage.totalTokens === 0) return undefined;
  const prompt = usage.inputTokens + (usage.cacheReadTokens ?? 0) + (usage.cacheWriteTokens ?? 0);
  const completion = usage.outputTokens;
  return {
    prompt_tokens: prompt,
    completion_tokens: completion,
    total_tokens: prompt + completion,
    cache_read_input_tokens: usage.cacheReadTokens,
    cache_creation_input_tokens: usage.cacheWriteTokens,
    reasoning_tokens: usage.reasoningTokens,
  };
}

function formatMeasuredUsage(usage) {
  if (!usage || ![usage.inputTokens, usage.outputTokens].every(value =>
    Number.isSafeInteger(value) && value >= 0,
  )) return;
  const fields = formatUsage(usage);
  // The official adapter initializes absent counters to zero. This nonempty
  // input and the emitted tool call or answer necessarily consume both kinds.
  if (fields?.prompt_tokens > 0 && fields.completion_tokens > 0 && Object.values(fields).every(value =>
    value === undefined || (Number.isSafeInteger(value) && value >= 0),
  )) return fields;
}

function sumMeasuredUsage(measured) {
  if (!measured.length) return;
  const total = {};
  for (const step of measured) {
    for (const [key, value] of Object.entries(step)) {
      if (value !== undefined) total[key] = (total[key] ?? 0) + value;
    }
  }
  if (Object.values(total).every(Number.isSafeInteger)) return total;
}

export async function createEngine({
  model,
  baseURL,
  attachmentDir,
  driver = process.env.DSH_LLM_DRIVER || 'deepseek-api-key',
  extraPlugins = [],
  llmPlugin,
}) {
  const ctx = new Context();
  const hostPlugins = [];
  const driverSpec = await createLlmDriverPlugin({
    driver, baseURL, model, attachmentDir, customPlugin: llmPlugin,
  });
  const provider = driverSpec.provider;
  const profiles = createBuiltinProfiles();

  try {
    await ctx.plugin(LlmRuntime);
    hostPlugins.push({ id: 'llm-runtime', kind: 'core' });
    if (attachmentDir) {
      const { default: LocalAttachments } = await import('@deepseek-ai/dsh-attachment-local');
      await ctx.plugin(LocalAttachments, {
        dshHome: attachmentDir, maxImageBytes: 2 * 1024 * 1024, maxImagesPerMessage: 2,
        maxMessageImageBytes: 4 * 1024 * 1024, maxImagePixels: 8_000_000, maxImageDimension: 4096,
        normalizedImageMaxPixels: 2_000_000, normalizedImageMaxDimension: 2048,
        normalizedImageMaxBytes: 1024 * 1024, imageCompressionConcurrency: 1,
      });
      hostPlugins.push({ id: 'attachment-local', kind: 'core' });
    }
    await ctx.plugin(SessionStore);
    await ctx.plugin(SessionProjectionRegistry);
    await ctx.plugin(SystemPrompt, { includeHarnessIdentity: false, includeRuntimeContext: false });
    await ctx.plugin(ToolRuntime);
    await ctx.plugin(NativeQuestions);
    hostPlugins.push(
      { id: 'session-store', kind: 'core' },
      { id: 'session-projection-registry', kind: 'core' },
      { id: 'system-prompt', kind: 'core' },
      { id: 'tool-runtime', kind: 'core' },
      { id: 'native-questions', kind: 'core' },
    );
    await ctx.plugin({
      name: 'deny-tools',
      inject: ['tools'],
      apply(scope) {
        scope.tools.setExecutor({
          describe() {
            return { schemas: [], knownNames: [] };
          },
          async execute() {
            throw new Error('Tools are disabled');
          },
        });
      },
    });
    await ctx.plugin(AgentRegistry);
    await ctx.plugin(AgentLoop, { agents: [] });
    hostPlugins.push(
      { id: 'deny-tools', kind: 'policy' },
      { id: 'agent-registry', kind: 'core' },
      { id: 'agent-loop', kind: 'core' },
    );
    for (const entry of driverSpec.plugins) {
      await ctx.plugin(entry.plugin, entry.config);
    }
    hostPlugins.push(...driverSpec.descriptors);

    for (const spec of extraPlugins) {
      if (typeof spec === 'string') {
        const loaded = await loadExternalPlugin(spec);
        await ctx.plugin(loaded.plugin);
        hostPlugins.push({ id: loaded.id, kind: 'external', specifier: loaded.specifier });
      } else if (spec && (typeof spec === 'function' || typeof spec.apply === 'function')) {
        await ctx.plugin(spec, spec.config);
        hostPlugins.push({ id: spec.name || 'inline-cordis-plugin', kind: 'external' });
      } else {
        throw new Error('Invalid Cordis extraPlugin entry');
      }
    }

    if (ctx.agents === undefined || ctx.agentLoop === undefined || ctx.llm === undefined) {
      throw new Error('Harness composition did not start');
    }
  } catch (error) {
    await ctx.fiber.dispose();
    throw error;
  }

  let warmImageEnginePromise = null;
  let warmImageDirectory = null;

  async function getWarmImageEngine() {
    if (attachmentDir) return { turn: runTurn };
    if (!warmImageEnginePromise) {
      warmImageEnginePromise = (async () => {
        warmImageDirectory = await mkdtemp(join(tmpdir(), 'teaching-images-shared-'));
        return createEngine({
          model, baseURL, attachmentDir: warmImageDirectory, driver, extraPlugins, llmPlugin,
        });
      })().catch(error => {
        warmImageEnginePromise = null;
        throw error;
      });
    }
    return warmImageEnginePromise;
  }

  return {
    async close() {
      try {
        if (warmImageEnginePromise) {
          const warm = await warmImageEnginePromise.catch(() => null);
          await warm?.close?.();
        }
      } finally {
        if (warmImageDirectory) {
          await rm(warmImageDirectory, { recursive: true, force: true }).catch(() => {});
          warmImageDirectory = null;
        }
        await ctx.fiber.dispose();
      }
    },
    listPlugins: () => ({
      driver: driverSpec.driver,
      provider,
      model,
      hostPlugins: hostPlugins.map(item => ({ ...item })),
      profiles: profiles.map(item => ({ ...item })),
    }),
    async imageTurn(messages, signal, images) {
      const warmEngine = await getWarmImageEngine();
      return warmEngine.turn(messages, signal, images);
    },
    turn: runTurn,
    materialTurn(question, materials, signal) {
      return runTurn([
        { role: 'system', content: materialSystemPrompt(materials.length) },
        { role: 'user', content: question },
      ], signal, [], { materials });
    },
    coursewareTurn(input, signal) {
      const courseware = validateCoursewareTurn(input);
      if (!courseware) throw new Error('Invalid courseware request');
      return runTurn([
        { role: 'system', content: coursewareSystem(courseware) },
        { role: 'user', content: JSON.stringify(courseware) },
      ], signal, [], { courseware });
    },
    workshopTurn(input, signal) {
      const workshop = validateWorkshop(input);
      if (!workshop) throw new Error('Invalid workshop request');
      return runTurn([
        { role: 'system', content: workshopSystem(workshop) },
        { role: 'user', content: JSON.stringify(workshop) },
      ], signal, [], { workshop });
    },
    profileTurn(profileId, input, signal) {
      switch (profileId) {
        case 'default-text':
          return runTurn(input.messages, signal);
        case 'teaching-image':
          return this.imageTurn(input.messages, signal, input.images);
        case 'teaching-material':
          return this.materialTurn(input.question, input.materials, signal);
        case 'courseware':
          return this.coursewareTurn(input, signal);
        case 'teaching-workshop':
          return this.workshopTurn(input, signal);
        default:
          throw new Error(`Unknown harness turn profile: ${String(profileId)}`);
      }
    },
  };

  async function runTurn(messages, signal, images = [], { materials, courseware, workshop } = {}) {
    const materialReads = new Set();
    const submittedCourseware = {};
    const workshopOutput = {};
    const measured = [];
    let modelAttempts = 0;
    let assistant;
    let finish;
    let unsubscribe;
    let handle;

    function cancel() {
      handle.agent.cancel({ kind: 'user' });
    }

    let attachments = [];
    try {
      signal.throwIfAborted();
      const finalMessage = messages.at(-1);
      if (finalMessage?.role !== 'user') throw new Error('A Harness turn must end with a user message');
      if (images.length && !ctx.attachments) throw new Error('Use imageTurn to submit teaching images');
      attachments = images.length ? await ctx.attachments.saveImages(images) : [];
      const system = messages[0].role === 'system' ? messages[0].content : '';
      const history = messages.slice(messages[0].role === 'system' ? 1 : 0, -1);

      handle = await ctx.agents.create({
        sessionId: SessionId(randomUUID()),
        agentOptions: {
          provider, model,
          ...(courseware || workshop ? { maxTokens: 7800 } : {}),
        },
        signal,
        async setup(scope, agent) {
          if (materials) await scope.plugin(teachingMaterialPlugin(materials, materialReads));
          if (courseware) await scope.plugin(coursewarePlugin(courseware, submittedCourseware));
          if (workshop) await scope.plugin(workshopPlugin(workshop, workshopOutput));
          scope.systemPrompt.section({
            name: 'request-system', order: 0, interpolate: false, text: system,
          });
          installHistory(agent.session, { system, history, model, provider });
          unsubscribe = scope.on('session/event', (session, event) => {
            if (session !== agent.session) return;
            if (event.type === 'assistant/message') assistant = event.data;
            if (event.type === 'turn/end') finish = event.data.reason.kind;
            if ((materials || courseware || workshop) &&
                (event.type === 'assistant/message' || event.type === 'assistant/attempt')) {
              modelAttempts += 1;
              const usage = event.data.usage ?? event.data.stream.findLast(record =>
                record.type === 'chunk' && record.chunk.type === 'usage',
              )?.chunk.usage;
              const snapshot = formatMeasuredUsage(usage);
              if (snapshot) measured.push(snapshot);
            }
          });
        },
      });

      signal.addEventListener('abort', cancel, { once: true });
      signal.throwIfAborted();
      handle.agent.followup(userMessage(finalMessage.content, attachments));
      await handle.agent.whenIdle();
      signal.throwIfAborted();
      if (finish !== 'completed' || assistant === undefined) throw new Error('Model turn failed');
      const { message, usage, stream } = assistant;
      if (workshop) {
        const total = sumMeasuredUsage(measured);
        const stop = stream.findLast(record => record.type === 'chunk' && record.chunk.type === 'finish');
        if (!workshopOutput.value || modelAttempts < 1 || modelAttempts > 4 || measured.length !== modelAttempts || !total ||
            stop?.chunk.reason.kind !== 'tool-calls') throw Error('Workshop turn did not finish with a measured native action');
        return { submission: workshopOutput.value, model: message.source.model, usage: total };
      }
      if (courseware) {
        const total = sumMeasuredUsage(measured);
        const stop = stream.findLast(record => record.type === 'chunk' && record.chunk.type === 'finish');
        if (!submittedCourseware.value || modelAttempts !== 1 || measured.length !== 1 || !total ||
            stop?.chunk.reason.kind !== 'tool-calls') {
          throw new Error('Courseware turn did not finish with a measured tool result');
        }
        return { submission: submittedCourseware.value, model: message.source.model, usage: total };
      }
      const text = message.content.filter(block => block.type === 'text').map(block => block.text).join('');
      if (!text.trim()) throw new Error('Model returned no text');
      // The official loop records the requested model in source, even when the
      // provider returns a different model identifier for an alias.
      if (!materials) return { text, model: message.source.model, usage: formatUsage(usage) };

      const total = sumMeasuredUsage(measured);
      if (!materialReads.size || modelAttempts < 2 || measured.length !== modelAttempts || !total) {
        throw new Error('Teaching material turn did not complete with measured reads');
      }
      return { text, model: message.source.model, usage: total, materialReads: [...materialReads] };
    } catch (error) {
      if (workshop) throw new WorkshopTurnError(workshopOutput.rejection);
      if (!materials) throw error;
      const usage = sumMeasuredUsage(measured);
      const receipt = usage ? { model, usage } : {};
      throw new TeachingMaterialTurnError(receipt);
    } finally {
      signal.removeEventListener('abort', cancel);
      unsubscribe?.();
      await handle?.dispose();
      if (attachments.length && attachmentDir) {
        await Promise.all(
          attachments.map(item => {
            const target = typeof item === 'string' ? item : item?.path;
            return target ? rm(target, { force: true }).catch(() => {}) : Promise.resolve();
          }),
        );
      }
    }
  }
}

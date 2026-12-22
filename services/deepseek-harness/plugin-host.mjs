import { dirname, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import * as DeepSeekProvider from '@deepseek-ai/dsh-llm-deepseek-api-key';

const HERE_DIR = dirname(fileURLToPath(import.meta.url));
const ALLOWED_PACKAGE_RE = /^@deepseek-ai\/dsh-[a-z0-9-]+$/;
const ALLOWED_LOCAL_PLUGIN_RE = /^\.\/plugins\/[a-z0-9][a-z0-9_-]*\.mjs$/;

export function isAllowedExternalPluginSpecifier(specifier) {
  if (typeof specifier !== 'string') return false;
  const trimmed = specifier.trim();
  if (!trimmed || trimmed.includes('..') || trimmed.includes('\\')) return false;
  return ALLOWED_PACKAGE_RE.test(trimmed) || ALLOWED_LOCAL_PLUGIN_RE.test(trimmed);
}

export function parseExternalPluginSpecs(raw) {
  if (raw === undefined || raw === null) return [];
  let items;
  if (Array.isArray(raw)) {
    items = raw;
  } else if (typeof raw === 'string') {
    const trimmed = raw.trim();
    if (!trimmed) return [];
    if (trimmed.startsWith('[')) {
      const parsed = JSON.parse(trimmed);
      if (!Array.isArray(parsed)) throw new Error('DSH_EXTRA_PLUGINS JSON value must be an array');
      items = parsed;
    } else {
      items = trimmed.split(',').map(item => item.trim()).filter(Boolean);
    }
  } else {
    throw new Error('DSH_EXTRA_PLUGINS must be a comma-separated string or JSON array');
  }
  const validated = [];
  for (const item of items) {
    if (!isAllowedExternalPluginSpecifier(item)) {
      throw new Error(`Disallowed DSH Cordis plugin specifier: ${String(item)}`);
    }
    validated.push(item.trim());
  }
  return validated;
}

export async function loadExternalPlugin(specifier) {
  if (!isAllowedExternalPluginSpecifier(specifier)) {
    throw new Error(`Disallowed DSH Cordis plugin specifier: ${String(specifier)}`);
  }
  const trimmed = specifier.trim();
  const target = trimmed.startsWith('./')
    ? pathToFileURL(resolve(HERE_DIR, trimmed)).href
    : trimmed;
  const mod = await import(target);
  const plugin = mod?.default ?? mod;
  if (!plugin || (typeof plugin !== 'function' && typeof plugin.apply !== 'function')) {
    throw new Error(`Invalid Cordis plugin export from ${trimmed}`);
  }
  return { id: plugin.name || trimmed, specifier: trimmed, plugin };
}

export async function createLlmDriverPlugin({
  driver = 'deepseek-api-key',
  baseURL,
  model,
  attachmentDir,
  customPlugin,
} = {}) {
  const normalizedDriver = String(driver || 'deepseek-api-key').trim() || 'deepseek-api-key';
  const inputModalities = attachmentDir ? ['text', 'image'] : ['text'];
  if (customPlugin) {
    const customName = customPlugin.name || 'custom-llm-driver';
    return {
      driver: normalizedDriver,
      provider: customPlugin.provider || 'custom',
      plugins: [{ plugin: customPlugin, config: customPlugin.config }],
      descriptors: [{ id: customName, kind: 'driver' }],
    };
  }
  const providerConfig = {
    baseURL,
    models: [{ id: model, inputModalities }],
  };
  if (normalizedDriver === 'deepseek-api-key') {
    return {
      driver: normalizedDriver,
      provider: 'deepseek-official',
      plugins: [{ plugin: DeepSeekProvider, config: providerConfig }],
      descriptors: [{ id: DeepSeekProvider.name || 'llm-deepseek-api-key', kind: 'driver' }],
    };
  }
  if (normalizedDriver === 'deepseek-retry') {
    const retryMod = await import('@deepseek-ai/dsh-llm-retry');
    const retryPlugin = retryMod?.default ?? retryMod;
    return {
      driver: normalizedDriver,
      provider: 'deepseek-official',
      plugins: [
        { plugin: DeepSeekProvider, config: providerConfig },
        { plugin: retryPlugin },
      ],
      descriptors: [
        { id: DeepSeekProvider.name || 'llm-deepseek-api-key', kind: 'driver' },
        { id: retryPlugin.name || 'llm-retry', kind: 'driver-middleware' },
      ],
    };
  }
  throw new Error(`Unsupported DSH_LLM_DRIVER: ${normalizedDriver}`);
}

export function createBuiltinProfiles() {
  return [
    {
      id: 'default-text',
      kind: 'builtin',
      description: 'Restricted text conversation turn',
      capabilities: ['text'],
    },
    {
      id: 'teaching-image',
      kind: 'builtin',
      description: 'Ephemeral isolated image reading turn',
      capabilities: ['text', 'image'],
    },
    {
      id: 'teaching-material',
      kind: 'builtin',
      description: 'Scoped teaching material native reader turn',
      capabilities: ['text', 'native-tools:material'],
    },
    {
      id: 'courseware',
      kind: 'builtin',
      description: 'Native courseware slide authoring turn',
      capabilities: ['text', 'native-tools:courseware'],
      maxTokens: 7800,
    },
    {
      id: 'teaching-workshop',
      kind: 'builtin',
      description: 'Interactive teaching workshop turn',
      capabilities: ['text', 'native-tools:workshop'],
      maxTokens: 7800,
    },
  ];
}

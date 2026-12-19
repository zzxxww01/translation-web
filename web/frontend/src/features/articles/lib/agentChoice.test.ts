// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from 'vitest';
import { loadModel } from '@/features/skills/models';
import { loadHarness } from '@/features/skills/harness';
import { ARTICLE_HARNESSES, loadAgentChoice, rememberedModel, saveAgentChoice } from './agentChoice';

describe('agentChoice', () => {
  beforeEach(() => localStorage.clear());

  it('lists Codex first and defaults to it', () => {
    expect(ARTICLE_HARNESSES.map(item => item.id)).toEqual(['codex', 'claude', 'antigravity']);
    expect(loadAgentChoice()).toEqual({ harness: 'codex', model: '' });
  });

  it('remembers the model per agent in the same place as the Agent page', () => {
    saveAgentChoice({ harness: 'claude', model: ' opus ' });
    expect(loadAgentChoice()).toEqual({ harness: 'codex', model: '' });
    saveAgentChoice({ harness: 'codex', model: 'gpt-5.5-codex' });
    expect(loadHarness('four-step-translate', 'claude')).toBe('codex');
    expect(loadModel('four-step-translate', 'claude')).toBe('opus');
    expect(rememberedModel('codex')).toBe('gpt-5.5-codex');
    expect(loadAgentChoice()).toEqual({ harness: 'codex', model: 'gpt-5.5-codex' });
    expect(loadAgentChoice('claude')).toEqual({ harness: 'claude', model: 'opus' });
  });

  it('only picks from the allowed agents', () => {
    saveAgentChoice({ harness: 'codex', model: '' });
    expect(loadAgentChoice(undefined, ['claude', 'antigravity'])).toBeNull();
    expect(loadAgentChoice('codex', ['claude'])).toBeNull();
    expect(loadAgentChoice('claude', ['claude'])?.harness).toBe('claude');
  });
});

it('uses Codex for articles and media despite a stale Claude choice and model ID', async () => {
  const { tool } = await import('@/features/leaf/api');
  const names = ['four-step-translate', 'podcast-cn-dubber', 'video-bilingual-subber'];
  localStorage.setItem('translation.agent.model.codex-v1', '1');
  localStorage.setItem('translation.agent.model', JSON.stringify(Object.fromEntries(names.map(id => [id, 'claude']))));
  localStorage.setItem('translation.agent.concrete-model', JSON.stringify(Object.fromEntries(names.map(id => [id + ':codex', 'claude-opus-4']))));
  for (const choice of [loadAgentChoice(), tool('podcast'), tool('subtitle'), tool('transcript')]) {
    expect(choice).toEqual({ harness: 'codex', model: '' });
  }
  localStorage.clear();
});

// @vitest-environment jsdom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Composer } from './components/Composer';
import { CHAT_AGENT } from './agents';
import { loadDraftFiles, loadDraftText, saveDraftFiles, saveDraftText } from './drafts';

const { sendMessage } = vi.hoisted(() => ({ sendMessage: vi.fn() }));
vi.mock('./api', () => ({ sendMessage, skillsApi: { interrupt: vi.fn() } }));
vi.mock('sonner', () => ({ toast: { error: vi.fn() } }));

describe('drafts', () => {
  beforeEach(() => localStorage.clear());

  it('keeps text per conversation and forgets empty drafts', () => {
    saveDraftText('a', '写了一半');
    saveDraftText('b', '另一条');
    expect(loadDraftText('a')).toBe('写了一半');
    saveDraftText('a', '');
    expect(loadDraftText('a')).toBe('');
    expect(JSON.parse(localStorage.getItem('translation.agent.drafts')!)).toEqual({ b: '另一条' });
  });

  it('keeps attachments in memory', () => {
    const file = new File(['x'], 'a.txt');
    saveDraftFiles('a', [file]);
    expect(loadDraftFiles('a')).toEqual([file]);
    saveDraftFiles('a', []);
    expect(loadDraftFiles('a')).toEqual([]);
  });
});

describe('Composer draft', () => {
  let root: Root;
  let host: HTMLDivElement;

  const render = async (runId: string) => {
    await act(async () => {
      root.render(
        <QueryClientProvider client={new QueryClient()}>
          <Composer key={runId} runId={runId} agent={CHAT_AGENT} status="idle" hasPendingQuestion={false} maxUploadMb={95} />
        </QueryClientProvider>,
      );
    });
  };
  const textarea = () => host.querySelector('textarea')!;
  const type = async (text: string) => {
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!;
      setter.call(textarea(), text);
      textarea().dispatchEvent(new Event('input', { bubbles: true }));
    });
  };

  beforeEach(() => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    localStorage.clear();
    sendMessage.mockReset().mockResolvedValue(undefined);
    host = document.createElement('div');
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(() => {
    act(() => root.unmount());
    host.remove();
  });

  it('restores unsent text after switching conversations', async () => {
    await render('a');
    await type('还没发的话');
    await render('b');
    expect(textarea().value).toBe('');
    await render('a');
    expect(textarea().value).toBe('还没发的话');
  });

  it('clears the draft once sent', async () => {
    await render('a');
    await type('发出去');
    const send = Array.from(host.querySelectorAll('button')).find(el => el.textContent?.includes('发送'))!;
    await act(async () => { send.click(); });
    expect(sendMessage).toHaveBeenCalled();
    expect(textarea().value).toBe('');
    expect(loadDraftText('a')).toBe('');
  });
});

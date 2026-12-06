// @vitest-environment jsdom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Composer } from './components/Composer';
import { ReportCard } from './components/ChatItems';
import { CHAT_AGENT } from './agents';
import { filterCommands, pickAction, slashQuery } from './slash';
import type { SlashCommand } from './types';

const COMMANDS: SlashCommand[] = [
  { name: '/status', description: '状态', route: 'page', takes_arg: false },
  { name: '/usage', description: '用量', route: 'page', takes_arg: false },
  { name: '/model', description: '模型', route: 'page', takes_arg: true },
  { name: '/effort', description: '推理强度', route: 'page', takes_arg: true },
  { name: '/compact', description: '压缩', route: 'cli', takes_arg: false },
  { name: '/server-dev', description: '研发', route: 'skill', takes_arg: true },
];

const { sendMessage, commands } = vi.hoisted(() => ({ sendMessage: vi.fn(), commands: vi.fn() }));
vi.mock('./api', () => ({ sendMessage, skillsApi: { interrupt: vi.fn(), commands }, fileUrl: vi.fn() }));
vi.mock('sonner', () => ({ toast: { error: vi.fn() } }));

describe('slash helpers', () => {
  it('only treats a single unfinished command word as a query', () => {
    expect(slashQuery('/')).toBe('/');
    expect(slashQuery('/Eff')).toBe('/eff');
    expect(slashQuery('/effort high')).toBeNull();
    expect(slashQuery('/home/zxw/a.html')).toBeNull();
    expect(slashQuery('看看 /status')).toBeNull();
  });

  it('puts prefix matches first and skills are inserted, not sent', () => {
    expect(filterCommands(COMMANDS, '/s').map(c => c.name)).toEqual(['/status', '/server-dev']);
    expect(filterCommands(COMMANDS, '/dev').map(c => c.name)).toEqual(['/server-dev']);
    expect(filterCommands(COMMANDS, '/').length).toBe(COMMANDS.length);
    expect(pickAction(COMMANDS[5])).toBe('insert');
    expect(pickAction(COMMANDS[3])).toBe('send');
  });
});

describe('Composer slash menu', () => {
  let root: Root;
  let host: HTMLDivElement;

  beforeEach(() => {
    localStorage.clear();
    sendMessage.mockReset().mockResolvedValue({});
    commands.mockReset().mockResolvedValue({ commands: COMMANDS });
    host = document.createElement('div');
    document.body.appendChild(host);
    root = createRoot(host);
  });
  afterEach(() => {
    act(() => root.unmount());
    host.remove();
  });

  const render = async (status: 'idle' | 'running' = 'idle') => {
    await act(async () => {
      root.render(
        <QueryClientProvider client={new QueryClient()}>
          <Composer runId="r1" agent={CHAT_AGENT} harness="claude" settings={{ effort: 'high' }} status={status}
            hasPendingQuestion={false} maxUploadMb={95} />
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
  const press = async (key: string) => {
    await act(async () => {
      textarea().dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }));
    });
  };
  const options = () => [...host.querySelectorAll('[role="option"]')].map(li => li.textContent);

  it('shows matching commands with current values and sends the highlighted one on Enter', async () => {
    await render();
    await type('/e');
    expect(options()).toEqual(['/effort推理强度当前：high']);
    await press('Enter');
    expect(sendMessage).toHaveBeenCalledWith('r1', expect.objectContaining({ message: '/effort', mode: 'now' }), expect.any(Function));
  });

  it('moves with arrow keys, inserts skills and closes on Escape', async () => {
    await render();
    await type('/s');
    await press('ArrowDown');
    await press('Enter');
    expect(sendMessage).not.toHaveBeenCalled();
    expect(textarea().value).toBe('/server-dev ');
    await type('/');
    await press('Escape');
    expect(options()).toEqual([]);
  });

  it('queues CLI commands while the agent works but answers page commands at once', async () => {
    await render('running');
    await type('/comp');
    await press('Enter');
    expect(sendMessage).toHaveBeenLastCalledWith('r1', expect.objectContaining({ message: '/compact', mode: 'queue' }), expect.any(Function));
    await type('/us');
    await press('Enter');
    expect(sendMessage).toHaveBeenLastCalledWith('r1', expect.objectContaining({ message: '/usage', mode: 'now' }), expect.any(Function));
  });
});

describe('ReportCard choices', () => {
  it('sends the chosen command and marks the current one', async () => {
    const host = document.createElement('div');
    const root = createRoot(host);
    const onChoose = vi.fn();
    await act(async () => {
      root.render(<ReportCard title="/effort · Claude" lines={['当前推理强度：high', '', '点下面选一个']} onChoose={onChoose}
        choices={[{ label: '默认', command: '/effort auto' }, { label: 'high', command: '/effort high', current: true }]} />);
    });
    const buttons = [...host.querySelectorAll('button')];
    expect(buttons.map(b => b.getAttribute('aria-pressed'))).toEqual(['false', 'true']);
    expect(buttons[1].textContent).toContain('当前');
    await act(async () => buttons[0].click());
    expect(onChoose).toHaveBeenCalledWith('/effort auto');
    act(() => root.unmount());
  });
});

// @vitest-environment jsdom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { substackApi } from '@/features/substack/api';
import { SlackSourceLink } from './SlackSourceLink';

let root: Root;
let host: HTMLDivElement;
beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function Where() {
  const location = useLocation();
  return <div>at {location.pathname}{location.search}</div>;
}

async function render() {
  await act(async () => root.render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={['/document/p1']}>
        <Routes>
          <Route path="/document/:id" element={<SlackSourceLink projectId="p1" />} />
          <Route path="/slack" element={<Where />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  ));
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)); });
}

it('links back to the Slack thread the article came from', async () => {
  vi.spyOn(substackApi, 'slackSource').mockResolvedValue({
    slack: { channel_id: 'C07BZ1KFT29', thread_ts: '1797129376.007669', channel_name: 'social' },
  });
  await render();
  expect(host.textContent).toContain('来自 Slack · #social');
  await act(async () => host.querySelector('button')!.click());
  expect(host.textContent).toBe('at /slack?tc=C07BZ1KFT29&t=1797129376.007669');
});

it('renders nothing for articles that were not imported from Slack', async () => {
  vi.spyOn(substackApi, 'slackSource').mockResolvedValue({ slack: null });
  await render();
  expect(host.textContent).toBe('');
});

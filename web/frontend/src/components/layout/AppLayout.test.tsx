// @vitest-environment jsdom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { beforeEach, afterEach, expect, it, vi } from 'vitest';
import { AppLayout } from './AppLayout';

vi.mock('./GlobalTaskIndicator', () => ({ GlobalTaskIndicator: () => null }));
vi.mock('@/shared/stores', () => ({ useDocumentStore: () => 'doc1' }));

let root: Root;
let host: HTMLDivElement;
let router: ReturnType<typeof createMemoryRouter>;

beforeEach(async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  host = document.body.appendChild(document.createElement('div'));
  root = createRoot(host);
  router = createMemoryRouter([{ path: '*', element: <AppLayout /> }], {
    initialEntries: ['/slack?thread=abc'],
  });
  await act(async () => root.render(<RouterProvider router={router} />));
});
afterEach(async () => {
  await act(async () => root.unmount());
  router.dispose();
  host.remove();
  vi.unstubAllGlobals();
});

const open = async () => {
  const trigger = host.querySelector<HTMLButtonElement>('button[aria-label="翻译与工具"]');
  expect(trigger).toBeTruthy();
  await act(async () => trigger!.click());
  return document.querySelector<HTMLElement>('nav[aria-label="主要功能"]')!;
};

it('keeps utilities off the masthead but reachable together, and remembers the last Slack thread', async () => {
  await act(async () => router.navigate('/workbench'));
  expect(host.querySelectorAll('header a')).toHaveLength(1);
  expect(host.querySelector('header')?.textContent).not.toContain('帖子翻译');
  const menu = await open();
  expect(Array.from(menu.querySelectorAll('a'), a => a.getAttribute('href'))).toEqual(
    expect.arrayContaining(['/slack?thread=abc', '/post', '/articles', '/wechat', '/media', '/skills', '/tools', '/workbench?classic=1']),
  );
  await act(async () => menu.querySelector<HTMLAnchorElement>('a[href="/post"]')!.click());
  expect(router.state.location.pathname).toBe('/post');
  expect(document.querySelector('nav[aria-label="主要功能"]')).toBeNull();
  expect(host.querySelector('header')?.textContent).toContain('帖子翻译');
  await act(async () => host.querySelector<HTMLAnchorElement>('header a')!.click());
  expect(router.state.location.pathname).toBe('/workbench');
  expect(router.state.location.search).toBe('');
});

it('retains document context in the glossary link and leaves the immersive editor alone', async () => {
  await act(async () => router.navigate('/document/doc1?view=side'));
  const menu = await open();
  const link = menu.querySelector<HTMLAnchorElement>('a[href^="/glossary"]')!;
  const params = new URLSearchParams(link.search);
  expect(params.get('from')).toBe('/document/doc1?view=side');
  expect(params.get('projectId')).toBe('doc1');
  expect(params.get('scope')).toBe('project');
  await act(async () => router.navigate('/document/doc1?mode=immersive'));
  expect(host.querySelector('header')).toBeNull();
});

it('keeps the old project link separate from the main workbench', async () => {
  await act(async () => router.navigate('/workbench?p=editing&tab=source'));
  expect(host.querySelector('header')?.textContent).toContain('原工作台');
  await act(async () => host.querySelector<HTMLAnchorElement>('header a')!.click());
  expect(router.state.location.search).toBe('');
  const menu = await open();
  expect(menu.querySelector('a[aria-label="原工作台"]')?.getAttribute('href')).toBe('/workbench?p=editing&tab=source');
});

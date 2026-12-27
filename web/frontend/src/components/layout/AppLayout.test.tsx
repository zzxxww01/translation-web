// @vitest-environment jsdom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { beforeEach, afterEach, expect, it, vi } from 'vitest';
import { AppLayout } from './AppLayout';
import { isClassicDesk } from './navItems';

vi.mock('./GlobalTaskIndicator', () => ({ GlobalTaskIndicator: () => null }));
vi.mock('@/shared/stores', () => ({ useDocumentStore: () => 'doc1' }));

let root: Root;
let host: HTMLDivElement;
let router: ReturnType<typeof createMemoryRouter>;

beforeEach(async () => {
  localStorage.clear();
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

const shortcuts = () => Array.from(host.querySelectorAll('header nav a:not(.leaf-home)'), a => a.getAttribute('href'));
const click = async (selector: string) => {
  const el = document.querySelector<HTMLElement>(selector);
  expect(el, selector).toBeTruthy();
  await act(async () => el!.click());
};
const open = async () => {
  await click('button[aria-label="更多功能"]');
  return document.querySelector<HTMLElement>('nav[aria-label="更多工具"]')!;
};

it('migrates a custom bar once without losing its order or hiding tools', async () => {
  localStorage.setItem('leaf.shortcuts.v1', JSON.stringify(['/media', '/wechat', '/skills', '/post']));
  await act(async () => router.navigate('/document/doc1?mode=immersive'));
  await act(async () => router.navigate('/workbench'));
  expect(shortcuts()).toEqual(['/media', '/wechat', '/skills', '/post', '/tools']);
  await click('header a[aria-label="工具箱"]');
  expect(router.state.location.pathname).toBe('/tools');
  expect(host.querySelector('header [aria-current="page"]')?.textContent).toBe('工具箱');
  await open();
  await click('button[aria-label="管理常用"]');
  await click('button[aria-label="工具箱"][aria-pressed="true"]');
  await click('button[aria-label="完成"]');
  await act(async () => router.navigate('/document/doc1?mode=immersive'));
  await act(async () => router.navigate('/workbench'));
  expect(shortcuts()).toEqual(['/media', '/wechat', '/skills', '/post']);
});

it('keeps five shortcuts visible, remembers the Slack thread and offers other tools only once', async () => {
  await act(async () => router.navigate('/workbench'));
  expect(shortcuts()).toEqual(['/post', '/articles', '/slack?thread=abc', '/skills', '/tools']);
  const bar = host.querySelector('.leaf-bar')!;
  expect(Array.from(bar.children, n => n.className)).toEqual(['leaf-location', 'leaf-shortcuts', 'leaf-actions']);
  expect(bar.querySelector('nav a:first-child')?.textContent).toBe('工作台');
  expect(bar.querySelector('nav [aria-current]')?.getAttribute('href')).toBe('/workbench');
  expect(bar.querySelectorAll('nav a')).toHaveLength(6);
  const menu = await open();
  expect(Array.from(menu.querySelectorAll('a'), a => a.getAttribute('aria-label'))).toEqual(
    ['音视频', '微信排版', '术语库'],
  );
  await click('a[href="/wechat"]');
  expect(router.state.location.pathname).toBe('/wechat');
  expect(document.querySelector('nav[aria-label="更多工具"]')).toBeNull();
  await click('header a[href="/post"]');
  expect(router.state.location.pathname).toBe('/post');
  expect(host.querySelector('header [aria-current="page"]')?.textContent).toBe('帖子翻译');
  await click('header a[aria-label="回到工作台"]');
  expect(router.state.location.pathname).toBe('/workbench');
  expect(router.state.location.search).toBe('');
});

it('allows replacing a shortcut and resolves the pinned glossary in the current document', async () => {
  await open();
  await click('button[aria-label="管理常用"]');
  await click('button[aria-label="Agent"][aria-pressed="true"]');
  await click('button[aria-label="术语库"][aria-pressed="false"]');
  await click('button[aria-label="完成"]');
  await act(async () => router.navigate('/document/doc1?mode=immersive'));
  await act(async () => router.navigate('/document/doc1?view=side'));
  expect(shortcuts().slice(0, 3)).toEqual(['/post', '/articles', '/slack?thread=abc']);
  const glossary = host.querySelector<HTMLAnchorElement>('header a[href^="/glossary"]')!;
  expect(new URLSearchParams(glossary.search).get('projectId')).toBe('doc1');
  expect(new URLSearchParams(glossary.search).get('from')).toBe('/document/doc1?view=side');
  const menu = await open();
  expect(menu.querySelector('a[aria-label="Agent"]')).toBeTruthy();
  expect(menu.querySelector('a[aria-label="术语库"]')).toBeNull();
  await click('button[aria-label="管理常用"]');
  await click('button[aria-label="恢复默认"]');
  expect(shortcuts()).toContain('/skills');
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

it('removes the old home even from bookmarks and keeps direct project and intake links usable', async () => {
  expect(isClassicDesk(new URLSearchParams('classic=1&stage=old&tab=source'))).toBe(false);
  for (const query of ['p=editing&tab=source', 'channel=123&thread=456', 'pick=1']) {
    expect(isClassicDesk(new URLSearchParams(query))).toBe(true);
  }
  await act(async () => router.navigate('/workbench?p=editing&tab=source'));
  const menu = await open();
  expect(document.body.textContent).not.toContain('原工作台');
  expect(menu.querySelector('a[href^="/workbench"]')).toBeNull();
  expect(host.querySelector('header a')?.getAttribute('href')).toBe('/workbench');
});

it.each(['null', 'not json', '["/skills","/skills"]', '["/workbench?classic=1"]', '["https://example.test"]'])(
  'falls back to default links when saved shortcuts are invalid (%s)',
  async value => {
    await act(async () => router.navigate('/document/doc1?mode=immersive'));
    localStorage.setItem('leaf.shortcuts.v1', value);
    await act(async () => router.navigate('/workbench'));
    expect(shortcuts()).toEqual(['/post', '/articles', '/slack?thread=abc', '/skills', '/tools']);
  },
);

import { expect, test, type Page } from './fixtures';

const article = 'archive-' + '6'.repeat(32);
const figure = 'c'.repeat(64) + '.jpg';
const grant = { version: 'v1', ticket: 'a'.repeat(48), total: 1 };
const clipboard = (page: Page) => page.evaluate(() => document.documentElement.dataset.paste);
const byName = (page: Page, name: string) => page.getByRole('button', { name, exact: true });

async function setup(page: Page, restored = false) {
  const meta = { original: 'New forecast', origin: '手改稿', aliases: ['旧标题'], imageCount: 0,
    titleStamp: 'title', bodyStamp: 'body', mediaStamp: '', screens: [] };
  const item = { id: 'p', version: '1', title: '气象周报', body: '周五有雨', state: 'ready', kind: '帖子',
    taskType: '图文帖', platform: '小红书', postedAt: 44, chars: 4, delivery: meta, completeOnly: true, manual: true,
    who: 'A', warnings: [], checks: [], thread: [] as { time: number; who: string; text: string }[], reason: '', materials: { files: [] } };
  const note = { version: '1', state: 'open', author: 'B', postedAt: 40, draft: '', note: 'Any news?' };
  const usage: Record<string, Record<string, Record<string, unknown>>> = {};
  const workspace = {
    owner: 'desk', posts: { p: meta }, usage,
    supplements: restored ? [{ project: 'orig', version: 'first', title: '出版稿', model: '',
      patches: [{ source: 'Original', text: '补上一句' }] }] : [],
    articles: [{ ...note, id: article, kind: 'article', historyOnly: true, title: '一周回顾',
      archiveKind: restored ? 'restored' : 'translated', sentProject: restored ? 'orig' : undefined,
      production: [{ project: article, key: 'revision', kind: 'article', state: 'ready', imageCount: 1, label: '补译' }] }],
    layouts: { [article]: { state: 'ready', version: grant.version, imageCount: 1,
      heading: '一周回顾', original: '一周回顾', titleStamp: 'heading', bodyStamp: 'article' } },
  };
  const board = { workspace, enabled: true, items: [item], sync: { last_sync: 101 },
    followups: [
      { ...note, id: 'dm', kind: 'dm', linkedId: 'room', title: '回复进度', draft: 'I will check.' },
      { ...note, id: 'room', kind: 'channel', direct: true, title: '同步进度', draft: 'Thanks, team.' },
    ] };
  const writes: string[] = [];
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', { value: {
      writeText: async (text: string) => { document.documentElement.dataset.paste = text; },
      write: async ([clip]: ClipboardItem[]) => {
        const type = clip.types.includes('text/html') ? 'text/html' : 'text/plain';
        document.documentElement.dataset.paste = await (await clip.getType(type)).text();
      },
    } });
  });
  const permit = { ...grant };
  await page.route('**/api/**', async route => {
    const req = route.request();
    const path = new URL(req.url()).pathname.slice(4);
    if (path === '/skills/me') return route.fallback();
    const json = (data: unknown) => route.fulfill({ json: data });
    if (req.method() === 'GET') {
      if (path === '/review') return json(board);
      if (path === '/review/p') return json(item);
      if (path === '/wechat/articles/' + article) return json({
        state: 'ready', version: grant.version, total: 1, processed: 1,
        html: '<section><h1>一周回顾</h1><h2>图表</h2><p>保留<a href="https://example.com/">链接</a></p>' +
          '<img src="/api/wechat/figures/' + figure + '"></section>',
      });
      if (path.startsWith('/wechat/figures/')) return route.fulfill({ contentType: 'image/png', body: '' });
      return json({});
    }
    const data = req.postDataJSON();
    writes.push(path + (data.op || data.step || ''));
    if (path === '/review/usage') {
      const log = usage[data.key] ??= {};
      (log[data.platform] ??= {})[data.step] = { stamp: data.stamp, at: 50 };
      return json(log);
    }
    if (path === '/review/p' && data.version === item.version) {
      if (data.op === 'edit') {
        Object.assign(item, { title: data.title, body: data.body });
        meta.bodyStamp = 'revised';
      } else if (data.op === 'copy') item.state = 'done';
      item.version = String(Number(item.version) + 1);
      return json(item);
    }
    if (path === '/wechat/articles/' + article + '/copy' && data.version === grant.version) return json(permit);
    return route.fulfill({ status: 400 });
  });
  return { writes, usage, permit, errors, item, workspace };
}

test('Slack timing stays with its platform and outside the copied caption', async ({ page }) => {
  const { item, writes, errors } = await setup(page);
  item.thread.push(
    { who: 'Editor', time: 100, text: 'Please schedule for posting around 6/7 Jan, delay it for X' },
    { who: 'Colleague', time: 200, text: 'Sure will post it around 7th Jan' },
  );
  await page.goto('/workbench?review=p');
  await page.getByText(/Slack 排期 · X/).click();
  await expect(page.locator('.dl-timing')).toContainText('6 日或 7 日');
  await expect(page.locator('.dl-timing')).toContainText('Colleague');
  expect(writes).toEqual([]);
  await byName(page, '复制正文').click();
  await expect.poll(() => clipboard(page)).toBe('周五有雨');
  expect(writes.join(' ')).not.toContain('published');
  expect(errors).toEqual([]);
});

test('mobile library year, search, reload and return keep older editions separate', async ({ page }) => {
  const { workspace, errors, writes } = await setup(page);
  for (const year of [2021, 2025]) {
    const id = 'archive-' + year;
    const title = year + ' 年周报';
    workspace.articles.push({ ...workspace.articles[0], id, title, archiveKind: 'library',
      postedAt: Date.UTC(year, 6, 1) / 1000,
      production: [{ ...workspace.articles[0].production[0], project: id }] });
  }
  await page.setViewportSize({ width: 360, height: 730 });
  await page.goto('/workbench?list=history&work=article&edition=library');
  const year = page.getByLabel('往期原文年份');
  await expect(page.locator('.dl-row')).toHaveCount(2);
  await year.selectOption('2021');
  await expect(page).toHaveURL(/edition=library&year=2021/);
  await page.reload();
  await expect(year).toHaveValue('2021');
  await expect(page.locator('.dl-row')).toHaveCount(1);
  await expect(page.locator('.dl-row')).toContainText('2021 年周报');
  const search = page.getByLabel('搜索全部任务');
  await search.fill('2025 年周报');
  await expect(page.locator('.dl-row')).toHaveCount(0);
  await year.selectOption('');
  await expect(page.locator('.dl-row')).toContainText('2025 年周报');
  await search.clear();
  await page.locator('.dl-editions button').filter({ hasText: '新补译' }).click();
  await expect(year).toHaveCount(0);
  await expect(page.locator('.dl-row')).toHaveCount(1);
  await byName(page, '回今日').click();
  await expect(page.locator('.dl-row')).toHaveCount(0);
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test('photo sets keep the author order and reject a stale caption without changing the clipboard', async ({ page }) => {
  const { item, writes, errors } = await setup(page);
  Object.assign(item, { historyOnly: true, title: '两组图文',
    body: '【1/2】测试环境\n甲的配图\n\n【2/2】测试结果\n乙的配图' });
  Object.assign(item.delivery, { collection: 'social', pack: { kind: 'pictures', count: 3,
    sha: 'a'.repeat(64), sets: [['1'], ['2', '3']] } });
  await page.route('**/api/review/p/pack/pictures/**', route => route.fulfill({
    contentType: 'image/png',
    body: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a9p8AAAAASUVORK5CYII=', 'base64'),
  }));
  await page.goto('/workbench?list=history&collection=social&task=p');
  const parts = page.locator('.dl-clips section');
  await expect(parts).toHaveCount(2);
  await expect(parts.first().locator('.dl-gallery img')).toHaveCount(1);
  const second = parts.last().locator('.dl-gallery img');
  await expect(second).toHaveCount(2);
  await expect(second.first()).toHaveAttribute('src', /\/pictures\/2\?/);
  await expect(second.last()).toHaveAttribute('src', /\/pictures\/3\?/);
  await byName(page, '复制本条配文').last().click();
  await expect.poll(() => clipboard(page)).toBe('乙的配图');
  await expect(byName(page, '复制本条配文').first()).toBeEnabled();
  item.version = '2';
  await byName(page, '复制本条配文').first().click();
  await expect(page.getByText(/配文或配图已变动/).first()).toBeVisible();
  expect(await clipboard(page)).toBe('乙的配图');
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test('archived clips pair independent captions with their source and never mark the collection copied', async ({ page }) => {
  const { item, writes, errors } = await setup(page);
  const clip = { sha: 'b'.repeat(64), width: 720, height: 1280, dual: true, seconds: 35 };
  Object.assign(item, { historyOnly: true, taskType: '视频配文', title: '两条访谈',
    body: '【1/2】第一集\n甲的正文\n\n【2/2】第二集\n乙的正文' });
  Object.assign(item.delivery, { collection: 'social', pack: { kind: 'subtitle', count: 2, sha: 'a'.repeat(64),
    sets: [['F11111111'], ['F22222222']], readyClips: 2, cuts: { F11111111: clip, F22222222: { ...clip, width: 1920 } } } });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/workbench?list=history&collection=social&task=p');
  const parts = page.locator('.dl-clips section');
  await expect(parts).toHaveCount(2);
  await expect(parts.first()).toContainText('取竖版成片');
  await expect(parts.last()).toContainText('取横版成片');
  await expect(byName(page, '复制配文')).toHaveCount(0);
  await byName(page, '复制本条配文').last().click();
  await expect.poll(() => clipboard(page)).toBe('乙的正文');
  await byName(page, '复制本条标题').first().click();
  await expect.poll(() => clipboard(page)).toBe('第一集');
  await expect(byName(page, '复制本条配文').first()).toBeEnabled();
  item.version = '2';
  await byName(page, '复制本条配文').first().click();
  await expect(page.getByText(/配文或原片已变动/).first()).toBeVisible();
  expect(await clipboard(page)).toBe('第一集');
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test('progress stays with the edited text and destination, even after leaving and reloading', async ({ page }) => {
  const { writes, errors } = await setup(page);
  await page.goto('/workbench?review=p');
  await byName(page, '微调').click();
  await page.locator('.dl-editing textarea').fill('周五有雨，记得带伞。');
  await byName(page, '保存手改').click();
  await byName(page, '复制正文').click();
  await expect.poll(() => clipboard(page)).toBe('周五有雨，记得带伞。');
  await expect(page.locator('.dl-reader h2')).toHaveText('气象周报');
  await expect(byName(page, '复制正文')).toHaveAttribute('data-style', 'done');
  await page.getByLabel('取用平台').selectOption('wechat');
  await expect(page.getByLabel('取用平台')).toBeEnabled();
  await expect(byName(page, '复制正文')).not.toHaveAttribute('data-style', 'done');
  await page.reload();
  await page.getByLabel('取用平台').selectOption('xhs');
  await expect(byName(page, '复制正文')).toHaveAttribute('data-style', 'done');
  await byName(page, '复制标题').click();
  await expect.poll(() => clipboard(page)).toEqual('气象周报');
  await expect(page.locator('.dl-steps [data-style=done]')).toHaveCount(2);
  expect(writes).toEqual(['/review/pedit', '/review/pcopy', '/review/usagebody',
    '/review/usageview', '/review/usageview', '/review/usagetitle']);
  expect(errors).toEqual([]);
});

test('linked Slack requests share a task but keep two independent reply drafts', async ({ page }) => {
  const { writes, usage, errors } = await setup(page);
  await page.goto('/workbench?task=room');
  const reply = page.locator('.wk-reply');
  await expect(reply).toHaveCount(2);
  await reply.first().locator('.wk-copy').click();
  await expect.poll(() => clipboard(page)).toEqual('I will check.');
  await expect.poll(() => usage.dm?.slack?.reply).toBeTruthy();
  expect(usage.room).toBeUndefined();
  await reply.last().locator('.wk-copy').click();
  await expect.poll(() => clipboard(page)).toEqual('Thanks, team.');
  await expect.poll(() => usage.room?.slack?.reply).toBeTruthy();
  expect(writes).toEqual(['/review/usagereply', '/review/usagereply']);
  expect(errors).toEqual([]);
});

test('mobile historical article keeps links and images, refuses a stale image grant', async ({ page }) => {
  const { permit, usage, errors, writes } = await setup(page);
  await page.setViewportSize({ width: 320, height: 760 });
  await page.goto('/workbench');
  await expect(page.locator('.dl-row')).toHaveCount(2);
  await byName(page, '历史长文').click();
  await expect(page.locator('.dl-editions')).toBeVisible();
  expect(await page.locator('.dl-editions').evaluate(x => x.scrollWidth <= x.clientWidth)).toBe(true);
  await page.locator('.dl-row').getByText('一周回顾').click();
  await byName(page, '复制标题').click();
  await expect.poll(() => clipboard(page)).toBe('一周回顾');
  permit.total = 2;
  await byName(page, '复制带图正文').click();
  await expect(page.getByText('正文版本或图片有变动，请重新审核')).toBeVisible();
  expect(await clipboard(page)).toBe('一周回顾');
  expect(usage[article]?.wechat?.body).toBeUndefined();
  permit.total = 1;
  await byName(page, '复制带图正文').click();
  await expect.poll(() => usage[article]?.wechat?.body).toBeTruthy();
  const html = await clipboard(page);
  expect(html).not.toContain('一周回顾');
  expect(html).toContain('<h2>图表</h2>');
  expect(html).toContain('href="https://example.com/"');
  expect(html).toContain('/wx-media/' + grant.ticket + '/' + figure);
  expect(await page.locator('.dl-steps').evaluate(x => x.scrollWidth <= x.clientWidth)).toBe(true);
  expect(writes.filter(w => w.includes('usage'))).toEqual(['/review/usagetitle', '/review/usagebody']);
  await byName(page, '任务列表').click();
  await expect(page.locator('.dl-row')).toHaveCount(1);
  expect(errors).toEqual([]);
});

test('history shortcut, counts and reload keep archived translations out of the current queue', async ({ page }) => {
  const { errors, writes } = await setup(page);
  await page.goto('/workbench');
  await expect(page.locator('.dl-filters [value=article]')).toHaveText(/· 0$/);
  await byName(page, '新补译 1').click();
  await expect(page).toHaveURL(/list=history&work=article&edition=translated/);
  await page.reload();
  await expect(page.locator('.dl-editions [aria-pressed=true]')).toContainText('新补译');
  await expect(page.locator('.dl-filters [value=article]')).toHaveText(/· 1$/);
  await expect(page.locator('.dl-row')).toHaveCount(1);
  await page.locator('.dl-editions button').filter({ hasText: '已发修复' }).click();
  await expect(page.locator('.dl-row')).toHaveCount(0);
  await byName(page, '回今日').click();
  await expect(page).toHaveURL(/workbench\?work=article$/);
  await expect(page.locator('.dl-row')).toHaveCount(0);
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

test('previous supplement links open the repaired copy without suggesting another publication', async ({ page }) => {
  const { errors, writes } = await setup(page, true);
  await page.goto('/workbench?list=history&work=article&edition=restored&task=patch-first');
  await expect(page.locator('.dl-row')).toHaveCount(1);
  await expect(page.getByText(/修复内容已合入/)).toBeVisible();
  await expect(byName(page, '标记已发布')).toHaveCount(0);
  await expect(byName(page, '复制带图正文')).toBeEnabled();
  await page.locator('.dl-additions summary').click();
  await byName(page, '复制第 1 处补译').click();
  await expect.poll(() => clipboard(page)).toBe('补上一句');
  expect(writes).toEqual([]);
  expect(errors).toEqual([]);
});

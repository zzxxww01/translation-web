import { expect, test, type Page } from './fixtures';

const question = '1798675201.000007';
const root = '1798675200.000001';
const message = {
  ts: question, time: '12/31 09:12', user_id: 'U12345678', user_name: '编辑组', text: 'Can you confirm the release date?',
  files: [], segments: [{ type: 'text', text: 'Can you confirm the release date?' }], attachments: [], reactions: [],
  permalink: 'https://team.slack.com/archives/D00000001/p1798675201000007',
};
const task = {
  version: '8', title: '确认发布的时间', kind: 'dm', state: 'open', postedAt: 1798675201,
  conversation: '编辑组', author: '编辑组', note: '请确认这次稿件的发布时间。', direct: true, draft: 'Could you confirm the date?',
  url: '/slack?c=D00000001', messageTs: question, permalink: message.permalink,
};
const post = {
  version: '8', kind: '帖子', taskType: '图文帖', completeOnly: true, platform: '中文渠道', who: 'Alex', channel: 'social',
  updated: 1798675300, state: 'ready', reason: '', progress: '', chars: 228, slack_url: '/slack?tc=C00000001&t=' + root,
  body: '这是一份可供审核的中文稿。', excerpt: '这份研究梳理了数据中心供应链的变化，覆盖芯片、网络和供电三个方面。',
  source: 'Original', checks: [], warnings: [], stages: [], suggestion: '', thread: [],
};
const report = {
  period: '2026-12', due: '2027-01-01', status: 'preparing', today: '2026-12-31', current: '2026-12',
  months: ['2026-12'], sent: [], dm: 'D00000001', version: 'a', values: {}, base: {}, events: [], manual: [],
  missing: ['小红书粉丝总数', '小红书热门笔记与观看量', '公众号粉丝总数', '公众号热门文章与阅读量'], body: 'Progress', quick: '',
};
const board = {
  enabled: true, sync: { last_sync: 1798675300, conversations: 12, history_complete: 12, threads: 34, threads_complete: 34 },
  monthly: report,
  items: [
    ...Array.from({ length: 12 }, (_, i) => ({ ...post, id: 'p' + i, updated: post.updated - i,
      title: '数据中心供应链研究 ' + (i + 1), direct: i < 2 })),
    { ...post, id: 'caption', title: '视频里的电网', taskType: '视频配文', platform: '小红书' },
    { ...post, id: 'missing', title: '图表待补', missingFiles: 1 },
    { ...post, id: 'archived', title: '旧稿', historyOnly: true },
    { ...post, id: 'problem', title: '终稿版本过期', failed: true },
  ],
  followups: [
    { ...task, id: 'dm' },
    { ...task, id: 'thread', kind: 'channel', title: '确认研究图表的更新', conversation: 'social',
      url: '/slack?tc=C00000001&t=' + root, note: '新版图片已经附在原帖，请确认中文发布计划需要哪个版本。' },
    ...Array.from({ length: 8 }, (_, i) => ({ ...task, id: 'sa-' + i, direct: false, author: 'SemiAnalysis',
      kind: 'article', title: '半导体制造与下一代算力基础设施 ' + (i + 1), draft: '',
      url: 'https://example.org/article', note: '已翻译润色，审核后可复制公众号图文。',
      production: [{ key: 'edition', kind: 'article', label: 'English', state: 'ready', project: 'article-' + i, message: '审核长文' }],
    })),
    { ...task, direct: false, id: 'video', reviewId: 'caption', kind: 'media', draft: '', title: '视频字幕 · 视频里的电网',
      production: [{ key: 'cut', kind: 'subtitle', label: 'release-final.mp4', state: 'ready', message: '审核字幕',
        project: 'cut-42', job: 'job-1', files: ['字幕.mp4', '中文.srt', '成品.zip'] }] },
    { ...task, direct: false, id: 'later', kind: 'media', title: '等待播客录音', note: '还缺一段音频。', state: 'waiting' },
  ],
};

async function preview(page: Page) {
  const writes: string[] = [];
  await page.route('**/api/**', route => {
    const req = route.request(), url = new URL(req.url()), path = url.pathname.slice(4);
    const send = (json: unknown) => route.fulfill({ json });
    if (req.method() !== 'GET' && !path.startsWith('/substack/')) {
      writes.push(path);
      return send({});
    }
    if (path === '/skills/me') return send({ ok: true });
    if (path === '/review') return send(board);
    if (path === '/review/monthly/report') return send(report);
    if (path.endsWith('/source')) return send({ text: message.text, images: [] });
    if (path.includes('/result/')) return send({ text: '视频字幕第一行', version: 'V1' });
    if (path.startsWith('/review/')) return send(board.items.find(row => path.endsWith('/' + row.id)));
    if (path.startsWith('/wechat/articles/')) return send({ state: 'ready', total: 2, version: 'v1', html: '<p>图文预览</p>' });
    if (path === '/slack-inbox/status') return send({ ok: true, url: 'https://team.slack.com' });
    if (path === '/slack-inbox/conversations') return send({ conversations: [
      { id: 'D00000001', name: '编辑组', kind: 'im' }, { id: 'C00000001', name: 'social', kind: 'channel' },
    ] });
    if (path.endsWith('/messages')) return send({ messages: url.searchParams.get('at') === question ? [message] : [] });
    if (path.includes('/replies/')) return send({ messages: [{ ...message, ts: root }, { ...message, thread_ts: root }] });
    if (path.endsWith('/workbench')) return send({
      project: { id: 'article-7', title: 'Article', title_translation: '半导体制造', primary: 'article-7',
        status: { active: false, translated: 1, total: 1 }, progress: { total: 1, approved: 0 } },
      variants: [], rows: [{ key: 's/p', section_id: 's', paragraph_id: 'p', block: 'b', kind: 'p',
        source: 'First sentence.', web: '中文主译本。', alt: {} }],
    });
    if (path === '/leaf') return send({ assets: {}, projects: {
      'cut-42': {
        id: 'cut-42', title: '本次制作', assets: [], primary: '', rev: 1, rows: [], threads: [], discussion: [],
        skip: [], body: '', history: [], publications: {}, jobs: ['job-1', 'job-2'].map(id => ({
          id, state: 'done', action: 'subtitle', stage: 'done', options: {}, files: [], rev: 1, finished: 1798675300,
        })),
      },
    }, deliveries: {} });
    if (path === '/projects' || path === '/skills/runs') return send([]);
    return send({ runs: [], items: [], providers: [], articles: [], total: 0 });
  });
  await page.goto('/');
  await expect(page).toHaveURL(/\/workbench$/);
  await expect(page.locator('.wk-menu')).toBeVisible();
  return writes;
}
const menu = (page: Page, kind: string) => page.locator('.wk-menu [data-kind="' + kind + '"]');

test('the original question opens at the exact DM or thread message without read or AI side effects', async ({ page }) => {
  const writes = await preview(page);
  for (const [kind, taskId] of [['dm', 'dm'], ['channel', 'thread']]) {
    await menu(page, kind).click();
    // The old list still contains both replies until the route commits.
    await expect(menu(page, kind)).toHaveAttribute('aria-pressed', 'true');
    await expect(page.locator('.wk-draft')).toHaveCount(1);
    await page.locator(`[data-follow="${taskId}"] .wk-draft`).click();
    await expect(page.locator('.wk-evidence')).toContainText(message.text);
    await page.locator('.wk-reply textarea').fill('Adjusted answer for ' + kind);
    await page.locator('.wk-actions a').click();
    await expect(page.locator('[data-original="true"]')).toBeInViewport();
    await expect(page.getByRole('navigation', { name: '工作台原消息' }).getByText('在 Slack 打开')).toHaveAttribute('href', message.permalink);
    await page.getByRole('link', { name: '返回工作台', exact: true }).click();
    await expect(page.locator('.wk-reply textarea')).toHaveValue('Adjusted answer for ' + kind);
    await expect(menu(page, kind)).toHaveAttribute('aria-pressed', 'true');
  }
  expect(writes).toEqual([]);
});

test('opening a long article and returning preserves the selected task and does not start another translation', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 720 });
  const writes = await preview(page);
  await menu(page, 'article').click();
  const exact = page.locator('[data-follow="sa-7"]');
  await exact.getByText('审核公众号图文', { exact: false }).click();
  await expect(page.getByRole('dialog', { name: '微信公众号预览' })).toBeVisible();
  await page.keyboard.press('Escape');
  await exact.getByText('对照编辑').click();
  await expect(page).toHaveURL(/\/articles\/article-7$/);
  await expect(page.getByRole('article', { name: '主译本正文' })).toContainText('中文主译本。');
  await expect(page.getByRole('article', { name: '英文正文' })).toContainText('First sentence.');
  await page.getByRole('link', { name: '返回工作台', exact: true }).click();
  await expect(exact).toBeInViewport();
  await expect(menu(page, 'article')).toHaveAttribute('aria-pressed', 'true');
  expect(writes).toEqual([]);
});

test('review, media and monthly import links work at phone and desktop widths', async ({ page }) => {
  for (const width of [320, 390, 1366]) {
    await page.setViewportSize({ width, height: 810 });
    const writes = await preview(page);
    await menu(page, 'post').click();
    await page.locator('[data-task="p9"] .ag-open').click();
    await expect(page.locator('.qv-final')).toBeVisible();
    await page.locator('[data-task="p9"] .qv-open').click();
    await expect(page).toHaveURL(/review=p9/);
    await page.goBack();
    await expect(page.locator('.qv-final')).toBeInViewport();
    await menu(page, 'media').click();
    const video = page.locator('[data-task="caption"]');
    await video.getByText('审核字幕', { exact: true }).click();
    await expect(video.locator('.wk-final-text')).toContainText('视频字幕第一行');
    await expect(video.locator('.wk-final-text')).toBeInViewport();
    expect(await page.locator('.ag-list').evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThan(2);
    await expect(video.locator('a[download]')).toHaveCount(3);
    await video.getByText('字幕项目').click();
    await expect(page).toHaveURL(/\/media\?p=cut-42&job=job-1/);
    await expect(page.locator('.job[data-current]')).toHaveAttribute('id', 'job-job-1');
    await page.locator('.leaf-top').getByText('关联素材').click();
    await page.getByRole('button', { name: '关闭', exact: true }).first().click();
    await expect(page.locator('.job[data-current]')).toHaveAttribute('id', 'job-job-1');
    await page.getByRole('button', { name: '定位本次成品' }).click();
    await expect(page.locator('.job[data-current]')).toBeInViewport();
    await page.locator('.leaf-top .return-home').click();
    await expect(video.locator('.wk-final-text')).toBeVisible();
    await expect(video.locator('.wk-final-text')).toBeInViewport();
    await menu(page, 'any').click();
    await page.getByText('导入报表').click();
    await expect(page.locator('.mn-import button')).toBeInViewport();
    await page.locator('.mn-nav a').first().click();
    await expect(page.locator('.wk-report')).toBeInViewport();
    expect(writes).toEqual([]);
  }
});

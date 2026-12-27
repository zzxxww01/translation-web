import { expect, test } from './fixtures';


test('keeps shortcuts centered between unequal page controls and fully reachable on phones', async ({ page }) => {
  await page.goto('/post');
  await expect(page.getByLabel('帖子原文')).toBeVisible();
  const nav = page.getByRole('navigation', { name: '常用功能' });
  for (const width of [1440, 1024, 768, 375, 320]) {
    await page.setViewportSize({ width, height: 812 });
    await expect(nav.getByRole('link')).toHaveCount(6);
    await expect(nav.getByRole('link', { name: '工具箱', exact: true })).toHaveAttribute('href', '/tools');
    await expect.poll(() => nav.evaluate(el => {
      const links = Array.from(el.querySelectorAll('a, button'));
      const first = links[0].getBoundingClientRect();
      const last = links[links.length - 1].getBoundingClientRect();
      return Math.abs((first.left + last.right) / 2 - window.innerWidth / 2);
    })).toBeLessThan(1);
    for (const item of await nav.locator('a, button').all()) {
      await expect(item).toBeInViewport({ ratio: 1 });
      await item.click({ trial: true });
    }
  }
});

test('post workspace keeps actions inside a mobile viewport', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto('/post');

  const source = page.getByLabel('帖子原文');
  await expect(source).toBeVisible();
  await source.fill('A source post that is long enough to exercise the editor layout.');
  await expect(page.getByRole('button', { name: '翻译帖子' })).toBeEnabled();

  const hasHorizontalOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth
  );
  expect(hasHorizontalOverflow).toBe(false);
  await page.screenshot({
    path: '/tmp/translation-agent-post-mobile.png',
    fullPage: true,
  });
});


test('document workspace exposes its mobile navigation sheet', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  // 长文编辑器没有自己的首页了：/document 回到「文章」列表，编辑器只按项目打开
  await page.goto('/document');
  await expect(page).toHaveURL(/\/articles$/);

  const project = {
    id: 'mobile-doc', title: 'Mobile doc', status: 'created', created_at: '2026-08-09T00:00:00', sections: [],
    progress: { total: 0, total_sections: 0, total_paragraphs: 0, approved: 0, percent: 0 },
  };
  await page.route('**/api/projects/mobile-doc', route =>
    route.fulfill({ contentType: 'application/json', body: JSON.stringify(project) })
  );
  await page.route('**/api/projects', route =>
    route.fulfill({ contentType: 'application/json', body: JSON.stringify([project]) })
  );
  await page.goto('/document/mobile-doc');

  const navigationButton = page.getByRole('button', {
    name: '打开文档导航',
  });
  await expect(navigationButton).toBeVisible();
  await navigationButton.click();
  await expect(
    page.getByRole('complementary', { name: '文档项目与章节导航' })
  ).toBeVisible();

  const hasHorizontalOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth
  );
  expect(hasHorizontalOverflow).toBe(false);
  await page.screenshot({
    path: '/tmp/translation-agent-document-mobile.png',
    fullPage: true,
  });
});


test('background translation tray survives an in-app route change', async ({ page }) => {
  const project = {
    id: 'demo',
    title: 'Demo project',
    status: 'created',
    progress: {
      total: 4,
      total_sections: 1,
      total_paragraphs: 4,
      approved: 0,
      percent: 0,
    },
    created_at: '2026-08-09T00:00:00',
    sections: [],
  };

  await page.route('**/api/projects/demo/translation-status', route =>
    route.fulfill({
      contentType: 'application/json',
      body: JSON.stringify({
        status: 'processing',
        translated_paragraphs: 1,
        total_paragraphs: 4,
        active_project_id: 'demo',
        active_run_id: 'run-1',
        current_step: '章节术语预扫描',
      }),
    })
  );
  await page.route('**/api/projects/demo', route =>
    route.fulfill({ contentType: 'application/json', body: JSON.stringify(project) })
  );
  await page.route('**/api/projects', route =>
    route.fulfill({ contentType: 'application/json', body: JSON.stringify([project]) })
  );

  await page.goto('/document/demo');
  // The task tray is now a collapsed top-bar button, not the old banner.
  const taskIndicator = page.getByRole('button', {
    name: '后台翻译任务，进度 25%，点击查看',
  });
  await expect(taskIndicator).toBeVisible();
  await expect(taskIndicator).toHaveAttribute('title', '正在翻译：Demo project');
  await taskIndicator.click();
  await expect(page.getByText('1/4 段 · 25%', { exact: true })).toBeVisible();
  await page.keyboard.press('Escape');

  await page.getByRole('link', { name: '帖子翻译' }).click();
  await expect(page).toHaveURL(/\/post$/);
  // 路由切换时旧页面会留到新页面的代码加载完；等帖子翻译页真正出来再看任务托盘
  await expect(page.getByLabel('帖子原文')).toBeVisible();
  await expect(taskIndicator).toBeVisible();
  await expect(taskIndicator).toHaveAttribute('title', '正在翻译：Demo project');
  await taskIndicator.click();
  await expect(page.getByText('Demo project', { exact: true })).toBeVisible();
  await expect(page.getByText('1/4 段 · 25%', { exact: true })).toBeVisible();
});

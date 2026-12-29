// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import { pasteArticle } from './pasteArticle';

const grant = { ticket: '5'.repeat(48), version: 'v1', total: 2 };
const file = 'a'.repeat(64) + '.png';
const img = '<img src="/api/wechat/figures/' + file + '" loading="lazy" style="max-width:100%">';
const html = '<h1>标题</h1><p>正文</p>' + img + '<p>图注</p>' + img;

describe('公众号图文剪贴板', () => {
  it('同一张图多次出现时保留全部位置，图文样式和纯文本分行', () => {
    const clip = pasteArticle(html, grant, 'v1', 2);
    expect(clip.html.split(location.origin + '/wx-media/' + grant.ticket + '/' + file)).toHaveLength(3);
    expect(clip.html).not.toMatch(/\/api\/|loading=/);
    expect(clip.html).toContain('max-width:100%');
    expect(clip.text).toBe('标题\n正文\n图注');
  });
  it('拒绝旧版本、少图、过期地址或错误图片来源', () => {
    expect(() => pasteArticle(html, grant, 'old', 2)).toThrow();
    expect(() => pasteArticle(img, grant, 'v1', 2)).toThrow();
    expect(() => pasteArticle(html, { ...grant, ticket: '' }, 'v1', 2)).toThrow();
    expect(() => pasteArticle(html.replace('/api/', 'https://example.org/'), grant, 'v1', 2)).toThrow();
    expect(pasteArticle('<p>无图</p>', { ...grant, total: 0, ticket: '' }, 'v1', 0).text).toBe('无图');
  });
});

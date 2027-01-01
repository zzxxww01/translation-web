import { expect, it } from 'vitest';
import { captionParts, markdownForDesk } from './deliveryFiles';

it('separates captions only with a complete, ordered set of matching files', () => {
  const body = '【1/2】第一条\n这是短文。\n\n1/8\n\n【2/2】第二条\n第二段\n\nhttps://example.org';
  const sets = [['FA'], ['FB', 'FC']];
  expect(captionParts(body, sets)).toEqual([
    { title: '第一条', body: '这是短文。\n\n1/8', files: ['FA'] },
    { title: '第二条', body: '第二段\n\nhttps://example.org', files: ['FB', 'FC'] },
  ]);
  expect(captionParts(body)).toEqual([]);
  expect(captionParts(body.replace('2/2', '2/3'), sets)).toEqual([]);
  expect(captionParts(body.replace('1/2', '2/2'), sets)).toEqual([]);
  expect(captionParts('手改内容\n' + body, sets)).toEqual([]);
  expect(captionParts(body, [['FA'], []])).toEqual([]);
});

it('uses the reviewed heading in the downloaded copy and keeps every byte of the body', () => {
  const rest = '\r\n\r\n## 原题\r\n\r\n![](https://test.com/img.png)\r\n';
  expect(markdownForDesk('# 无题' + rest, '无题', '每天的穿搭')).toBe('# 每天的穿搭' + rest);
  expect(markdownForDesk('\uFEFF# 原题\n$5', '原题', '价格 $1 和 $&')).toBe('\uFEFF# 价格 $1 和 $&\n$5');
  expect(markdownForDesk('手改\n# 标题', '', '建议')).toBe('手改\n# 标题');
  expect(markdownForDesk('# **有格式**', '有格式', '有格式')).toBe('# **有格式**');
  expect(() => markdownForDesk('# 用户修改过的原题\n正文', '无题', '新题')).toThrow(/已更新/);
});

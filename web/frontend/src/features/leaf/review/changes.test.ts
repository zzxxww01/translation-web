import { expect, it } from 'vitest';
import { changes } from './changes';

it.each([
  ['晶圆制成了。', '晶圆已制成。'],
  ['一道光 🌙', '一道光 🌏'],
  ['第一节\n\n第二节\n\n结尾', '第一节\n\n新的一段。\n\n后半部分。\n\n结尾'],
  ['很长的稿子。'.repeat(2500), '更短的稿子。'.repeat(2300)],
])('preserves both versions, including paragraph and emoji boundaries', (old, next) => {
  const diff = changes(old, next);
  expect(
    diff
      .filter((c) => c.type !== 'insert')
      .map((c) => c.text)
      .join(''),
  ).toBe(old);
  expect(
    diff
      .filter((c) => c.type !== 'delete')
      .map((c) => c.text)
      .join(''),
  ).toBe(next);
  expect(diff.every((c) => !/[\uD800-\uDBFF]$/.test(c.text))).toBe(true);
});
it('marks both changed values without highlighting the unchanged sentence', () => {
  const diff = changes('2026 年投产。先试产，后量产。', '2027 年投产。先试产，再量产。');
  expect(diff.filter((c) => c.type === 'insert').map((c) => c.text)).toEqual(['7', '再']);
  expect(diff.filter((c) => c.type === 'delete').map((c) => c.text)).toEqual(['6', '后']);
});

it('groups edits around an isolated Chinese character into a readable phrase', () => {
  const diff = changes('芯片却还要等上几周。', '芯片出货还得等上几周。');
  expect(diff.filter((c) => c.type !== 'same').map((c) => c.text)).toEqual(['却还要', '出货还得']);
});

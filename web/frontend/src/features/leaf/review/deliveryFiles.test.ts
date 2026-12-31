import { expect, it } from 'vitest';
import { markdownForDesk } from './deliveryFiles';

it('uses the reviewed heading in the downloaded copy and keeps every byte of the body', () => {
  const rest = '\r\n\r\n## 原题\r\n\r\n![](https://test.com/img.png)\r\n';
  expect(markdownForDesk('# 无题' + rest, '无题', '每天的穿搭')).toBe('# 每天的穿搭' + rest);
  expect(markdownForDesk('\uFEFF# 原题\n$5', '原题', '价格 $1 和 $&')).toBe('\uFEFF# 价格 $1 和 $&\n$5');
  expect(markdownForDesk('手改\n# 标题', '', '建议')).toBe('手改\n# 标题');
  expect(markdownForDesk('# **有格式**', '有格式', '有格式')).toBe('# **有格式**');
  expect(() => markdownForDesk('# 用户修改过的原题\n正文', '无题', '新题')).toThrow(/已更新/);
});

import { expect, it } from 'vitest';
import { postTiming } from './postTiming';

function read(...texts: string[]) {
  return postTiming(texts.map((text, i) => ({ time: 1798710728 + i, text, who: 'Theo ' + i })), 'B300 pricing (1/3)');
}

it('keeps a platform-specific request separate from a colleague’s follow-up', () => {
  const request = '@用户组 please assist to schedule for posting - late next week around 6/7 Jan is fine - I wanna delay it for X';
  const reply = 'sure will post it around 7th Jan 🫡\nthank you for the post';
  const plan = read('B300 pricing (1/3)', request, reply);
  expect(plan?.label).toContain('X');
  expect(plan?.label).toContain('1 月 6 日或 7 日');
  expect(plan?.evidence.map(m => m.text)).toEqual([request, reply]);
  expect(plan?.evidence[1].who).toBe('Theo 2');
});

it('distinguishes actual instructions from release dates, bare numbering, urls and quoted copy', () => {
  expect(read('The chip will ship 7 Jan. (1/2)', 'Post 2/3', 'scheduled for 31 Feb', 'we discussed it on Jan 7')).toBeNull();
  expect(read('Please post https://example.org/2025/12/31')).toBeNull();
  expect(read('Please post January 7th')?.label).toContain('1 月 7 日');
  expect(read('请在 1 月 7 日发帖')?.label).toContain('1 月 7 日');
  expect(postTiming([{ who: 'A', time: 1, text: 'I will post on Jan 7' }], 'I will post on Jan 7')).toBeNull();
});

it('shows a change of plan in preference to the earlier window, without treating it as our own receipt', () => {
  expect(read('scheduled for 7 Jan', 'please hold off on posting')?.label).toContain('暂缓');
  expect(read('scheduled for 7 Jan', 'rescheduled for February 8')?.label).toContain('2 月 8 日');
  expect(read('please hold off on posting', 'you can post now')?.label).toContain('可以发');
  expect(read('please post on Jan 7', 'post is out on all platforms')?.label).toContain('同事');
  expect(read('please post on Jan 7', 'post is out on all platforms')?.label).not.toContain('1 月');
});

it('keeps questions and future plans out of receipts, even with more text on the next line', () => {
  expect(read('do u wanted this to be posted on X too?\nand for YT we need a vertical video')).toBeNull();
  expect(read('Posted on all pls if possible')).toBeNull();
  expect(read('Should this be posted on X too')).toBeNull();
  expect(read('It will be posted on X')).toBeNull();
  expect(read('the post is not live')).toBeNull();
  expect(read('the post is live on socials\nhttps://x.com/test/status/123?a=b')?.label).toContain('同事');
  expect(read('I posted it on LinkedIn')?.label).toContain('LinkedIn');
  expect(read('scheduled for 7 Jan', 'Will the post go live on Jan 9?\nThanks!')?.label).toContain('1 月 7 日');
});

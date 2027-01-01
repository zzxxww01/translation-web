import type { ReviewItem } from './api';

type Message = ReviewItem['thread'][number];
type Cue = { label: string; evidence: Message[] };
type Window = { month: number; days: number[] };
const months = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];
const dateFirst = /\b(\d{1,2})(?:\/(\d{1,2}))?(?:st|nd|rd|th)?\s+(?:of\s+)?([a-z]+)\b/i;
const monthFirst = /\b([a-z]+)\.?\s+(\d{1,2})(?:\/(\d{1,2}))?(?:st|nd|rd|th)?\b/i;
const monthName = /^(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)$/i;
function dateIn(text: string): Window | undefined {
  const cn = text.match(/(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]/);
  let month = Number(cn?.[1]);
  let days = [Number(cn?.[2])];
  if (!cn) {
    const first = dateFirst.exec(text);
    const second = monthFirst.exec(text);
    const name = first?.[3] || second?.[1];
    if (!name || !monthName.test(name)) return;
    month = months.indexOf(name.toLowerCase().slice(0, 3)) + 1;
    days = (first ? first.slice(1, 3) : second!.slice(2, 4)).filter(Boolean).map(Number);
  }
  const limit = new Date(Date.UTC(2000, month, 0)).getUTCDate();
  if (month >= 1 && month <= 12 && days.every(d => d >= 1 && d <= limit)) return { month, days };
}

const hold = /\b(?:hold off|hold (?:this|the post)|wait (?:to|before) post|do not post|don['’]t (?:publish|post)|not ready to post)|暂缓发布|先别发|暂时不发/i;
const release = /\b(?:can|may|ok to|okay to|go ahead and|please) (?:post|publish)(?: it| this)? now\b|可以发了|现在可以发/i;
const posted = /\bpost (?:is|went) (?:out|live)\b|\b(?:i|we|already|just|was|have) (?:posted|published) (?:it |this )?(?:on|to) (?:all platforms|x\b|twitter|linkedin)|已在.{1,32}发[布出]/i;
const plan = /\b(?:(?:re)?schedul(?:e|ed|ing)(?: for| to| the| this)|(?:please|will|can you|to) (?:post|publish|tweet)\b|post(?:ing)? (?:on|around|by|after|for)\b)|发帖|安排发布|发布这条|推迟发布/i;
const platform = /\b(?:for|to|on)\s+(x|twitter|linkedin|wechat|xiaohongshu)\b|小红书|公众号/i;

// A cue quotes the thread only. It never changes copy, readiness, or publication state.
export function postTiming(thread: readonly Message[] = [], source = ''): Cue | null {
  let cue: Cue | null = null;
  let previous: { when: Window; scope: string; msg: Message } | undefined;
  for (const msg of [...thread].sort((a, b) => a.time - b.time)) {
    const raw = msg.text.trim();
    if (!raw || raw.length > 640 || source.includes(raw)) continue;
    const text = raw.replace(/(?:https?:\/\/|(?:www\.|x\.com\/))[^\s>]+/gi, ' ').replace(/^>.*$/gm, ' ').trim();
    if (!text || /[?？]/.test(text)) continue;
    const matched = platform.exec(text);
    const scope = matched?.[1] || matched?.[0] || '';
    const status = hold.test(text) ? '暂缓发布' : release.test(text) ? '可以发了'
      : posted.test(text) ? '同事提到已发' : '';
    if (status) {
      cue = { label: [scope, status].filter(Boolean).join(' · '), evidence: [msg] };
      previous = undefined;
      continue;
    }
    if (!plan.test(text)) continue;
    const when = dateIn(text);
    if (!when) continue;
    if (previous && previous.when.month === when.month && when.days.every(day => previous!.when.days.includes(day))
      && (!scope || scope === previous.scope) && !/reschedul|改到|改为/i.test(text) && cue) {
      cue.evidence = [previous.msg, msg];
      continue;
    }
    const label = when.month + ' 月 ' + when.days.join(' 日或 ') + ' 日';
    cue = { label: (scope ? scope + ' · ' : '') + '拟于 ' + label + '发布', evidence: [msg] };
    previous = { when, scope, msg };
  }
  return cue;
}

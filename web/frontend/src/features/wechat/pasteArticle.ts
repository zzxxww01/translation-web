import type { RichText } from './copy';

export type Grant = { ticket: string; version: string; total: number };

export function pasteArticle(html: string, grant: Grant, version: string, count: number): RichText {
  const template = document.createElement('template');
  template.innerHTML = html;
  const images = template.content.querySelectorAll('img');
  if (version !== grant.version || images.length !== count || grant.total !== count ||
      (count && !/^[a-f0-9]{48}$/.test(grant.ticket))) throw new Error('Stale figures');
  for (const image of images) {
    const file = image.getAttribute('src')?.match(/^\/api\/wechat\/figures\/([a-f0-9]{64}\.(?:png|jpg|gif))$/)?.[1];
    if (!file) throw new Error('Invalid image');
    image.src = location.origin + '/wx-media/' + grant.ticket + '/' + file;
    image.removeAttribute('loading');
    image.removeAttribute('width');
    image.removeAttribute('height');
    image.removeAttribute('srcset');
  }
  const rich = template.innerHTML;
  for (const line of template.content.querySelectorAll('br,p,li,h1,h2,h3,h4,blockquote,tr')) line.after('\n');
  return { html: rich, text: (template.content.textContent ?? '').trim() };
}

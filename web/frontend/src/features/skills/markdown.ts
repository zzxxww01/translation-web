import DOMPurify from 'dompurify';
import { Marked } from 'marked';

const marked = new Marked({ gfm: true, breaks: true, async: false });

/** Claude 的回复是 Markdown（术语表、稿件都在里面），渲染后必须消毒再进 DOM：
 * 回复里可能原样引用了网页源码。 */
export function renderMarkdown(text: string): string {
  const html = marked.parse(text) as string;
  return DOMPurify.sanitize(html, {
    USE_PROFILES: { html: true },
    FORBID_TAGS: ['style', 'form', 'input', 'button', 'textarea', 'select', 'iframe', 'video', 'audio', 'img'],
    FORBID_ATTR: ['style', 'srcset', 'formaction', 'autofocus'],
    ALLOW_DATA_ATTR: false,
  });
}

/**
 * 回复里用 `反引号` 写的文件路径，对应这个对话目录里真有的文件时，变成下载链接。
 * 认三种写法：相对路径（final_videos/a.mp4）、带 ./ 的、以及以运行目录里的相对路径结尾的绝对路径。
 * html 必须是 renderMarkdown 的输出（已消毒）；链接地址由 fileUrl 生成，不取回复里的文字。
 */
export function linkifyRunFiles(html: string, paths: readonly string[], urlFor: (path: string) => string): string {
  if (!paths.length || !html.includes('<code')) return html;
  const known = new Set(paths);
  const match = (raw: string): string | null => {
    const text = raw.trim().replace(/^\.\//, '');
    if (known.has(text)) return text;
    if (!text.startsWith('/')) return null;
    // 绝对路径：取最长的、能和某个文件对上的后缀
    const parts = text.split('/');
    for (let i = 1; i < parts.length; i++) {
      const tail = parts.slice(i).join('/');
      if (known.has(tail)) return tail;
    }
    return null;
  };
  const template = document.createElement('template');
  template.innerHTML = html;
  let changed = false;
  template.content.querySelectorAll('code').forEach(code => {
    if (code.closest('pre, a')) return;
    const path = match(code.textContent ?? '');
    if (!path) return;
    const link = document.createElement('a');
    link.href = urlFor(path);
    link.setAttribute('download', path.split('/').pop() ?? path);
    link.title = `下载 ${path}`;
    code.replaceWith(link);
    link.appendChild(code);
    changed = true;
  });
  return changed ? template.innerHTML : html;
}

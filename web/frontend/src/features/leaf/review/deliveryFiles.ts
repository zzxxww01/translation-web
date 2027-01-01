import { apiClient, ApiErrorWrapper } from '@/shared/api/client';
import { canCopyDraft, loadItem, writeValidated, type Followup, type Output, type ReviewItem } from './api';

export const fileUrl = (id: string, version?: string) => '/api/slack-inbox/files/' + encodeURIComponent(id) +
  (version ? '?v=' + encodeURIComponent(version) : '');

export const resultUrl = (note: Followup, output: Output) =>
  '/review/followups/' + encodeURIComponent(note.id) + '/result/' + encodeURIComponent(output.key);

export const outputUrl = (output: Output, file: string) =>
  '/api/leaf/exports/' + [output.project!, output.job!, file].map(encodeURIComponent).join('/');

export const readResult = (note: Followup, output: Output, signal?: AbortSignal) =>
  apiClient.get<{ text: string; version: string }>(resultUrl(note, output), { retry: false, signal });

function save(blob: Blob, name: string) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(link.href), 30000);
}
const basename = (s: string) => s.replace(/[^\p{L}\p{N} -]/gu, '').slice(0, 56).trim() || 'Leaf';

export function markdownForDesk(text: string, original: string, title: string) {
  if (!original || !title || original === title) return text;
  // A shorter desk heading may only replace the exact heading it was prepared for.
  const first = /^(\uFEFF?#[ \t]+)([^\r\n]+)/.exec(text);
  if (!first || first[2].trim() !== original || /[\r\n]/.test(title)) {
    throw new ApiErrorWrapper('文章已更新，请审核最新排版', 409);
  }
  return first[1] + title + text.slice(first[0].length);
}

export async function downloadMarkdown(note: Followup, output: Output, original: string, title: string) {
  const { text } = await readResult(note, output);
  if (!text?.trim()) throw new Error('译稿暂时无法读取，请刷新后重试');
  const copy = markdownForDesk(text, original, title);
  save(new Blob([copy], { type: 'text/markdown;charset=utf-8' }), basename(title || note.title) + '.md');
}

async function check(item: ReviewItem) {
  const current = await loadItem(item.id);
  if (current.version !== item.version || current.blocked || current.missingFiles)
    throw new ApiErrorWrapper('稿件或配图已变动，请重新审核', 409);
}

export async function takeImages(item: ReviewItem) {
  const images = item.materials?.files.filter(f => f.kind === 'image') ?? [];
  if (!images.length || (item.delivery && images.length !== item.delivery.imageCount))
    throw new Error('配图尚未齐全，请稍后刷新');
  if (images.length === 1) {
    await check(item);
    const res = await fetch(fileUrl(images[0].id, item.version), { cache: 'no-store' });
    const mime = res.headers.get('content-type')?.split(';')[0] ?? '';
    if (!res.ok || !/^image\/(jpeg|png|gif|webp|avif)$/.test(mime)) throw new Error('暂时无法读取配图');
    const blob = await res.blob();
    if (!blob.size) throw new Error('图片内容为空');
    await check(item);
    save(blob, basename(item.title) + '.' + mime.split('/')[1]);
  } else {
    const res = await fetch('/api/review/' + encodeURIComponent(item.id) + '/images?version=' +
      encodeURIComponent(item.version), { cache: 'no-store' });
    if (res.status === 409) throw new ApiErrorWrapper('配图有更新，请重新审核', 409);
    if (!res.ok || !res.headers.get('content-type')?.startsWith('application/zip')) throw new Error('配图未能打包，可打开预览逐张下载');
    save(await res.blob(), basename(item.title) + '-配图.zip');
  }
}

export function captionParts(body: string, sets?: string[][]) {
  if (!sets || sets.length < 2 || sets.some(files => !files.length)) return [];
  const markers = [...body.matchAll(/^【(\d+)\/(\d+)】([^\r\n]+)\r?\n/gm)];
  if (markers.length !== sets.length || markers[0].index !== 0 ||
      markers.some((m, i) => Number(m[1]) !== i + 1 || Number(m[2]) !== sets.length)) return [];
  const parts = markers.map((m, i) => ({
    title: m[3].trim(), body: body.slice(m.index! + m[0].length, markers[i + 1]?.index).trim(), files: sets[i],
  }));
  return parts.every(x => x.title && x.body) ? parts : [];
}

export function copyCaption(item: ReviewItem, index: number, field: 'title' | 'body') {
  const pack = item.delivery?.pack;
  const text = captionParts(item.body, pack?.sets)[index]?.[field];
  if (!text || !pack || !canCopyDraft(item)) throw new ApiErrorWrapper('请重新审核当前配文', 409);
  return writeValidated(text, loadItem(item.id).then(latest => {
    const source = latest.delivery?.pack;
    if (latest.version !== item.version || !canCopyDraft(latest) || source?.sha !== pack.sha ||
        latest.body !== item.body || JSON.stringify(source.sets) !== JSON.stringify(pack.sets))
      throw new ApiErrorWrapper('配文或原片已变动，请重新审核', 409);
  }));
}

export function clipUrl(item: ReviewItem, fid: string) {
  const clip = item.delivery?.pack?.cuts?.[fid];
  if (!clip) throw new ApiErrorWrapper('成片已更新，请重新审核', 409);
  return '/api/review/' + encodeURIComponent(item.id) + '/clips/' + encodeURIComponent(fid) + '?' +
    new URLSearchParams({ version: item.version, sha: clip.sha });
}

export async function takeVideo(item: ReviewItem, fid: string) {
  const clip = item.delivery?.pack?.cuts?.[fid];
  if (!clip || !canCopyDraft(item)) throw new ApiErrorWrapper('请重新核对成片', 409);
  const res = await fetch(clipUrl(item, fid) + '&download=true', { cache: 'no-store' });
  if (res.status === 409) throw new ApiErrorWrapper('成片已更新，请重新审核', 409);
  if (!res.ok || !res.headers.get('content-type')?.startsWith('video/mp4')) throw new Error('成片暂时无法读取');
  const blob = await res.blob();
  if (blob.size !== clip.size || await blob.slice(4, 8).text() !== 'ftyp') throw new Error('成片文件不完整，请重试');
  const current = await loadItem(item.id);
  if (!canCopyDraft(current) || current.version !== item.version || current.delivery?.pack?.cuts?.[fid]?.sha !== clip.sha)
    throw new ApiErrorWrapper('成片已更新，请重新审核', 409);
  save(blob, clip.name);
}

export async function takePack(item: ReviewItem) {
  const pack = item.delivery?.pack;
  if (!pack || !canCopyDraft(item)) throw new ApiErrorWrapper('请重新核对素材', 409);
  const params = new URLSearchParams({ version: item.version, sha: pack.sha });
  const res = await fetch('/api/review/' + encodeURIComponent(item.id) + '/pack?' + params, { cache: 'no-store' });
  if (res.status === 409) throw new ApiErrorWrapper('素材已变动，请刷新后重新审核', 409);
  if (!res.ok || !res.headers.get('content-type')?.startsWith('application/zip')) throw new Error('素材暂时无法读取');
  const blob = await res.blob();
  if (!blob.size) throw new Error('素材包为空');
  const name = pack.kind === 'subtitle' ? (item.delivery?.imageCount ? '字幕与配图' : '字幕') : '配图';
  save(blob, basename(item.title) + '-' + name + '.zip');
}

export function cutFile(output?: Output) {
  if (output?.state !== 'ready' || !output.job || !output.project) return;
  const filename = output.kind === 'transcript' ? '中英稿.txt' : '字幕.mp4';
  return output.files?.includes(filename) ? filename : undefined;
}

export async function takeCut(note: Followup, output: Output, name: string, title: string) {
  if (!output.project || !output.job || !output.files?.includes(name)) throw new Error('成片还在处理中');
  const before = await readResult(note, output);
  const res = await fetch(outputUrl(output, name), { cache: 'no-store' });
  if (!res.ok || res.headers.get('content-type')?.startsWith('text/html')) throw new Error('未能读取成品文件');
  const data = await res.blob();
  if (!data.size || (name.endsWith('.mp4') && await data.slice(4, 8).text() !== 'ftyp'))
    throw new Error('成片文件不完整，请重新读取');
  if ((await readResult(note, output)).version !== before.version) throw new ApiErrorWrapper('字幕已更新，请重新审核', 409);
  save(data, basename(title) + '-' + name);
}

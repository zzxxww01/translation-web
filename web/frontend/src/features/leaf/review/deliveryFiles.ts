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
        source.kind !== pack.kind || source.count !== pack.count || latest.body !== item.body ||
        JSON.stringify(source.sets) !== JSON.stringify(pack.sets)) {
      const message = pack.kind === 'pictures' ? '配文或配图已变动，请重新审核' : '配文或原片已变动，请重新审核';
      throw new ApiErrorWrapper(message, 409);
    }
  }));
}

export function pictureUrl(item: ReviewItem, position: string) {
  const pack = item.delivery?.pack;
  if (pack?.kind !== 'pictures' || !/^[1-9]\d*$/.test(position) || Number(position) > pack.count ||
      !pack.sets?.some(group => group.includes(position)))
    throw new ApiErrorWrapper('配图已更新，请重新审核', 409);
  return '/api/review/' + encodeURIComponent(item.id) + '/pack/pictures/' + position + '?' +
    new URLSearchParams({ version: item.version, sha: pack.sha });
}

function selectedPicture(item: ReviewItem, id: string, packed: boolean) {
  if (!canCopyDraft(item)) throw new ApiErrorWrapper('请重新核对配图', 409);
  if (packed) return pictureUrl(item, id);
  if (!item.materials?.files.some(f => f.kind === 'image' && f.id === id))
    throw new ApiErrorWrapper('配图已变动，请刷新重新审核', 409);
  return fileUrl(id, item.version);
}

async function readPicture(item: ReviewItem, id: string, packed: boolean) {
  const url = selectedPicture(item, id, packed);
  if (!packed) await check(item);
  const res = await fetch(url, { cache: 'no-store' });
  if (res.status === 409) throw new ApiErrorWrapper('配图已变动，请刷新重新审核', 409);
  const mime = res.headers.get('content-type')?.split(';')[0];
  if (!res.ok) throw new Error('暂时无法读取配图');
  if (mime !== 'image/png' && mime !== 'image/jpeg') throw new Error('这种格式请点击「取原图」下载');
  const blob = await res.blob();
  if (!blob.size) throw new Error('图片内容为空');
  const current = await loadItem(item.id);
  if (selectedPicture(current, id, packed) !== url || current.delivery?.mediaStamp !== item.delivery?.mediaStamp ||
      JSON.stringify(current.delivery?.pack?.sets) !== JSON.stringify(item.delivery?.pack?.sets))
    throw new ApiErrorWrapper('配图已更新，请重新审核', 409);
  return blob;
}

export async function takePicture(item: ReviewItem, position: string) {
  const blob = await readPicture(item, position, true);
  save(blob, basename(item.title) + '-配图' + position.padStart(2, '0') + (blob.type === 'image/png' ? '.png' : '.jpg'));
}

async function clipboardPng(blob: Blob) {
  if (blob.type === 'image/png') return blob;
  const image = await createImageBitmap(blob);
  try {
    if (image.width * image.height > 16_000_000) throw new Error('图片较大，请点「取原图」');
    const canvas = document.createElement('canvas');
    canvas.width = image.width;
    canvas.height = image.height;
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('图片无法复制，请取原图');
    ctx.drawImage(image, 0, 0);
    return await new Promise<Blob>((resolve, reject) => {
      canvas.toBlob(png => png ? resolve(png) : reject(new Error('图片无法复制，请取原图')), 'image/png');
    });
  } finally {
    image.close();
  }
}

export async function copyPicture(item: ReviewItem, id: string, packed: boolean) {
  const png = readPicture(item, id, packed).then(clipboardPng);
  void png.catch(() => {});
  try {
    await navigator.clipboard.write([new ClipboardItem({ 'image/png': png })]);
  } catch {
    await png;
    throw new Error('浏览器未允许复制图片，请点「取原图」');
  }
  await png;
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

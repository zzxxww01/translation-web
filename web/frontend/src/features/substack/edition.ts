import type { DeskEdition } from './api';

export function editionPath(edition: DeskEdition) {
  const params = new URLSearchParams({
    list: 'history', work: 'article', edition: edition.kind, task: edition.task,
  });
  return '/workbench?' + params;
}

export function editionAction(edition: DeskEdition) {
  if (edition.excerpt) return edition.kind === 'restored' ? '查看修复节选' : '查看节选';
  return { saved: '查看留存稿', translated: '查看补译稿', restored: '查看修复稿', library: '查看往期稿' }[edition.kind];
}

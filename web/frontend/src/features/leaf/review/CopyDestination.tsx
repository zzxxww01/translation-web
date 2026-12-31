import { ArrowUpRight } from 'lucide-react';

// Never infer a publishing platform from a language, topic or channel name.
export function CopyDestination({ platform }: { platform?: string }) {
  const site = platform === '小红书' ? ['https://creator.xiaohongshu.com/', '前往小红书']
    : platform === '公众号' || platform === '微信公众号' ? ['https://mp.weixin.qq.com/', '前往公众号后台'] : null;
  return site && <a className="wk-site" href={site[0]} target="_blank" rel="noreferrer">
    {site[1]}<ArrowUpRight aria-hidden />
  </a>;
}

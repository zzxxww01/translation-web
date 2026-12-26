import {
  BookOpenText,
  CircuitBoard,
  FlaskConical,
  Languages,
  MessagesSquare,
  Orbit,
  Telescope,
  Zap,
} from 'lucide-react';
import type { ReviewSummary } from './api';

export function SlackMark() {
  return (
    <svg className="slack" viewBox="0 0 24 24" aria-hidden="true">
      {['#31bacf', '#29ae83', '#efad3b', '#da275c'].map((fill, i) => (
        <g key={fill} fill={fill} transform={`rotate(${90 * i} 12 12)`}>
          <rect x="1" y="6.7" width="10.4" height="4.65" rx="2.33" />
          <path d="M11.4 5.65H9a2.33 2.33 0 112.4-2.33Z" />
        </g>
      ))}
    </svg>
  );
}

const topics = [
  [/天文|行星|银河|宇宙|太空|星系|space|orbit/i, Orbit, '#252959', '#c8cdeb'],
  [/芯片|半导体|人工智能|机器学习|\bai\b|gpu|chip/i, CircuitBoard, '#bbe5d7', '#12523f'],
  [/实验|医学|科学|生物|化学|研究|science/i, FlaskConical, '#d7edfe', '#315b85'],
  [/电池|能源|汽车|动力|能源|energy/i, Zap, '#f5dabd', '#974424'],
  [/望远镜|探测器|发现/i, Telescope, '#d6d9fd', '#242d60'],
  [/文章/, BookOpenText, '#d0ddff', '#273e74'],
  [/短讯/, MessagesSquare, '#f3e4b7', '#805330'],
  [/.*/, Languages, '#cae8da', '#13553d'],
] as const;

export function Artwork({ item }: { item: ReviewSummary }) {
  const [, Icon, bg, ink] = topics.find(([test]) => test.test(item.title + ' ' + item.kind))!;
  return (
    <svg viewBox="0 0 70 80" className="art" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <rect width="70" height="80" fill={bg} />
      <g fill={ink}>
        <circle cx="0" cy="80" r="29" opacity=".11" />
        <circle cx="68" cy="2" r="32" opacity=".09" />
        <path d="M12 7l1.6 4.4L18 13l-4.4 1.6L12 19l-1.6-4.4L6 13l4.4-1.6zM58 60l2 6 6 2-6 2-2 6-2-6-6-2 6-2z" />
        <circle cx="9" cy="65" r="2" />
        <circle cx="59" cy="14" r="1.5" />
      </g>
      <g transform="translate(13,18) rotate(-14 22 22)">
        <Icon style={{ width: 44, height: 44 }} size={44} color={ink} strokeWidth={1.8} />
      </g>
    </svg>
  );
}

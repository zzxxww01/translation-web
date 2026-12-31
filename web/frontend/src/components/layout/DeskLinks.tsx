import type { ComponentProps } from 'react';
import { Link } from 'react-router-dom';
import { useDeskOrigin, useDeskReturn } from './deskLinksRoute';

export function DeskLink(props: Omit<ComponentProps<typeof Link>, 'state'>) {
  const origin = useDeskOrigin();
  return <Link {...props} state={origin} />;
}

export function DeskReturn({ children = '返回工作台', ...props }: Omit<ComponentProps<typeof Link>, 'to' | 'state'>) {
  const { link } = useDeskReturn();
  return <Link {...props} {...link}>{children}</Link>;
}

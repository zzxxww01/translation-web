import { createContext, useContext } from 'react';
import type { Row } from './deliveryRows';
import type { Platform, ReviewBoard, ReviewItem, Step } from './api';
import type { Modal } from './Panels';

interface Controls {
  board: ReviewBoard;
  rows: Row[];
  busy: boolean;
  run: (action: () => Promise<void>) => void;
  show: (value: Modal) => void;
  refresh: () => void;
  choose: (row?: Row) => void;
  next?: () => void;
  destination: (row: Row, platform: Platform) => void;
  record: (row: Row, step: Step, stamp?: string) => Promise<void>;
  update: (updated: ReviewItem) => Promise<void>;
}
export const DeliveryContext = createContext<Controls | null>(null);
export const useDelivery = () => useContext(DeliveryContext)!;

export interface BksecEntryRow {
  bksec_enabled?: boolean;
  bksec_dispatch_allowed?: boolean;
  bksec_dispatch_disabled_reason?: string;
}

/** 单条「更多 → BKSEC发单」：是否渲染入口（不含权限） */
export const shouldShowBksecEntry = (row: BksecEntryRow) => Boolean(row.bksec_enabled);

/**
 * 单条入口是否可点（不含权限）。
 * 协议要求直接使用后端 bksec_dispatch_allowed，不要前端再拼 status / push_status / ticket_finished。
 */
export const isBksecEntryEnabled = (row: BksecEntryRow) => (
  shouldShowBksecEntry(row) && Boolean(row.bksec_dispatch_allowed)
);

/** 禁用 tip：直接展示后端 reason */
export const bksecEntryTip = (row: BksecEntryRow) => (
  isBksecEntryEnabled(row) ? '' : String(row.bksec_dispatch_disabled_reason || '')
);

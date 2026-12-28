import { formatDurationClock } from '@model/application/execution-protocol';

import ToolManageService from '@service/tool-manage';

import type { HistoryRecord } from './components/history-drawer.vue';
import type { ResultFile } from './ui-extension';

const parseAt = (value?: string | null) => {
  if (!value) return Number.NaN;
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? Number.NaN : parsed;
};

const readDurationMs = (value: unknown) => {
  if (value == null || value === '') return null;
  const ms = Number(value);
  return Number.isFinite(ms) ? ms : null;
};

/** 进行中未满 1 秒显示 --，满 1 秒直接换成耗时，不出现 0秒。已结束：结束时间减提交时间，没有结束时间再用 duration_ms。 */
export const resolveToolElapsed = (input: {
  status: HistoryRecord['status'];
  submittedAt?: string | null;
  finishedAt?: string | null;
  durationMs?: number | null;
  now?: number;
}) => {
  const start = parseAt(input.submittedAt);
  if (input.status === 'running') {
    if (Number.isNaN(start)) return '--';
    const elapsed = Math.floor(((input.now ?? Date.now()) - start) / 1000);
    if (elapsed < 1) return '--';
    return formatDurationClock(elapsed);
  }
  if (input.durationMs != null) {
    const seconds = input.durationMs > 0
      ? Math.max(1, Math.round(input.durationMs / 1000))
      : 0;
    return formatDurationClock(seconds);
  }
  const end = parseAt(input.finishedAt);
  if (!Number.isNaN(start) && !Number.isNaN(end) && end >= start) {
    return formatDurationClock(Math.floor((end - start) / 1000));
  }
  return '--';
};

const filenameFromHeader = (header: string | null, fallback: string) => {
  if (!header) return fallback;
  const encoded = header.match(/filename\*=UTF-8''([^;]+)/i);
  if (encoded?.[1]) {
    try {
      return decodeURIComponent(encoded[1]);
    } catch {
      return encoded[1];
    }
  }
  const plain = header.match(/filename="?([^";]+)"?/i);
  return plain?.[1] || fallback;
};

const readAttachmentResponse = async (url: string) => {
  const response = await fetch(url, { credentials: 'include' });
  const type = response.headers.get('content-type') || '';
  if (type.includes('json')) {
    const body = await response.json().catch(() => null);
    throw new Error((body && typeof body.message === 'string' && body.message) || '下载失败');
  }
  if (!response.ok) throw new Error('下载失败');
  return response;
};

/** 源文件走原下载地址。export_format=pdf 失败时响应是 JSON，把 message 抛出。 */
export const saveAttachment = async (url: string, fallbackName: string) => {
  const response = await readAttachmentResponse(url);
  const blob = await response.blob();
  const name = filenameFromHeader(response.headers.get('content-disposition'), fallbackName);
  const objectUrl = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = objectUrl;
  link.download = name;
  link.click();
  URL.revokeObjectURL(objectUrl);
};

export const readAttachmentBytes = async (url: string, fallbackName: string) => {
  const response = await readAttachmentResponse(url);
  const buffer = await response.arrayBuffer();
  return {
    name: filenameFromHeader(response.headers.get('content-disposition'), fallbackName),
    data: new Uint8Array(buffer),
  };
};

export const pdfAttachmentUrl = (url?: string) => {
  if (!url) return '';
  const next = new URL(url, window.location.origin);
  next.searchParams.set('export_format', 'pdf');
  return next.toString();
};

const formatTime = (value?: string | null) => {
  if (!value) return '--';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : formatDateTime(date);
};

const padTime = (value: number) => String(value).padStart(2, '0');

const formatDateTime = (date: Date) => (
  `${date.getFullYear()}-${padTime(date.getMonth() + 1)}-${padTime(date.getDate())} ${padTime(date.getHours())}:${padTime(date.getMinutes())}:${padTime(date.getSeconds())}`
);

const isTimeCondition = (item: { display_name?: string; raw_name?: string }) => {
  const label = String(item?.display_name || '');
  const rawName = String(item?.raw_name || '');
  return label.includes('时间') || /time/i.test(rawName);
};

const formatOneTime = (raw: string) => {
  const text = raw.trim();
  if (/^\d{13}$/.test(text)) {
    const date = new Date(Number(text));
    return Number.isNaN(date.getTime()) ? text : formatDateTime(date);
  }
  if (/^\d{4}-\d{2}-\d{2}[T ]/.test(text)) {
    const date = new Date(text);
    return Number.isNaN(date.getTime()) ? text : formatDateTime(date);
  }
  return text;
};

/** 只格式化展示。回填仍用 input_summary 里的原始时间戳。 */
const formatConditionValue = (value: unknown, time: boolean) => {
  if (value == null || value === '') return '';
  if (!time) return String(value);
  const source = Array.isArray(value)
    ? value
    : String(value).replace(/^\[|\]$/g, '').split(',');
  const parts = source.map(item => String(item).trim()).filter(Boolean);
  if (!parts.length) return '';
  return parts.map(formatOneTime).join(parts.length > 1 ? ' ~ ' : '');
};

export const mapStatus = (status?: string): HistoryRecord['status'] => {
  if (status === 'succeeded') return 'success';
  if (status === 'timed_out') return 'timeout';
  if (status === 'submitting' || status === 'processing') return 'running';
  return 'failed';
};

export const isRunningStatus = (status?: string) => status === 'submitting' || status === 'processing';

export const attachmentsToFiles = (attachments: any[] = []): ResultFile[] => attachments.map((item, index) => {
  const name = String(item?.filename || `文件${index + 1}`);
  const contentType = String(item?.content_type || '').toLowerCase();
  const lowerName = name.toLowerCase();
  let kind: ResultFile['kind'] = 'other';
  if (contentType.startsWith('image/') || /\.(png|jpe?g|gif|webp)$/i.test(lowerName)) kind = 'image';
  else if (contentType.includes('html') || lowerName.endsWith('.html')) kind = 'html';
  else if (contentType.includes('markdown') || lowerName.endsWith('.md')) kind = 'markdown';
  else if (contentType.includes('zip') || lowerName.endsWith('.zip')) kind = 'zip';
  const id = item?.attachment_id ? String(item.attachment_id) : '';
  const isCsv = contentType.includes('csv') || lowerName.endsWith('.csv');
  const previewable = item?.previewable === true && kind !== 'zip' && !isCsv && !!id;
  const exportFormats = Array.isArray(item?.export_formats)
    ? item.export_formats.map((format: unknown) => String(format))
    : [];
  return {
    id: id || `${name}-${index}`,
    name,
    description: previewable ? '' : '不可预览，仅支持下载',
    previewable,
    kind,
    url: id ? ToolManageService.executionAttachmentUrl(id, previewable ? 'inline' : 'attachment') : undefined,
    downloadUrl: id ? ToolManageService.executionAttachmentUrl(id, 'attachment') : undefined,
    exportFormats,
  };
});

export const mapExecution = (row: any): HistoryRecord => {
  const summary = Array.isArray(row?.input_summary) ? row.input_summary : [];
  const refill: Record<string, unknown> = {};
  summary.forEach((item: any) => {
    if (item?.refillable && item?.hidden !== true && item?.raw_name) {
      refill[item.raw_name] = item.value;
    }
  });
  const status = mapStatus(row?.status);
  const submittedAt = row?.submitted_at ? String(row.submitted_at) : '';
  const finishedAtRaw = row?.finished_at ? String(row.finished_at) : '';
  const durationMs = readDurationMs(row?.duration_ms);
  return {
    id: String(row?.execution_id || ''),
    time: formatTime(submittedAt),
    submittedAt,
    conditions: summary.map((item: any) => ({
      label: item?.display_name || item?.raw_name || '',
      value: item?.hidden ? '' : formatConditionValue(item?.value, isTimeCondition(item)),
      rawName: item?.raw_name ? String(item.raw_name) : '',
      hidden: item?.hidden === true,
    })),
    durationMs,
    durationText: resolveToolElapsed({
      status,
      submittedAt,
      finishedAt: finishedAtRaw,
      durationMs,
    }),
    status,
    upstreamStatus: row?.status || '',
    reason: row?.message || '',
    refill,
    taskId: row?.execution_id,
    responseMode: row?.execution_mode,
    updatedAt: formatTime(row?.updated_at),
    finishedAt: formatTime(finishedAtRaw),
    finishedAtRaw,
    files: status === 'success' ? attachmentsToFiles(row?.attachments) : [],
  };
};

/** 后来的摘要包没有时间时，保留同一条记录上已经展示过的更新时间和结束时间。 */
export const keepKnownTimes = (next: HistoryRecord, prev?: HistoryRecord | null): HistoryRecord => {
  if (!prev || prev.id !== next.id) return next;
  const prefer = (incoming?: string, current?: string) => (
    incoming && incoming !== '--' ? incoming : (current || incoming || '--')
  );
  return {
    ...next,
    updatedAt: prefer(next.updatedAt, prev.updatedAt),
    finishedAt: prefer(next.finishedAt, prev.finishedAt),
    finishedAtRaw: next.finishedAtRaw || prev.finishedAtRaw || '',
  };
};

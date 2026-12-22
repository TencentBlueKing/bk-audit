export interface NoticeAggregateOption {
  id: string;
  name: string;
  insert: string;
}

export interface TemplateEventField {
  fieldName: string;
  label: string;
  fieldType?: string;
}

const LAST: NoticeAggregateOption = { id: 'last', name: '取最后一条', insert: 'aggregate:last' };
const COLLECT: NoticeAggregateOption = {
  id: 'collect',
  name: '去重合并',
  insert: 'aggregate:collect',
};
const FIRST: NoticeAggregateOption = { id: 'first', name: '取第一条', insert: 'aggregate:first' };
const DISTINCT: NoticeAggregateOption = { id: 'distinct', name: '去重计数', insert: 'aggregate:distinct' };
const COUNT: NoticeAggregateOption = { id: 'count', name: '计数', insert: 'aggregate:count' };
const TIME_MAX: NoticeAggregateOption = { id: 'max', name: '最大值（最新时间）', insert: 'aggregate:max' };
const TIME_MIN: NoticeAggregateOption = { id: 'min', name: '最小值（最早时间）', insert: 'aggregate:min' };
const SUM: NoticeAggregateOption = { id: 'sum', name: '求和', insert: 'aggregate:sum' };
const AVG: NoticeAggregateOption = { id: 'avg', name: '平均值', insert: 'aggregate:avg' };
const MAX: NoticeAggregateOption = { id: 'max', name: '最大值', insert: 'aggregate:max' };
const MIN: NoticeAggregateOption = { id: 'min', name: '最小值', insert: 'aggregate:min' };

const NUMBER_TYPES = new Set(['int', 'long', 'float', 'double']);
const TIME_FIELD_NAMES = new Set(['event_time', 'event_end_time']);
const NUMBER_FIELD_NAMES = new Set(['raw_event_id']);

export type NoticeFieldKind = 'string' | 'time' | 'number';

export const noticeFieldKind = (fieldType?: string, fieldName?: string): NoticeFieldKind => {
  const type = (fieldType || '').toLowerCase();
  if (NUMBER_TYPES.has(type)) return 'number';
  if (type === 'timestamp') return 'time';
  if (!type && fieldName && NUMBER_FIELD_NAMES.has(fieldName)) return 'number';
  if (!type && fieldName && TIME_FIELD_NAMES.has(fieldName)) return 'time';
  return 'string';
};

export const noticeAggregationOptions = (
  fieldType?: string,
  fieldName?: string,
): NoticeAggregateOption[] => {
  const kind = noticeFieldKind(fieldType, fieldName);
  if (kind === 'number') {
    return [LAST, SUM, AVG, MAX, MIN, COUNT, DISTINCT];
  }
  if (kind === 'time') {
    return [LAST, TIME_MAX, TIME_MIN, COUNT, DISTINCT];
  }
  return [LAST, COLLECT, FIRST, DISTINCT, COUNT];
};

export const defaultNoticeAggregationId = () => LAST.id;

export const NOTICE_COLLECT_DELIMITER = {
  id: '%2C',
  name: '逗号',
};

export const insertNoticeEventAggregate = (
  insertText: string,
  optionId: string,
  fieldType?: string,
  fieldName?: string,
  delimiterId = NOTICE_COLLECT_DELIMITER.id,
) => {
  const matched = insertText.match(/^\{\{\s*(.+?)\s*\}\}$/);
  if (!matched) return insertText;
  const expr = matched[1];
  const name = fieldName || (expr.startsWith('event.') ? expr.slice('event.'.length) : expr);
  const option = noticeAggregationOptions(fieldType, name).find(item => item.id === optionId);
  if (!option) return insertText;
  if (option.id === 'collect') {
    return `{{${expr} | aggregate:collect | delimiter:${delimiterId}}}`;
  }
  return `{{${expr} | ${option.insert}}}`;
};

export const noticeEventInsertText = (fieldName: string) => `{{event.${fieldName}}}`;

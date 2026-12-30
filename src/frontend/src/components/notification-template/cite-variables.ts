import type { NotificationTemplateVariablePayload } from '@model/notice/notification';

import type {
  VariableAggregationOption,
  VariableGroup,
  VariableItem,
} from '@views/strategy-manage/strategy-create/components/step-bksec/variable-groups';

const GROUP_ORDER = ['risk', 'event', 'deadline', 'convergence'] as const;

const GROUP_LABEL: Record<(typeof GROUP_ORDER)[number], string> = {
  risk: '风险字段',
  event: '事件字段',
  deadline: '风险处理时限字段',
  convergence: '消息收敛字段',
};

const AGGREGATE_TOKEN = /^([A-Za-z_]\w*)\(([\s\S]+)\)$/;

export const noticeVariableInsertText = (token: string) => `{{${token}}}`;

export const parseNoticeVariableToken = (token: string) => {
  const matched = token.match(AGGREGATE_TOKEN);
  if (!matched) {
    return { field: token, fn: '' };
  }
  return { field: matched[2], fn: matched[1] };
};

export const noticeEventFieldName = (token: string) => {
  const { field } = parseNoticeVariableToken(token);
  if (field.startsWith('event.')) {
    return field.slice('event.'.length);
  }
  const matched = field.match(/^event_data\["(.+)"\]$/);
  return matched ? matched[1] : field;
};

export const noticeAggregateOptionName = (label: string, fallback: string) => {
  const splitAt = label.indexOf(':');
  if (splitAt > 0) return label.slice(0, splitAt);
  return label || fallback;
};

export const defaultNoticeAggregationId = (ids: string[] = []) => (
  ids.includes('latest') ? 'latest' : (ids[0] || '')
);

export const sortNoticeAggregations = <T extends { id: string }>(options: T[] = []) => {
  const latest = options.filter(item => item.id === 'latest');
  const rest = options.filter(item => item.id !== 'latest');
  return [...latest, ...rest];
};

const toCiteItem = (
  item: NotificationTemplateVariablePayload,
): VariableItem => ({
  token: item.token,
  label: item.label || item.token,
  sample: item.sample || '',
  insertText: noticeVariableInsertText(item.token),
  showSample: true,
  showAggregate: false,
});

interface EventFieldBucket {
  field: string;
  plain?: NotificationTemplateVariablePayload;
  aggregations: VariableAggregationOption[];
}

const toEventCiteItem = (bucket: EventFieldBucket): VariableItem => {
  const plainLabel = bucket.plain?.label || '';
  return {
    token: bucket.field,
    label: plainLabel || bucket.field,
    sample: bucket.plain?.sample || '',
    insertText: noticeVariableInsertText(bucket.field),
    aggregations: sortNoticeAggregations(bucket.aggregations),
    showSample: true,
    showAggregate: bucket.aggregations.length > 0,
  };
};

const buildEventItems = (list: NotificationTemplateVariablePayload[]) => {
  const buckets = new Map<string, EventFieldBucket>();
  list.forEach((item) => {
    if (!item?.token) return;
    const { field, fn } = parseNoticeVariableToken(item.token);
    const bucket = buckets.get(field) || { field, aggregations: [] };
    if (fn) {
      if (!bucket.aggregations.some(option => option.id === fn)) {
        bucket.aggregations.push({
          id: fn,
          name: noticeAggregateOptionName(item.label || '', fn),
          token: item.token,
          sample: item.sample || '',
        });
      }
    } else {
      bucket.plain = item;
    }
    buckets.set(field, bucket);
  });
  return [...buckets.values()].map(toEventCiteItem);
};

export const buildNoticeVariableGroups = (
  list: NotificationTemplateVariablePayload[] = [],
): VariableGroup[] => {
  const buckets = new Map<string, NotificationTemplateVariablePayload[]>();
  list.forEach((item) => {
    if (!item?.token || !item.group) return;
    const items = buckets.get(item.group) || [];
    items.push(item);
    buckets.set(item.group, items);
  });
  return GROUP_ORDER
    .filter(group => buckets.has(group))
    .map((group) => {
      const source = buckets.get(group) || [];
      return {
        key: group,
        label: GROUP_LABEL[group],
        showSample: true,
        showAggregate: group === 'event',
        items: group === 'event'
          ? buildEventItems(source)
          : source.map(item => toCiteItem(item)),
      };
    });
};

const EVENT_DATA_TOKEN = /^event_data\[\s*["'](.+?)["']\s*\]$/;
const LEGAL_EVENT_FIELD = /^[A-Za-z_\u4e00-\u9fff][\w\u4e00-\u9fff]*$/;

export const expandNoticeVariableTokens = (tokens: string[] = []) => {
  const expanded = new Set<string>();
  tokens.forEach((token) => {
    if (!token) return;
    expanded.add(token);
    const { field, fn } = parseNoticeVariableToken(token);
    const aliasField = (() => {
      if (field.startsWith('event.')) {
        return `event_data["${field.slice('event.'.length)}"]`;
      }
      const matched = field.match(EVENT_DATA_TOKEN);
      if (matched && LEGAL_EVENT_FIELD.test(matched[1])) {
        return `event.${matched[1]}`;
      }
      return '';
    })();
    if (!aliasField) return;
    expanded.add(fn ? `${fn}(${aliasField})` : aliasField);
  });
  return [...expanded];
};

export const collectNoticeVariableTokens = (
  list: NotificationTemplateVariablePayload[] = [],
) => expandNoticeVariableTokens(list.map(item => item.token).filter(Boolean));

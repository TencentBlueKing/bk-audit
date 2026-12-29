import type { NotificationTemplateVariablePayload } from '@model/notice/notification';

import type { VariableGroup, VariableItem } from '@views/strategy-manage/strategy-create/components/step-bksec/variable-groups';

const GROUP_ORDER = ['risk', 'event', 'deadline', 'convergence'] as const;

const GROUP_LABEL: Record<(typeof GROUP_ORDER)[number], string> = {
  risk: '风险字段',
  event: '事件字段',
  deadline: '风险处理时限字段',
  convergence: '消息收敛字段',
};

export const noticeVariableInsertText = (token: string) => `{{${token}}}`;

export const noticeEventFieldName = (token: string) => {
  if (token.startsWith('event.')) {
    return token.slice('event.'.length);
  }
  const matched = token.match(/^event_data\["(.+)"\]$/);
  return matched ? matched[1] : token;
};

const toCiteItem = (
  item: NotificationTemplateVariablePayload,
  group: string,
): VariableItem => ({
  token: item.token,
  label: item.label || item.token,
  sample: item.sample || '',
  insertText: noticeVariableInsertText(item.token),
  showSample: true,
  showAggregate: group === 'event',
});

export const buildNoticeVariableGroups = (
  list: NotificationTemplateVariablePayload[] = [],
): VariableGroup[] => {
  const buckets = new Map<string, VariableItem[]>();
  list.forEach((item) => {
    if (!item?.token || !item.group) return;
    const items = buckets.get(item.group) || [];
    items.push(toCiteItem(item, item.group));
    buckets.set(item.group, items);
  });
  return GROUP_ORDER
    .filter(group => buckets.has(group))
    .map(group => ({
      key: group,
      label: GROUP_LABEL[group],
      showSample: true,
      showAggregate: group === 'event',
      items: buckets.get(group) || [],
    }));
};

const EVENT_DATA_TOKEN = /^event_data\[\s*["'](.+?)["']\s*\]$/;
const LEGAL_EVENT_FIELD = /^[A-Za-z_\u4e00-\u9fff][\w\u4e00-\u9fff]*$/;

export const expandNoticeVariableTokens = (tokens: string[] = []) => {
  const expanded = new Set<string>();
  tokens.forEach((token) => {
    if (!token) return;
    expanded.add(token);
    if (token.startsWith('event.')) {
      expanded.add(`event_data["${token.slice('event.'.length)}"]`);
      return;
    }
    const matched = token.match(EVENT_DATA_TOKEN);
    if (matched && LEGAL_EVENT_FIELD.test(matched[1])) {
      expanded.add(`event.${matched[1]}`);
    }
  });
  return [...expanded];
};

export const collectNoticeVariableTokens = (
  list: NotificationTemplateVariablePayload[] = [],
) => expandNoticeVariableTokens(list.map(item => item.token).filter(Boolean));

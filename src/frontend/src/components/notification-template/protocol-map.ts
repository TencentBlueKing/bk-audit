import {
  NOTICE_TYPE_FROM_API,
  NOTICE_TYPE_TO_API,
} from '@model/notice/notice-protocol';

import {
  type NoticeChannel,
  type NoticeTemplateMap,
  cloneTemplates,
  createBuiltinTemplates,
  noticeChannels,
  noticeTypes,
} from './catalog';

export interface LocalConvergenceRule {
  id: string;
  name: string;
  types: string[];
  windowMinutes: number;
  enabled: boolean;
}

export const toLocalConvergenceRules = (
  rules: Array<{
    id?: number;
    name: string;
    event_types: string[];
    window_minutes: number;
    enabled: boolean;
  }> = [],
): LocalConvergenceRule[] => rules.map(rule => ({
  id: rule.id !== undefined && rule.id !== null ? String(rule.id) : `rule-${rule.name}`,
  name: rule.name,
  types: (rule.event_types || []).map(type => NOTICE_TYPE_FROM_API[type] || type),
  windowMinutes: rule.window_minutes,
  enabled: rule.enabled,
}));

export const toApiConvergenceRules = (rules: LocalConvergenceRule[]) => rules.map((rule) => {
  const payload: {
    id?: number;
    name: string;
    event_types: string[];
    window_minutes: number;
    enabled: boolean;
  } = {
    name: rule.name,
    event_types: rule.types.map(type => NOTICE_TYPE_TO_API[type] || type),
    window_minutes: Number(rule.windowMinutes),
    enabled: rule.enabled,
  };
  if (/^\d+$/.test(rule.id)) {
    payload.id = Number(rule.id);
  }
  return payload;
});

export const templatesFromApi = (
  list: Array<{
    local_type?: string;
    local_channel?: string;
    template_type?: string;
    channel?: string;
    title?: string;
    body?: string;
  }> = [],
): NoticeTemplateMap => {
  const map = createBuiltinTemplates();
  list.forEach((item) => {
    const type = item.local_type || item.template_type || '';
    const channel = (item.local_channel || item.channel || '') as NoticeChannel;
    if (!map[type] || !noticeChannels.some(entry => entry.id === channel)) {
      return;
    }
    map[type][channel] = {
      subject: item.title || '',
      body: item.body || '',
    };
  });
  noticeTypes.forEach((type) => {
    noticeChannels.forEach((channel) => {
      if (!map[type.id][channel.id]) {
        map[type.id][channel.id] = cloneTemplates(createBuiltinTemplates())[type.id][channel.id];
      }
    });
  });
  return map;
};

type UpdateRecord = { updated_by?: string; updated_at?: string | null };

export const latestTemplateUpdater = (list: UpdateRecord[] = []) => [...list]
  .filter(item => item.updated_by || item.updated_at)
  .sort((left, right) => String(right.updated_at || '').localeCompare(String(left.updated_at || '')))[0];

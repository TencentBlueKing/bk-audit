import { NOTICE_CHANNEL_TO_API } from '@model/notice/notice-protocol';

const FALLBACK = {
  duration: 7,
  interval: 1,
  maxCount: 7,
  delay: 14,
};

const extractToken = (value: unknown) => {
  const text = String(value ?? '').trim();
  const matched = text.match(/^\{\{\s*(.+?)\s*\}\}$/);
  if (matched) {
    return matched[1].trim();
  }
  return '';
};

const normalizeFieldToken = (token: string) => {
  const text = token.trim();
  const eventData = text.match(/^event_data\[\s*["'](.+?)["']\s*\]$/);
  if (eventData) {
    return eventData[1];
  }
  return text;
};

const toPositiveInt = (value: unknown, fallback: number) => {
  const num = Number(value);
  return Number.isInteger(num) && num > 0 ? num : fallback;
};

export const isDeadlineFieldRef = (value: unknown) => (
  Boolean(extractToken(value))
);

export const isPositiveDeadlineNumber = (value: unknown) => (
  /^[1-9]\d*$/.test(String(value ?? '').trim())
);

export const isValidDeadlineNumber = (value: unknown) => (
  isDeadlineFieldRef(value) || isPositiveDeadlineNumber(value)
);

export const findInvalidDeadlineNumber = (deadline?: Record<string, any> | null) => {
  if (!deadline?.deadlineEnabled) {
    return '';
  }
  if (!isValidDeadlineNumber(deadline.deadlineValue)) {
    return 'deadlineValue';
  }
  if (!isValidDeadlineNumber(deadline.remindInterval)) {
    return 'remindInterval';
  }
  if (!deadline.remindUnlimited && !isValidDeadlineNumber(deadline.remindCount)) {
    return 'remindCount';
  }
  if (deadline.upgradeEnabled && !isValidDeadlineNumber(deadline.upgradeDelay)) {
    return 'upgradeDelay';
  }
  return '';
};

const isFieldValueType = (valueType: unknown) => (
  valueType === 'field' || valueType === 'variable'
);

const fieldRef = (token: string) => `{{ ${token} }}`;

const toDurationConfig = (value: unknown, unit: 'hour' | 'day', fallback: number) => {
  const token = normalizeFieldToken(extractToken(value));
  if (token) {
    return {
      value_type: 'field' as const,
      token,
      unit,
    };
  }
  return {
    value: toPositiveInt(value, fallback),
    unit,
  };
};

const toNumericOrField = (value: unknown, fallback: number) => {
  const token = normalizeFieldToken(extractToken(value));
  if (token) {
    return {
      value_type: 'field' as const,
      token,
    };
  }
  return toPositiveInt(value, fallback);
};

const fromFieldOrNumber = (value: unknown, fallback: number): string | number => {
  if (value && typeof value === 'object') {
    const rec = value as Record<string, any>;
    if (isFieldValueType(rec.value_type) && rec.token) {
      return fieldRef(String(rec.token));
    }
    if (rec.value !== undefined && rec.value !== null && rec.value !== '') {
      return rec.value;
    }
    if (rec.interval !== undefined && rec.interval !== null && rec.interval !== '') {
      return fromFieldOrNumber(rec.interval, fallback);
    }
    if (rec.delay !== undefined && rec.delay !== null && rec.delay !== '') {
      return fromFieldOrNumber(rec.delay, fallback);
    }
  }
  if (value === undefined || value === null || value === '') {
    return fallback;
  }
  return value as string | number;
};

const fromContainerField = (
  container: Record<string, any>,
  nestedKey: string,
  fallback: number,
) => {
  if (isFieldValueType(container.value_type) && container.token) {
    return fieldRef(String(container.token));
  }
  return fromFieldOrNumber(container[nestedKey], fallback);
};

export const toDeadlineConfig = (deadline?: Record<string, any> | null) => {
  if (!deadline) {
    return {};
  }
  if (!deadline.deadlineEnabled) {
    return { enabled: false };
  }
  const durationUnit = deadline.deadlineUnit === 'hour' ? 'hour' : 'day';
  const remindUnit = deadline.remindUnit === 'hour' ? 'hour' : 'day';
  const upgradeUnit = deadline.upgradeUnit === 'hour' ? 'hour' : 'day';
  const duration = toDurationConfig(deadline.deadlineValue, durationUnit, FALLBACK.duration);
  const intervalToken = normalizeFieldToken(extractToken(deadline.remindInterval));
  const reminder: Record<string, any> = {
    unit: remindUnit,
    unlimited: Boolean(deadline.remindUnlimited),
  };
  if (intervalToken) {
    reminder.value_type = 'field';
    reminder.token = intervalToken;
  } else {
    reminder.interval = toPositiveInt(deadline.remindInterval, FALLBACK.interval);
  }
  reminder.max_count = reminder.unlimited
    ? null
    : toNumericOrField(deadline.remindCount, FALLBACK.maxCount);
  const groupId = Array.isArray(deadline.upgradeGroupIds) ? deadline.upgradeGroupIds[0] : undefined;
  const delayToken = normalizeFieldToken(extractToken(deadline.upgradeDelay));
  const escalation: Record<string, any> = {
    enabled: Boolean(deadline.upgradeEnabled),
    unit: upgradeUnit,
  };
  if (delayToken) {
    escalation.value_type = 'field';
    escalation.token = delayToken;
  } else {
    escalation.delay = toPositiveInt(deadline.upgradeDelay, FALLBACK.delay);
  }
  if (escalation.enabled && groupId !== undefined && groupId !== null && groupId !== '') {
    const num = Number(groupId);
    escalation.user_group_id = Number.isNaN(num) ? groupId : num;
  }
  return {
    enabled: true,
    duration,
    reminder,
    escalation,
  };
};

export const toNoticeTemplateConfig = (deadline?: Record<string, any> | null) => {
  if (deadline?.templateMode !== 'custom' || !deadline.noticeTemplates?.risk_handle) {
    return { mode: 'default' };
  }
  const source = deadline.noticeTemplates.risk_handle;
  const templates: Record<string, { title: string; body: string }> = {};
  Object.keys(NOTICE_CHANNEL_TO_API).forEach((local) => {
    const api = NOTICE_CHANNEL_TO_API[local];
    if (!api || templates[api] || !source[local]) {
      return;
    }
    templates[api] = {
      title: source[local].subject || '',
      body: source[local].body || '',
    };
  });
  return {
    mode: 'custom',
    templates,
  };
};

export const fromDeadlineAndTemplate = (rule: Record<string, any> = {}) => {
  if (rule.deadline && !rule.deadline_config && !rule.notice_template_config) {
    return rule.deadline;
  }
  const config = rule.deadline_config || {};
  const template = rule.notice_template_config || {};
  const duration = config.duration || {};
  const reminder = config.reminder || {};
  const escalation = config.escalation || {};
  const templates = template.templates || {};
  const noticeTemplates = template.mode === 'custom'
    ? {
      risk_handle: {
        wecom: {
          subject: templates.rtx?.title || templates.wecom?.title || '',
          body: templates.rtx?.body || templates.wecom?.body || '',
        },
        mail: {
          subject: templates.mail?.title || '',
          body: templates.mail?.body || '',
        },
        sms: {
          subject: templates.sms?.title || '',
          body: templates.sms?.body || '',
        },
        voice: {
          subject: templates.voice?.title || '',
          body: templates.voice?.body || '',
        },
      },
    }
    : undefined;
  const durationValue = duration.value_type
    ? duration
    : duration.value;
  return {
    deadlineEnabled: Boolean(config.enabled),
    deadlineValue: fromFieldOrNumber(durationValue, FALLBACK.duration),
    deadlineUnit: duration.unit === 'hour' ? 'hour' : 'day',
    remindInterval: fromContainerField(reminder, 'interval', FALLBACK.interval),
    remindUnit: reminder.unit === 'hour' ? 'hour' : 'day',
    remindCount: fromFieldOrNumber(reminder.max_count, FALLBACK.maxCount),
    remindUnlimited: Boolean(reminder.unlimited),
    upgradeEnabled: Boolean(escalation.enabled),
    upgradeDelay: fromContainerField(escalation, 'delay', FALLBACK.delay),
    upgradeUnit: escalation.unit === 'hour' ? 'hour' : 'day',
    upgradeGroupIds: escalation.user_group_id !== undefined && escalation.user_group_id !== null
      ? [escalation.user_group_id]
      : [],
    templateMode: template.mode === 'custom' ? 'custom' : 'default',
    noticeTemplates,
  };
};

export const attachNoticeProtocol = (rule: Record<string, any>) => ({
  deadline_config: rule.deadline
    ? toDeadlineConfig(rule.deadline)
    : (rule.deadline_config || {}),
  notice_template_config: rule.deadline
    ? toNoticeTemplateConfig(rule.deadline)
    : (rule.notice_template_config || { mode: 'default' }),
});

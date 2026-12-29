import {
  type NoticeChannel,
  type NoticeTemplateMap,
  noticeChannels,
} from '@/components/notification-template/catalog';
import {
  hasUnclosedVariable,
  renderTemplate,
  textLength,
  unknownVariables,
} from '@/components/notification-template/render';

export type TemplateMode = 'default' | 'custom';

export const isCustomTemplate = (mode?: string) => mode === 'custom';

export const validateRiskHandleTemplates = (
  templates: NoticeTemplateMap | undefined,
  t: (key: string, params?: Record<string, string>) => string,
  allowedKeys: string[] = [],
) => {
  if (!templates?.risk_handle) {
    return t('自定义通知模板不完整');
  }
  const allowed = new Set(allowedKeys);
  for (const channel of noticeChannels) {
    const current = templates.risk_handle[channel.id as NoticeChannel];
    if (!current?.body?.trim()) {
      return t('{channel}正文不能为空', { channel: t(channel.label) });
    }
    if (channel.id === 'mail' && !current.subject?.trim()) {
      return t('邮件主题不能为空');
    }
    if (hasUnclosedVariable(current.subject || '') || hasUnclosedVariable(current.body)) {
      return t('模板语法错误：变量括号未闭合');
    }
    const unknown = unknownVariables(`${current.subject || ''}\n${current.body}`, allowed);
    if (unknown.length) {
      return t('存在当前通知类型不可用的变量：{keys}', { keys: unknown.join('、') });
    }
    if (channel.id === 'wecom' && textLength(renderTemplate(current.body, {}, allowed)) > 2048) {
      return t('企业微信正文超过 2048 字符');
    }
  }
  return '';
};

/*
  TencentBlueKing is pleased to support the open source community by making
  蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
  Copyright (C) 2023 THL A29 Limited,
  a Tencent company. All rights reserved.
  Licensed under the MIT License (the "License");
  you may not use this file except in compliance with the License.
  You may obtain a copy of the License at http://opensource.org/licenses/MIT
  Unless required by applicable law or agreed to in writing,
  software distributed under the License is distributed on
  an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
  either express or implied. See the License for the
  specific language governing permissions and limitations under the License.
  We undertake not to change the open source license (MIT license) applicable
  to the current version of the project delivered to anyone in the future.
*/
import { Button, InfoBox } from 'bkui-vue';
import { h, nextTick } from 'vue';

import i18n from '@language/index.js';

export type AuditConfirmKind = 'leave' | 'delete' | 'danger' | 'delete-input' | 'failure' | 'success';

export type AuditConfirmSegment = string | {
  text: string;
  tone?: 'danger' | 'link';
  onClick?: () => void;
};

export interface AuditConfirmMeta {
  label: string;
  value: string;
}

export interface OpenAuditConfirmOptions {
  kind: AuditConfirmKind;
  title: string;
  description?: string | AuditConfirmSegment[];
  metas?: AuditConfirmMeta[];
  confirmText?: string;
  /** 空字符串不显示取消按钮 */
  cancelText?: string;
  confirmTheme?: 'primary' | 'danger' | 'success' | 'warning';
  confirmTestId?: string;
  className?: string;
  inputHint?: string | AuditConfirmSegment[];
  inputPlaceholder?: string;
  expectedInput?: string;
  onConfirm?: () => void | Promise<void>;
  onCancel?: () => void;
}

export interface AuditConfirmHandle {
  hide: () => void;
  /** 确认 resolve(true)；取消 resolve(false)；确认回调抛错则 reject，弹窗保持打开 */
  promise: Promise<boolean>;
}

const KIND_TYPE: Record<AuditConfirmKind, 'warning' | 'danger' | 'success' | undefined> = {
  leave: undefined,
  delete: undefined,
  danger: 'warning',
  'delete-input': 'warning',
  failure: 'danger',
  success: 'success',
};

const renderSegments = (content?: string | AuditConfirmSegment[]) => {
  if (!content) return null;
  if (typeof content === 'string') return content;
  return content.map((segment) => {
    if (typeof segment === 'string') return segment;
    return h('span', {
      class: segment.tone ? `is-${segment.tone}` : undefined,
      onClick: segment.onClick,
    }, segment.text);
  });
};

const withColon = (label: string) => (label.endsWith('：') || label.endsWith(':') ? label : `${label}：`);

export const openAuditConfirm = (options: OpenAuditConfirmOptions): AuditConfirmHandle => {
  const { t } = i18n.global;
  const kind = options.kind;
  const expected = options.expectedInput ?? '';
  const inputValue = { current: '' };
  let loading = false;
  let settled = false;
  let resolvePromise: (value: boolean) => void = () => {};
  let rejectPromise: (reason?: unknown) => void = () => {};
  const promise = new Promise<boolean>((resolve, reject) => {
    resolvePromise = resolve;
    rejectPromise = reject;
  });
  // 调用方可以不接 promise。确认失败时弹窗保持打开，请求层自己提示。
  promise.catch(() => undefined);

  const finish = (confirmed: boolean) => {
    if (settled) return;
    settled = true;
    resolvePromise(confirmed);
  };

  const confirmText = options.confirmText ?? (kind === 'leave' ? t('离开') : kind === 'delete' || kind === 'delete-input' ? t('删除') : t('确定'));
  const cancelText = options.cancelText ?? (kind === 'failure' || kind === 'success' ? '' : t('取消'));
  const confirmTheme = options.confirmTheme ?? (kind === 'delete' || kind === 'delete-input' ? 'danger' : 'primary');

  const renderContent = () => {
    const description = renderSegments(options.description);
    const hint = renderSegments(options.inputHint);
    const metas = options.metas?.filter(item => item.label || item.value) ?? [];
    return h('div', { class: 'audit-confirm-body' }, [
      metas.length ? h('div', { class: 'audit-confirm-metas' }, metas.map(item => h('div', { class: 'audit-confirm-meta' }, [
        h('span', { class: 'audit-confirm-meta-label' }, withColon(item.label)),
        h('span', { class: 'audit-confirm-meta-value' }, item.value || '--'),
      ]))) : null,
      description ? h('div', {
        class: kind === 'leave' ? 'audit-confirm-plain' : 'audit-confirm-desc',
      }, description) : null,
      hint ? h('div', { class: 'audit-confirm-hint' }, hint) : null,
      kind === 'delete-input' ? h('input', {
        class: 'audit-confirm-input',
        value: inputValue.current,
        placeholder: options.inputPlaceholder || '',
        onInput: (event: Event) => {
          const target = event.target as HTMLInputElement;
          const cursor = target.selectionStart;
          inputValue.current = target.value;
          instance.update({
            content: renderContent,
            footer: renderFooter,
          });
          nextTick(() => {
            const input = document.querySelector('.audit-confirm--delete-input .audit-confirm-input') as HTMLInputElement | null;
            if (!input) return;
            input.focus();
            const pos = cursor ?? input.value.length;
            input.setSelectionRange(pos, pos);
          });
        },
      }) : null,
    ]);
  };

  const runConfirm = () => {
    if (loading) return;
    if (kind === 'delete-input' && inputValue.current !== expected) return;
    loading = true;
    instance.update({ footer: renderFooter });
    Promise.resolve(options.onConfirm?.()).then(() => {
      finish(true);
      instance.hide();
    })
      .catch((error) => {
        loading = false;
        instance.update({ footer: renderFooter });
        rejectPromise(error);
      });
  };

  const runCancel = () => {
    if (loading) return;
    finish(false);
    options.onCancel?.();
    instance.hide();
  };

  const renderFooter = () => h('div', { class: 'audit-confirm-actions' }, [
    confirmText ? h(Button, {
      theme: confirmTheme,
      loading,
      disabled: kind === 'delete-input' && inputValue.current !== expected,
      'data-testid': options.confirmTestId,
      onClick: runConfirm,
    }, () => confirmText) : null,
    cancelText ? h(Button, { onClick: runCancel }, () => cancelText) : null,
  ]);

  const instance = InfoBox({
    type: KIND_TYPE[kind],
    width: kind === 'leave' ? '400px' : 480,
    class: ['audit-confirm', `audit-confirm--${kind}`, options.className].filter((item): item is string => Boolean(item)),
    title: options.title,
    content: renderContent,
    footer: renderFooter,
    headerAlign: 'center',
    contentAlign: kind === 'leave' ? 'center' : 'left',
    footerAlign: 'center',
    closeIcon: kind !== 'leave',
    onClose: runCancel,
  });

  return {
    hide: () => instance.hide(),
    promise,
  };
};

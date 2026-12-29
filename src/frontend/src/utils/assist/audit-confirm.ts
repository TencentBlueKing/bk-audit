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

import failureIcon from '@/images/audit-confirm-failure.svg';
import successIcon from '@/images/audit-confirm-success.svg';
import warningIcon from '@/images/audit-confirm-warning.svg';

export type AuditConfirmKind = 'leave' | 'delete' | 'danger' | 'delete-input' | 'failure' | 'success';

export type AuditConfirmSegment = string | {
  text: string;
  tone?: 'danger' | 'link' | 'strong';
  onClick?: () => void;
};

export interface AuditConfirmMeta {
  label: string;
  value: string;
}

/** 关联信息 / 批量已选列表（Figma 弹窗梳理底部两档） */
export interface AuditConfirmList {
  title: string | AuditConfirmSegment[];
  items: string[];
  /** 列表可视最大高度，超出内部滚动；默认 160 */
  maxHeight?: number;
}

export interface OpenAuditConfirmOptions {
  kind: AuditConfirmKind;
  title: string;
  description?: string | AuditConfirmSegment[];
  metas?: AuditConfirmMeta[];
  /** 关联服务 / 已选对象等列表块 */
  list?: AuditConfirmList;
  confirmText?: string;
  /** 空字符串不显示取消/次按钮；success 可传次按钮文案 */
  cancelText?: string;
  confirmTheme?: 'primary' | 'danger' | 'success' | 'warning';
  confirmTestId?: string;
  className?: string;
  inputHint?: string | AuditConfirmSegment[];
  inputPlaceholder?: string;
  expectedInput?: string;
  onConfirm?: () => unknown | Promise<unknown>;
  /** 仅点取消/次按钮时触发；点右上角关闭不触发 */
  onCancel?: () => void;
}

export interface AuditConfirmHandle {
  hide: () => void;
  /** 确认 resolve(true)；取消或关闭 resolve(false)；确认回调抛错则 reject，弹窗保持打开 */
  promise: Promise<boolean>;
}

/** 不走 InfoBox type，避免 bkui Warn 描边图标叠出深色边；稿面 SVG 自行渲染 */
const KIND_ICON: Record<AuditConfirmKind, string | undefined> = {
  leave: undefined,
  delete: undefined,
  danger: warningIcon,
  'delete-input': warningIcon,
  failure: failureIcon,
  success: successIcon,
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

/**
 * 输入删除确认提示，统一为稿面「请输入…名称「xxx」…」格式。
 * @param label 前缀，如「请输入策略名称」（不要自带「或尾部空格）
 * @param name 需输入的确认名
 * @param suffix 闭括号后文案，如「以确认删除」；可空
 */
export const buildDeleteInputHint = (options: {
  label: string;
  name: string;
  suffix?: string;
  onCopy?: () => void;
}): AuditConfirmSegment[] => {
  const prefix = options.label.replace(/[「\s]+$/u, '');
  const suffix = options.suffix ?? '';
  return [
    `${prefix}「`,
    {
      text: options.name,
      tone: 'strong',
      onClick: options.onCopy,
    },
    suffix ? `」${suffix}` : '」',
  ];
};

const renderList = (list?: AuditConfirmList) => {
  if (!list?.items?.length) return null;
  const maxHeight = list.maxHeight ?? 160;
  const titleNodes = renderSegments(list.title);
  return h('div', { class: 'audit-confirm-list' }, [
    h('div', { class: 'audit-confirm-list__head' }, titleNodes ?? ''),
    h('div', {
      class: 'audit-confirm-list__body',
      style: { maxHeight: `${maxHeight}px` },
    }, list.items.map((item, index) => h('div', {
      class: ['audit-confirm-list__row', index % 2 === 1 ? 'is-stripe' : undefined],
      key: `${index}-${item}`,
    }, item))),
  ]);
};

export const openAuditConfirm = (options: OpenAuditConfirmOptions): AuditConfirmHandle => {
  const { t } = i18n.global;
  const kind = options.kind;
  const expected = (options.expectedInput ?? '').trim();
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
  // 关联 / 批量列表在稿上带 warning 图标；delete 本身无图标，有 list 时补 warning
  const iconUrl = KIND_ICON[kind] ?? (options.list?.items?.length ? warningIcon : undefined);
  const kindClass = options.list?.items?.length && kind === 'delete'
    ? 'audit-confirm--delete-list'
    : `audit-confirm--${kind}`;

  const isInputMatched = () => inputValue.current.trim() === expected;

  const renderTitle = () => h('div', {
    class: ['audit-confirm-heading', iconUrl ? 'has-icon' : undefined],
  }, [
    iconUrl ? h('img', {
      class: 'audit-confirm-icon',
      src: iconUrl,
      alt: '',
      draggable: false,
    }) : null,
    h('div', { class: 'audit-confirm-title-text' }, options.title),
  ]);

  const renderContent = () => {
    const description = renderSegments(options.description);
    const hint = renderSegments(options.inputHint);
    const metas = options.metas?.filter(item => item.label || item.value) ?? [];
    const inputNode = kind === 'delete-input' ? h('input', {
      class: 'audit-confirm-input',
      value: inputValue.current,
      placeholder: options.inputPlaceholder || '',
      onInput: (event: Event) => {
        const target = event.target as HTMLInputElement;
        const cursor = target.selectionStart;
        inputValue.current = target.value;
        // 传已渲染 VNode，避免 InfoBox 对同一 render 函数引用跳过 footer 更新
        refreshDeleteInput();
        nextTick(() => {
          const input = document.querySelector('.audit-confirm--delete-input .audit-confirm-input') as HTMLInputElement | null;
          if (!input) return;
          input.focus();
          const pos = cursor ?? input.value.length;
          input.setSelectionRange(pos, pos);
        });
      },
    }) : null;
    const formNode = kind === 'delete-input' ? h('div', { class: 'audit-confirm-form' }, [
      hint ? h('div', { class: 'audit-confirm-hint-row' }, [
        h('div', { class: 'audit-confirm-hint' }, hint),
        h('span', { class: 'audit-confirm-required', 'aria-hidden': 'true' }, '*'),
      ]) : null,
      inputNode,
    ]) : (hint ? h('div', { class: 'audit-confirm-hint' }, hint) : null);

    return h('div', { class: 'audit-confirm-body' }, [
      metas.length ? h('div', { class: 'audit-confirm-metas' }, metas.map(item => h('div', { class: 'audit-confirm-meta' }, [
        h('span', { class: 'audit-confirm-meta-label' }, withColon(item.label)),
        h('span', { class: 'audit-confirm-meta-value' }, item.value || '--'),
      ]))) : null,
      description ? h('div', {
        class: kind === 'leave' ? 'audit-confirm-plain' : 'audit-confirm-desc',
      }, description) : null,
      renderList(options.list),
      formNode,
    ]);
  };

  const runConfirm = () => {
    if (loading) return;
    if (kind === 'delete-input' && !isInputMatched()) return;
    loading = true;
    instance.update({ footer: renderFooter() });
    Promise.resolve(options.onConfirm?.()).then(() => {
      finish(true);
      instance.hide();
    })
      .catch((error) => {
        loading = false;
        instance.update({ footer: renderFooter() });
        rejectPromise(error);
      });
  };

  const runCancel = () => {
    if (loading) return;
    finish(false);
    options.onCancel?.();
    instance.hide();
  };

  const runDismiss = () => {
    if (loading) return;
    finish(false);
    instance.hide();
  };

  const renderFooter = () => {
    const matched = isInputMatched();
    return h('div', { class: 'audit-confirm-actions' }, [
      confirmText ? h(Button, {
        key: `confirm-${matched ? 'on' : 'off'}-${loading ? 'loading' : 'idle'}`,
        theme: confirmTheme,
        loading,
        disabled: kind === 'delete-input' && !matched,
        'data-testid': options.confirmTestId,
        onClick: runConfirm,
      }, () => confirmText) : null,
      cancelText ? h(Button, { onClick: runCancel }, () => cancelText) : null,
    ]);
  };

  const refreshDeleteInput = () => {
    instance.update({
      content: renderContent(),
      footer: renderFooter(),
    });
  };

  const instance = InfoBox({
    // 不用 type，彻底去掉 bkui 描边图标
    width: kind === 'leave' ? '400px' : 480,
    class: ['audit-confirm', kindClass, options.className].filter((item): item is string => Boolean(item)),
    title: renderTitle,
    content: renderContent,
    footer: renderFooter,
    headerAlign: 'center',
    contentAlign: kind === 'leave' ? 'center' : 'left',
    footerAlign: 'center',
    closeIcon: kind !== 'leave',
    onClose: runDismiss,
  });

  // InfoBox 单例复用遮罩节点，bkui 遮罩栈可能残留 opacity: 0
  nextTick(() => {
    setTimeout(() => {
      if (settled) return;
      const mask = document.querySelector<HTMLElement>('.bk-infobox.audit-confirm > .bk-modal-mask');
      if (mask) {
        mask.style.opacity = '';
      }
    });
  });

  return {
    hide: () => instance.hide(),
    promise,
  };
};

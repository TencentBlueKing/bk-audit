<!--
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
-->
<template>
  <bk-dialog
    v-model:is-show="isShow"
    class="whitelist-confirm-dialog"
    :esc-close="false"
    header-align="center"
    :quick-close="false"
    :title="t(confirmTitle)"
    width="480">
    <div class="confirm-body">
      <div class="desc-row">
        <span class="desc-label">{{ t('匹配范围') }}：</span>
        <match-scope-expression
          mode="text"
          :scope="scope" />
      </div>
      <div class="desc-row">
        <span class="desc-label">{{ t('加白类型') }}：</span>
        <span class="desc-text">{{ t(typeText) }}</span>
      </div>
      <div class="desc-row">
        <span class="desc-label">{{ t('有效期') }}：</span>
        <span class="desc-text">{{ validityText }}</span>
      </div>
      <div class="impact-box">
        <ul>
          <li
            v-for="item in impacts"
            :key="item">
            {{ t(item) }}
          </li>
        </ul>
      </div>
    </div>
    <template #footer>
      <bk-button
        data-testid="risk-whitelist-confirm"
        theme="primary"
        @click="handleConfirm">
        {{ t(confirmOkText) }}
      </bk-button>
      <bk-button
        class="dialog-cancel"
        @click="handleCancel">
        {{ t('取消') }}
      </bk-button>
    </template>
  </bk-dialog>
</template>
<script setup lang="ts">
  import { computed, ref } from 'vue';
  import { useI18n } from 'vue-i18n';

  import type { MatchScope, ValidityMode, WhitelistType } from '@model/risk-whitelist/whitelist';

  import useWhitelistRoleText, {
    getWhitelistAdventureAdminImpact,
    getWhitelistEffectImpact,
    getWhitelistRiskCloseImpact,
  } from '@hooks/use-whitelist-role-text';

  import MatchScopeExpression from '@components/risk-whitelist/match-scope-expression.vue';
  import {
    durationLabel,
    hasStrategyOnlyGroup,
    WHITELIST_TYPE_TEXT,
  } from '@components/risk-whitelist/constants';

  interface OpenOptions {
    scope: MatchScope;
    whitelistType: WhitelistType;
    validityMode?: ValidityMode;
    customDays?: number;
    source?: 'menu' | 'risk';
    expireAt?: string;
    /** 风险所属 / 规则所属场景；用于场景域管理员判权 */
    sceneId?: string | number | null;
    /** 菜单编辑：标题改为「确认修改白名单」，确认按钮为「确定」 */
    mode?: 'create' | 'edit';
  }

  const { t } = useI18n();
  const activeSceneId = ref<string | number | null>(null);
  const roleText = useWhitelistRoleText(activeSceneId);
  const { isDirectActivate, whenAutoApproveReady } = roleText;
  const isShow = ref(false);
  const scope = ref<MatchScope>({ groups: [] });
  const whitelistType = ref<WhitelistType>('false_positive');
  const validityMode = ref<ValidityMode>('permanent');
  const customDays = ref(1);
  const source = ref<'menu' | 'risk'>('menu');
  const expireAt = ref<string | null>(null);
  const mode = ref<'create' | 'edit'>('create');
  let resolver: ((value: boolean) => void) | null = null;

  const typeText = computed(() => WHITELIST_TYPE_TEXT[whitelistType.value]);
  const confirmTitle = computed(() => (
    mode.value === 'edit' ? '确认修改白名单？' : roleText.text.value.confirmTitle
  ));
  const confirmOkText = computed(() => (
    mode.value === 'edit' ? '确定' : roleText.text.value.confirmOk
  ));
  const validityText = computed(() => {
    if (expireAt.value !== null) return expireAt.value || '--';
    return validityMode.value === 'permanent'
      ? t('永久生效')
      : durationLabel(validityMode.value, customDays.value);
  });

  const impacts = computed(() => {
    const lines: string[] = [];
    const type = whitelistType.value;
    const direct = isDirectActivate.value;
    // 场景管理员从风险单冒险加白：确认后立即关单并生效（合并一条，对齐验收文案）
    if (source.value === 'risk' && direct && type === 'risk_acceptance') {
      lines.push(getWhitelistAdventureAdminImpact());
    } else {
      if (source.value === 'risk') {
        const closeImpact = getWhitelistRiskCloseImpact(type, direct);
        if (closeImpact) lines.push(closeImpact);
      }
      lines.push(getWhitelistEffectImpact(type, direct));
    }
    if (type === 'false_positive') {
      lines.push('误报加白用于检测不准的情况，命中后不再作为风险处理。');
    }
    if (type === 'risk_acceptance') {
      lines.push('冒险加白表示风险真实存在，可能带来安全风险。因冒险加白导致重大安全事故的，申请人需承担主要责任，请谨慎操作。');
    }
    if (hasStrategyOnlyGroup(scope.value)) {
      lines.push('当前匹配范围仅锁定策略，将抑制该策略下全部对象的后续风险，请确认范围是否过宽。');
    }
    return lines;
  });

  const open = async (options: OpenOptions) => {
    scope.value = options.scope;
    whitelistType.value = options.whitelistType;
    validityMode.value = options.validityMode || 'permanent';
    customDays.value = options.customDays || 1;
    source.value = options.source || 'menu';
    expireAt.value = options.expireAt === undefined ? null : options.expireAt;
    activeSceneId.value = options.sceneId ?? null;
    mode.value = options.mode || 'create';
    // 等预检 can_auto_approve 回来再展示，避免「立即生效 / 审批后生效」误判
    await whenAutoApproveReady();
    isShow.value = true;
    return new Promise<boolean>((resolve) => {
      resolver = resolve;
    });
  };

  const finish = (confirmed: boolean) => {
    isShow.value = false;
    resolver?.(confirmed);
    resolver = null;
  };

  const handleConfirm = () => finish(true);
  const handleCancel = () => finish(false);

  defineExpose({ open });
</script>
<style lang="postcss" scoped>
  .confirm-body {
    text-align: left;
  }

  .desc-row {
    display: flex;
    gap: var(--bk-theme-space-12);
    min-width: 0;
    margin-bottom: var(--bk-theme-space-8);
    font-size: var(--bk-theme-font-size-base);
    line-height: var(--bk-theme-line-height-base);
  }

  .desc-label {
    width: 84px;
    flex-shrink: 0;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
    text-align: right;
  }

  .desc-row :deep(.match-scope-text),
  .desc-text {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    font-size: var(--bk-theme-font-size-sm);
    color: var(--bk-theme-text-strong);
  }
  .impact-box {
    padding: var(--bk-theme-space-8) var(--bk-theme-space-6);
    margin-top: var(--bk-theme-space-12);
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
    background: var(--bk-theme-surface-muted);
    border-radius: var(--bk-theme-control-radius);
  }

  .impact-box ul {
    padding: 0;
    margin: 0;
  }

  .impact-box li {
    margin-left: var(--bk-theme-space-16);
    list-style: disc;
  }
  .dialog-cancel { margin-left: var(--bk-theme-space-8); }
</style>

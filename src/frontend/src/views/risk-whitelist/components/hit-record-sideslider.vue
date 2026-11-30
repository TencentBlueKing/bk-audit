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
  <audit-sideslider
    v-model:isShow="isShow"
    quick-close
    :show-footer="false"
    show-header-slot
    :width="960">
    <template #header>
      <div class="hit-header">
        <span>{{ t('命中记录') }}</span>
        <span class="hit-split" />
        <span class="hit-code">{{ ruleCode }}</span>
      </div>
    </template>
    <div class="hit-body">
      <bk-search-select
        v-model="searchValue"
        class="hit-search"
        clearable
        :data="searchData"
        :placeholder="t('拦截动作、匹配范围、包含条件、关联风险单')"
        unique-select
        @update:model-value="handleSearch" />
      <tdesign-list
        ref="listRef"
        class="hit-list"
        :columns="columns"
        :data-source="dataSource"
        disable-url-sync
        :fit-viewport-height="false"
        :max-page-size="100"
        :persist-table-filters="false"
        row-key="id"
        table-max-height="calc(100vh - 200px)" />
    </div>
  </audit-sideslider>
  <event-detail-dialog ref="eventRef" />
</template>
<script setup lang="tsx">
  import { ref } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRouter } from 'vue-router';

  import RiskWhitelistService from '@service/risk-whitelist';

  import type { HitRecord } from '@model/risk-whitelist/whitelist';

  import MatchScopeExpression from '@components/risk-whitelist/match-scope-expression.vue';
  import { INTERCEPT_ACTION_TEXT } from '@components/risk-whitelist/constants';
  import ShowTooltipsText from '@components/show-tooltips-text/index.vue';
  import TdesignList from '@components/tdesign-list/index.vue';

  import { getSceneContextQuery } from '@/utils/assist/scene-system-params';

  import EventDetailDialog from './event-detail-dialog.vue';

  interface SearchKey {
    id: string;
    name: string;
    values?: Array<{ id: string; name: string }>;
  }

  const { t } = useI18n();
  const router = useRouter();
  const isShow = ref(false);
  const ruleId = ref<number | string>('');
  const ruleCode = ref('');
  const searchValue = ref<SearchKey[]>([]);
  const listRef = ref<InstanceType<typeof TdesignList>>();
  const eventRef = ref<InstanceType<typeof EventDetailDialog>>();

  const readUserRoles = (): string[] => {
    try {
      return JSON.parse(sessionStorage.getItem('userRole') || '[]') as string[];
    } catch {
      return [];
    }
  };

  /**
   * 与 execution-links 对齐：
   * - 场景管理员，或白名单当前处于具体场景上下文 → 场景风险详情 + 场景 query
   * - 其余（如平台管理员且非具体场景）→ 所有风险详情
   */
  const resolveHitRiskDetailHref = (riskId: string) => {
    const roles = readUserRoles();
    const isSceneAdmin = roles.includes('scene_admin');
    const sceneQuery = getSceneContextQuery();
    const inSceneContext = sceneQuery.scope_type === 'scene' && !!sceneQuery.scope_id;

    if (isSceneAdmin || inSceneContext) {
      return router.resolve({
        name: 'sceneRiskManageDetail',
        params: { riskId },
        query: sceneQuery,
      }).href;
    }

    return router.resolve({
      name: 'riskManageDetail',
      params: { riskId },
    }).href;
  };

  const searchData = [
    { id: 'action', name: t('拦截动作'), children: [
      { id: 'suppress_new', name: t('抑制新单产生') },
      { id: 'suppress_append', name: t('抑制追加事件') },
    ] },
    { id: 'match_scope', name: t('匹配范围') },
    { id: 'condition_keyword', name: t('包含条件') },
    { id: 'risk_id', name: t('关联风险单') },
  ];

  const columns = [
    { title: t('命中时间'), colKey: 'hit_time', width: 180 },
    {
      title: t('拦截动作'),
      colKey: 'action',
      width: 140,
      cell: (_: unknown, { row }: { row: HitRecord }) => t(INTERCEPT_ACTION_TEXT[row.action] || row.action),
    },
    {
      title: t('匹配范围'),
      colKey: 'match_scope',
      minWidth: 280,
      cell: (_: unknown, { row }: { row: HitRecord }) => (
        <div class="scope-cell">
          <MatchScopeExpression mode="tag" scope={row.match_scope} />
        </div>
      ),
    },
    {
      title: t('关联风险单'),
      colKey: 'risk_id',
      width: 200,
      cell: (_: unknown, { row }: { row: HitRecord }) => {
        if (row.action === 'suppress_new' || !row.risk_id) return '-';
        const riskUrl = resolveHitRiskDetailHref(String(row.risk_id));
        return (
          <span class="risk-cell">
            <ShowTooltipsText
              class="risk-text"
              data={String(row.risk_id)} />
            <a
              class="risk-link"
              href={riskUrl}
              target="_blank"
              rel="noopener noreferrer"
              v-bk-tooltips={{ content: t('打开风险详情'), delay: 80 }}>
              <audit-icon class="risk-link-icon" type="jump-link" />
            </a>
          </span>
        );
      },
    },
    {
      title: t('操作'),
      colKey: 'action_ops',
      width: 100,
      fixed: 'right',
      cell: (_: unknown, { row }: { row: HitRecord }) => (
        <bk-button text theme="primary" onClick={() => eventRef.value?.open(ruleId.value, row.id)}>
          {t('事件详情')}
        </bk-button>
      ),
    },
  ];

  const buildParams = (values: SearchKey[]) => {
    const params: Record<string, string> = {};
    values.forEach((item) => {
      const value = item.values?.map(child => child.id).filter(Boolean).join(',');
      if (value) params[item.id] = value;
    });
    return params;
  };

  const dataSource = (params: Record<string, any>) => RiskWhitelistService.fetchHitRecords({
    ...params,
    ...buildParams(searchValue.value),
    id: ruleId.value,
  });

  const handleSearch = () => {
    listRef.value?.fetchData(buildParams(searchValue.value), { resetSearch: true });
  };

  const open = (id: number | string, code: string) => {
    ruleId.value = id;
    ruleCode.value = code;
    searchValue.value = [];
    isShow.value = true;
  };

  defineExpose({ open });
</script>
<style lang="postcss" scoped>
  .hit-header {
    display: flex;
    gap: var(--bk-theme-space-8);
    align-items: center;
  }

  .hit-split {
    width: 1px;
    height: 14px;
    background: #979ba5;
  }

  .hit-code {
    color: #979ba5;
  }

  .hit-body {
    display: flex;
    flex-direction: column;
    height: 100%;
    min-height: 0;
    padding: var(--bk-theme-space-16) var(--bk-theme-space-24) var(--bk-theme-space-24);
    overflow: hidden;
    box-sizing: border-box;
  }

  .hit-search {
    display: block;
    flex-shrink: 0;
    width: 100%;
    margin-bottom: var(--bk-theme-space-16);
  }

  .hit-list {
    flex: 1 1 auto;
    min-height: 0;
  }

  :deep(td:has(.scope-cell)) {
    height: auto;
    padding: var(--bk-theme-space-8);
  }

  :deep(.scope-cell) {
    max-width: 100%;
    min-width: 0;
    overflow: hidden;
  }

  :deep(.risk-cell) {
    display: inline-flex;
    gap: var(--bk-theme-space-4);
    align-items: center;
    max-width: 100%;
  }

  :deep(.risk-text) {
    flex: 0 1 auto;
    min-width: 0;
    max-width: 100%;
    overflow: hidden;
    color: var(--bk-theme-text-strong);
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  :deep(.risk-link) {
    display: inline-flex;
    flex-shrink: 0;
    color: var(--bk-theme-color-brand-2);
  }

  :deep(.risk-link-icon) {
    flex-shrink: 0;
    visibility: hidden;
  }

  :deep(tr:hover .risk-link-icon) {
    visibility: visible;
  }
</style>

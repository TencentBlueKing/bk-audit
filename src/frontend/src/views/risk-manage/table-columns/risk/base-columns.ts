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
import type { ComputedRef, Ref } from 'vue';
import { h, resolveComponent, resolveDirective, withDirectives } from 'vue';

import type RiskManageModel from '@model/risk/risk';

import EditTag from '@components/edit-box/tag.vue';
import Tooltips from '@components/show-tooltips-text/index.vue';

import { resolveRiskStatusName, RISK_STATUS_TAG_MAP } from '@views/risk-manage/constants';
import RiskLevel from '@views/risk-manage/list/components/risk-level.vue';

import { findStrategyLabel, formatStrategyNameWithId } from '@utils/format-strategy-name';

export type RiskColumnTranslate = (key: string, ...args: any[]) => string;

export interface RiskColumnDeps {
  strategyTagMap: Ref<Record<string, string>>;
  strategyList:
    | Ref<Array<{ value: number | string; label: string }>>
    | ComputedRef<Array<{ value: number | string; label: string }>>;
  riskStatusCommon: Ref<Array<{ id: string; name: string }>>;
  sceneList: Ref<Array<{ scene_id: number; name: string }>>;
  handleToDetail: (row: RiskManageModel, needToRiskContent?: boolean) => void;
}

const createTextColumn = (title: string, colKey: string, minWidth = 320) => ({
  title,
  colKey,
  minWidth,
  ellipsis: true,
  cell: (_h: any, { row }: { row: RiskManageModel }) => h(Tooltips, { data: (row as any)[colKey] }),
});

export const createRiskIdColumn = (routeName: string, t: RiskColumnTranslate) => ({
  title: t('风险ID'),
  colKey: 'risk_id',
  width: 200,
  minWidth: 180,
  fixed: 'left',
  ellipsis: true,
  cell: (_h: any, { row }: { row: RiskManageModel }) => {
    const RouterLink = resolveComponent('router-link');
    const to = {
      name: routeName,
      params: { riskId: row.risk_id },
    };
    return h(RouterLink as any, { to }, () => [
      h(Tooltips, { data: row.risk_id }),
    ]);
  },
});

export const createBaseRiskColumns = (deps: RiskColumnDeps, t: RiskColumnTranslate) => {
  const statusToMap = RISK_STATUS_TAG_MAP;
  const { strategyTagMap, strategyList, riskStatusCommon, sceneList, handleToDetail } = deps;

  return [
    // 多选列
    {
      type: 'multiple',
      colKey: 'row-select',
      width: 80,
      fixed: 'left',
    },
    createTextColumn(t('风险标题'), 'title'),
    createTextColumn(t('风险描述'), 'event_content'),
    {
      title: t('所属场景'),
      colKey: 'scene_id',
      width: 140,
      ellipsis: true,
      cell: (_h: any, { row }: { row: RiskManageModel }) => {
        const scene = sceneList.value.find((item: any) => (
          String(item.scene_id ?? item.id) === String(row.scene_id)
        ));
        const sceneName = scene?.name;
        if (!row.scene_id) {
          return h('span', '--');
        }
        return h('span', sceneName ? `${sceneName}(${row.scene_id})` : String(row.scene_id));
      },
    },
    {
      title: t('风险等级'),
      colKey: 'risk_level',
      width: 120,
      sortType: 'all',
      sorter: true,
      cell: (_h: any, { row }: { row: RiskManageModel }) => h(RiskLevel, {
        data: row,
      }),
    },
    {
      title: t('风险标签'),
      colKey: 'tags',
      width: 180,
      minWidth: 160,
      cell: (_h: any, { row }: { row: RiskManageModel }) => {
        const tags = (row.tags || []).map((item: string) => strategyTagMap.value[item] || item);
        // 多标签时固定展示 1 个 +N，避免小屏宽度不足时挤占相邻列的 +N
        return h(EditTag, {
          data: tags,
          key: row.risk_id,
          max: tags.length > 1 ? 1 : 0,
        });
      },
    },
    {
      title: t('责任人'),
      colKey: 'operator',
      width: 160,
      cell: (_h: any, { row }: { row: RiskManageModel }) => h(EditTag, { data: row.operator, isUser: true }),
    },
    {
      title: t('处理状态'),
      colKey: 'status',
      width: 150,
      cell: (_h: any, { row }: { row: RiskManageModel }) => {
        const BkTag = resolveComponent('bk-tag');
        const BkButton = resolveComponent('bk-button');
        const AuditIcon = resolveComponent('audit-icon');
        const config = statusToMap[row.status] || {};
        const name = resolveRiskStatusName(row.status, riskStatusCommon.value) || '--';

        if (row.status === 'stand_by') {
          return h('span', { class: 'risk-status-creating' }, [
            h(AuditIcon as any, { type: 'loading' }),
            t('风险创建中'),
          ]);
        }

        const tagNode = h(BkTag as any, {
          theme: config.tag,
          class: 'risk-status-tag',
        }, () => [
          h('span', { class: 'risk-status-tag__body' }, [
            config.icon
              ? h(AuditIcon as any, {
                class: 'risk-status-tag__icon',
                type: config.icon,
                style: `color: ${config.color || ''}`,
              })
              : null,
            h(Tooltips, {
              class: 'risk-status-tag__text',
              data: name,
              maxWidth: 240,
            }),
          ]),
        ]);

        if (row.status === 'closed' && row.experiences > 0) {
          const bkTooltips = resolveDirective('bk-tooltips');
          return h('div', { class: 'risk-status-tag-wrap' }, [
            tagNode,
            h(BkButton as any, {
              text: true,
              theme: 'primary',
              onClick: () => handleToDetail(row, true),
            }, () => [
              bkTooltips
                ? withDirectives(
                  h(AuditIcon as any, {
                    type: 'report',
                    style: 'font-size: 14px;',
                  }),
                  [[bkTooltips, t('已填写"风险总结"')]],
                )
                : h(AuditIcon as any, {
                  type: 'report',
                  style: 'font-size: 14px;',
                }),
            ]),
          ]);
        }

        return tagNode;
      },
    },
    {
      title: t('当前处理人'),
      colKey: 'current_operator',
      width: 200,
      cell: (_h: any, { row }: { row: RiskManageModel }) => h(EditTag, { data: row.current_operator, isUser: true }),
    },
    {
      title: t('关注人'),
      colKey: 'notice_users',
      width: 200,
      cell: (_h: any, { row }: { row: RiskManageModel }) => h(EditTag, { data: row.notice_users, isUser: true }),
    },
    {
      title: t('风险命中策略(ID)'),
      colKey: 'strategy_id',
      width: 200,
      ellipsis: true,
      cell: (_h: any, { row }: { row: RiskManageModel }) => {
        if (!row.strategy_id && row.strategy_id !== 0) {
          return h('span', '--');
        }
        const RouterLink = resolveComponent('router-link');
        const to = {
          name: 'strategyList',
          query: { strategy_id: row.strategy_id, scope_id: row.scene_id, scope_type: 'scene' },
        };
        const strategyName = findStrategyLabel(strategyList.value, row.strategy_id);
        const displayText = formatStrategyNameWithId(strategyName, row.strategy_id);
        return h(RouterLink as any, { to, target: '_blank' }, () => [
          h('span', displayText),
        ]);
      },
    },
    {
      title: t('首次发现时间'),
      colKey: 'event_time',
      width: 168,
      minWidth: 168,
      sortType: 'all',
      sorter: true,
    },
    {
      title: t('最后一次处理时间'),
      colKey: 'last_operate_time',
      width: 160,
      sorter: true,
      cell: (_h: any, { row }: { row: RiskManageModel }) => row.last_operate_time || '--',
    },
    {
      title: t('事件调查报告'),
      colKey: 'has_report',
      width: 160,
      filter: {
        type: 'single',
        showConfirmAndReset: true,
        resetValue: undefined,
        list: [
          { label: t('已生成'), value: true },
          { label: t('未生成'), value: false },
        ],
      },
      cell: (_h: any, { row }: { row: RiskManageModel }) => {
        const BkTag = resolveComponent('bk-tag');
        return h(BkTag as any, null, () => [
          row.has_report ? t('已生成') : t('未生成'),
        ]);
      },
    },
    {
      title: t('风险标记'),
      colKey: 'risk_label',
      width: 110,
      cell: (_h: any, { row }: { row: RiskManageModel }) => h('span', {
        class: {
          misreport: row.risk_label === 'misreport',
          'risk-label-status': true,
        },
      }, row.risk_label === 'normal' ? t('正常') : t('误报')),
    },
  ];
};

const BKSEC_PUSH_STATUS_LABEL: Record<string, string> = {
  success: '推送成功',
  failed: '推送失败',
  not_pushed: '未推送',
};

/** 风险列表 BKSEC 工单列。默认不进可见列，由各菜单自行插入。 */
export const createBksecPushStatusColumn = (t: RiskColumnTranslate) => ({
  title: t('BKSEC工单'),
  colKey: 'bksec_push_status',
  width: 160,
  minWidth: 160,
  filter: {
    type: 'single',
    showConfirmAndReset: true,
    resetValue: undefined,
    list: [
      { label: t('未推送'), value: 'not_pushed' },
      { label: t('推送成功'), value: 'success' },
      { label: t('推送失败'), value: 'failed' },
    ],
  },
  cell: (_h: any, { row }: { row: RiskManageModel }) => {
    const text = BKSEC_PUSH_STATUS_LABEL[row.bksec_push_status];
    if (!text) return '--';
    const BkTag = resolveComponent('bk-tag');
    return h(BkTag as any, null, () => t(text));
  },
});

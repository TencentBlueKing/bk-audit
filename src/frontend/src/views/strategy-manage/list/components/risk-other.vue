<!--
  TencentBlueKing is pleased to support the open source community by making
  蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
-->
<template>
  <div class="risk-dispatch-rules">
    <template v-if="!detailLoading && displayRules.length">
      <div
        v-for="(rule, ruleIndex) in displayRulesWithTags"
        :key="ruleIndex"
        class="rule-item-card">
        <div class="rule-item-header">
          <span class="rule-name">{{ rule.name }}</span>
        </div>
        <div class="rule-item-content">
          <div
            v-if="!rule.isDefault"
            class="rule-field-row">
            <span class="rule-field-label">{{ t('命中条件') }}:</span>
            <div class="rule-field-value">
              <rule-condition-display
                :aggregate-list="aggregateList"
                :operator-map="operatorMap"
                :where="rule.where" />
            </div>
          </div>
          <div class="rule-field-row">
            <span class="rule-field-label">{{ t('分派场景空间') }}:</span>
            <span class="rule-field-value">
              {{ resolveSceneLabels(rule.sceneIds, sceneList) }}
            </span>
          </div>
          <div class="rule-field-row">
            <span class="rule-field-label">{{ t('风险单处理人') }}:</span>
            <div class="rule-field-value notice-group-tags">
              <template v-if="rule.processorTags.length">
                <bk-tag
                  v-for="item in rule.processorTags"
                  :key="`processor-${item.id}`"
                  class="notice-group-tag">
                  {{ item.name }}
                </bk-tag>
              </template>
              <span v-else>--</span>
            </div>
          </div>
          <div class="rule-field-row">
            <span class="rule-field-label">{{ t('关注人') }}:</span>
            <div class="rule-field-value notice-group-tags">
              <template v-if="rule.followerTags.length">
                <bk-tag
                  v-for="item in rule.followerTags"
                  :key="`follower-${item.id}`"
                  class="notice-group-tag">
                  {{ item.name }}
                </bk-tag>
              </template>
              <span v-else>--</span>
            </div>
          </div>
          <div class="rule-field-row">
            <span class="rule-field-label">{{ t('风险单分派方式') }}:</span>
            <span class="rule-field-value">
              {{ resolveDispatchModeLabel(rule.dispatchMode) }}
            </span>
          </div>
          <div
            v-if="rule.dispatchMode !== 'direct'"
            class="rule-field-row">
            <span class="rule-field-label">{{ t('确认人') }}:</span>
            <div class="rule-field-value notice-group-tags">
              <template v-if="rule.confirmerTags.length">
                <bk-tag
                  v-for="item in rule.confirmerTags"
                  :key="`confirmer-${item.id}`"
                  class="notice-group-tag">
                  {{ item.name }}
                </bk-tag>
              </template>
              <span v-else>--</span>
            </div>
          </div>
          <div class="rule-field-row">
            <span class="rule-field-label">{{ t('风险处理时限') }}:</span>
            <span class="rule-field-value">
              <span
                v-if="!rule.deadline.enabled"
                class="rule-disabled-tag">{{ t('未启用') }}</span>
              <template v-else>{{ rule.deadline.valueText }}</template>
            </span>
          </div>
          <template v-if="rule.deadline.enabled">
            <div class="rule-field-row">
              <span class="rule-field-label">{{ t('超时催单') }}:</span>
              <span class="rule-field-value">{{ rule.deadline.remindText }}</span>
            </div>
            <div class="rule-field-row">
              <span class="rule-field-label">{{ t('风险升级通知') }}:</span>
              <span class="rule-field-value">
                <span
                  v-if="!rule.deadline.upgradeEnabled"
                  class="rule-disabled-tag">{{ t('未启用') }}</span>
                <template v-else>{{ rule.upgradeText }}</template>
              </span>
            </div>
          </template>
        </div>
      </div>
    </template>
    <bk-exception
      v-else-if="!detailLoading"
      class="risk-dispatch-rules-empty"
      scene="part"
      type="empty">
      {{ t('暂无风险分派规则') }}
    </bk-exception>
  </div>
</template>
<script setup lang="ts">
  import { computed, onMounted, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  import NoticeGroupManageService from '@service/notice-group';
  import SceneManageService from '@service/scene-manage';
  import StrategyManageService from '@service/strategy-manage';

  import CommonDataModel from '@model/strategy/common-data';
  import type StrategyModel from '@model/strategy/strategy';

  import useRequest from '@hooks/use-request';

  import RuleConditionDisplay from './rule-condition-display.vue';
  import { useStrategyDetailDispatchRules } from './use-strategy-detail-dispatch-rules';
  import { resolveNoticeGroupTags } from './use-strategy-detail-rules';

  interface Props {
    data: StrategyModel,
    userGroupList: Array<{ id: number; name: string }>,
    detailLoading?: boolean,
  }

  const props = defineProps<Props>();
  const { t } = useI18n();

  const strategyData = computed(() => props.data);
  const {
    displayRules,
    resolveSceneLabels,
    resolveDispatchModeLabel,
  } = useStrategyDetailDispatchRules(strategyData);

  const {
    data: sceneList,
    run: fetchSceneList,
  } = useRequest(SceneManageService.fetchSceneAll, {
    defaultValue: [],
    defaultParams: { status: 'enabled' },
    manual: true,
  });

  const {
    data: commonData,
    run: fetchStrategyCommon,
  } = useRequest(StrategyManageService.fetchStrategyCommon, {
    defaultValue: new CommonDataModel(),
    manual: true,
  });

  const operatorMap = computed(() => (
    commonData.value.rule_audit_condition_operator || []
  ).reduce((res, item) => {
    res[item.value] = item.label;
    return res;
  }, {} as Record<string, string>));

  const aggregateList = computed(() => commonData.value.rule_audit_aggregate_type || []);

  const noticeGroupNameMap = ref<Record<string, string>>({});

  const loadNoticeGroupNames = async () => {
    const sceneIds = new Set<string>();
    displayRules.value.forEach((rule) => {
      rule.sceneIds.forEach(id => sceneIds.add(String(id)));
    });

    const map: Record<string, string> = {};
    props.userGroupList.forEach((item) => {
      map[String(item.id)] = item.name;
    });

    await Promise.all([...sceneIds].map(async (sceneId) => {
      const list = await NoticeGroupManageService.fetchGroupSelectList({ scene_id: sceneId });
      (list || []).forEach((item) => {
        map[String(item.id)] = item.name;
      });
    }));

    noticeGroupNameMap.value = map;
  };

  const displayRulesWithTags = computed(() => displayRules.value.map((rule) => {
    const upgradeNames = resolveNoticeGroupTags(rule.deadline.upgradeGroupIds, noticeGroupNameMap.value)
      .map(item => item.name)
      .join('、');
    return {
      ...rule,
      processorTags: resolveNoticeGroupTags(rule.processors, noticeGroupNameMap.value),
      followerTags: resolveNoticeGroupTags(rule.followers, noticeGroupNameMap.value),
      confirmerTags: resolveNoticeGroupTags(rule.confirmers, noticeGroupNameMap.value),
      upgradeText: `${rule.deadline.upgradeLead}「${upgradeNames || '--'}」`,
    };
  }));

  watch(displayRules, loadNoticeGroupNames, { immediate: true, deep: true });

  onMounted(() => {
    fetchSceneList();
    fetchStrategyCommon();
  });
</script>
<style scoped lang="postcss">
.risk-dispatch-rules {
  padding-top: var(--bk-theme-space-24);
  background: var(--bk-theme-surface-default);

  .rule-item-card {
    margin-bottom: var(--bk-theme-space-12);
    overflow: hidden;
    background: var(--bk-theme-surface-default);
    border: 1px solid var(--bk-theme-border-default);
    border-radius: var(--bk-theme-tag-radius);

    &:last-child {
      margin-bottom: 0;
    }
  }

  .rule-item-header {
    display: flex;
    align-items: center;
    height: 40px;
    padding: 0 var(--bk-theme-space-16);
    background: var(--bk-theme-surface-muted);
    border-bottom: 1px solid var(--bk-theme-border-default);
  }

  .rule-name {
    font-size: 14px;
    font-weight: 600;
    line-height: 22px;
    color: var(--bk-theme-text-strong);
  }

  .rule-item-content {padding: var(--bk-theme-space-16) var(--bk-theme-space-24) var(--bk-theme-space-16);
    background: var(--bk-theme-surface-default);
  }

  .rule-field-row {
    display: flex;
    margin-bottom: var(--bk-theme-space-16);
    line-height: 22px;

    &:last-child {
      margin-bottom: 0;
    }
  }

  .rule-field-label {
    flex: 0 0 100px;
    min-width: 100px;
    color: var(--bk-theme-text-weak);
    text-align: right;
  }

  .rule-field-value {
    flex: 1;
    padding-left: var(--bk-theme-space-12);
    color: var(--bk-theme-text-default);
    word-break: break-all;
  }

  .notice-group-tags {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
  }

  .notice-group-tag {
    margin: 0 var(--bk-theme-space-4) var(--bk-theme-space-4) 0;
  }

  .rule-disabled-tag {
    display: inline-flex;
    align-items: center;
    height: 22px;
    padding: 0 var(--bk-theme-space-8);
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
    background: var(--bk-theme-surface-soft);
    border-radius: var(--bk-theme-tag-radius);
  }

  .risk-dispatch-rules-empty {
    display: flex;
    min-height: 320px;
    align-items: center;
    justify-content: center;
  }
}
</style>

<!--
  TencentBlueKing is pleased to support the open source community by making
  蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
-->
<template>
  <div class="assign-rule-fields">
    <div class="form-section">
      <div class="form-label is-required">
        {{ t('分派场景空间') }}
      </div>
      <bk-select
        v-model="selectedSceneId"
        filterable
        :placeholder="t('请选择')">
        <bk-option
          v-for="item in sceneOptions"
          :key="item.id"
          :label="item.name"
          :value="item.id" />
      </bk-select>
    </div>

    <div class="form-section form-section-row">
      <div class="form-section-col">
        <div class="form-label is-required">
          {{ t('风险单处理人') }}
        </div>
        <notice-group-select
          v-model="localValue.processors"
          :check-result-map="checkResultMap"
          :disabled="!selectedSceneId"
          :group-list="personnelGroupList"
          :name-list="groupList"
          :loading="isPersonnelGroupLoading"
          :scene-id="selectedSceneId"
          @refresh="refreshGroupList" />
      </div>
      <div class="form-section-col">
        <div class="form-label">
          {{ t('关注人') }}
        </div>
        <notice-group-select
          v-model="localValue.notice_users"
          :check-result-map="checkResultMap"
          :disabled="!selectedSceneId"
          :group-list="personnelGroupList"
          :name-list="groupList"
          :loading="isPersonnelGroupLoading"
          :scene-id="selectedSceneId"
          @refresh="refreshGroupList" />
      </div>
    </div>

    <div class="form-section">
      <div class="form-label">
        {{ t('风险单分派方式') }}
      </div>
      <bk-radio-group v-model="localValue.assign_mode">
        <bk-radio label="confirm">
          {{ t('确认后分派') }}
        </bk-radio>
        <bk-radio label="direct">
          {{ t('直接分派') }}
        </bk-radio>
      </bk-radio-group>
    </div>

    <div
      v-if="localValue.assign_mode === 'confirm'"
      class="form-section">
      <div class="form-label is-required">
        {{ t('确认人') }}
      </div>
      <notice-group-select
        v-model="localValue.confirmers"
        :check-result-map="checkResultMap"
        :disabled="!selectedSceneId"
        :group-list="personnelGroupList"
        :name-list="groupList"
        :loading="isPersonnelGroupLoading"
        :scene-id="selectedSceneId"
        @refresh="refreshGroupList" />
    </div>

    <!-- 全局策略：处理时限挂在分派规则；场景配置仍在发现规则第二步 -->
    <div class="form-section">
      <risk-deadline
        ref="deadlineRef"
        v-model="deadlineValue"
        :check-result-map="checkResultMap"
        :group-disabled="!selectedSceneId"
        :group-list="groupList"
        :loading="isGroupLoading"
        :scene-id="selectedSceneId"
        :cite-scene-id="citeSceneId"
        :cite-basic-event-fields="citeBasicEventFields"
        :cite-other-event-fields="citeOtherEventFields"
        :cite-risk-fields="citeRiskFields"
        :event-fields="eventFields"
        :strategy-id="strategyId"
        :upgrade-group-name="upgradeGroupName"
        :variable-groups="variableGroups"
        @refresh="refreshGroupList" />
    </div>
  </div>
</template>
<script setup lang="ts">
  import { computed, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  import IamManageService from '@service/iam-manage';
  import NoticeManageService from '@service/notice-group';

  import useRequest from '@/hooks/use-request';

  import type { NoticeTemplateMap } from '@/components/notification-template/catalog';

  import type { NoticeCiteField } from '@/components/notification-template/cite-fields';
  import type { VariableGroup } from '../../step-bksec/variable-groups';
  import RiskDeadline from '../../step-risk-rules/risk-deadline/index.vue';
  import NoticeGroupSelect from './notice-group-select.vue';

  interface AssignDeadline {
    deadlineEnabled: boolean;
    deadlineValue: string | number;
    deadlineUnit: string;
    remindInterval: string | number;
    remindUnit: string;
    remindCount: string | number;
    remindUnlimited: boolean;
    upgradeEnabled: boolean;
    upgradeDelay: string | number;
    upgradeUnit: string;
    upgradeGroupIds: Array<string | number>;
    templateMode?: 'default' | 'custom';
    noticeTemplates?: NoticeTemplateMap;
  }

  interface RuleFields {
    scene_ids: Array<string | number>;
    processors: Array<string | number>;
    notice_users: Array<string | number>;
    assign_mode: 'confirm' | 'direct';
    confirmers: Array<string | number>;
    deadline?: AssignDeadline;
  }

  interface Props {
    modelValue: RuleFields;
    sceneOptions: Array<{ id: string | number; name: string }>;
    variableGroups?: VariableGroup[];
    citeRiskFields?: NoticeCiteField[];
    citeBasicEventFields?: NoticeCiteField[];
    citeOtherEventFields?: NoticeCiteField[];
    strategyId?: string | number;
    citeSceneId?: string | number;
    eventFields?: string[];
  }

  interface Emits {
    (e: 'update:modelValue', value: RuleFields): void;
  }

  const deadlineRef = ref<{
    confirmIfTemplateDirty: () => Promise<boolean>;
    validateUpgradeGroup: () => boolean;
    validateDeadlineNumbers: () => boolean;
  } | null>(null);

  const validateUpgradeGroup = () => deadlineRef.value?.validateUpgradeGroup() ?? true;
  const validateDeadlineNumbers = () => deadlineRef.value?.validateDeadlineNumbers() ?? true;
  const hasInvalidPersonnelGroup = () => {
    const personnelIds = new Set((personnelGroupList.value || []).map(item => String(item.id)));
    const allGroupIds = new Set((groupList.value || []).map(item => String(item.id)));
    if (!personnelIds.size || !allGroupIds.size) {
      return false;
    }
    const selected = [
      ...(props.modelValue.processors || []),
      ...(props.modelValue.notice_users || []),
      ...(props.modelValue.confirmers || []),
    ];
    return selected.some(id => id !== '' && id !== null && id !== undefined
      && allGroupIds.has(String(id))
      && !personnelIds.has(String(id)));
  };

  const confirmIfTemplateDirty = async () => {
    if (!deadlineRef.value?.confirmIfTemplateDirty) {
      return true;
    }
    return deadlineRef.value.confirmIfTemplateDirty();
  };

  defineExpose({
    confirmIfTemplateDirty,
    validateUpgradeGroup,
    validateDeadlineNumbers,
    hasInvalidPersonnelGroup,
  });

  const emptyDeadline = (): AssignDeadline => ({
    deadlineEnabled: false,
    deadlineValue: 7,
    deadlineUnit: 'day',
    remindInterval: 1,
    remindUnit: 'day',
    remindCount: 7,
    remindUnlimited: false,
    upgradeEnabled: false,
    upgradeDelay: 14,
    upgradeUnit: 'day',
    upgradeGroupIds: [],
    templateMode: 'default',
  });

  const props = withDefaults(defineProps<Props>(), {
    variableGroups: () => [],
    citeRiskFields: () => [],
    citeBasicEventFields: () => [],
    citeOtherEventFields: () => [],
    strategyId: '',
    citeSceneId: '',
    eventFields: () => [],
  });
  const emits = defineEmits<Emits>();
  const { t } = useI18n();

  const localValue = computed({
    get: () => props.modelValue,
    set: value => emits('update:modelValue', value),
  });

  const deadlineValue = computed({
    get: () => props.modelValue.deadline ?? emptyDeadline(),
    set: (deadline: AssignDeadline) => {
      emits('update:modelValue', {
        ...props.modelValue,
        deadline,
      });
    },
  });

  const upgradeGroupName = computed(() => {
    const ids = deadlineValue.value.upgradeGroupIds ?? [];
    if (!ids.length) return '';
    return ids
      .map(id => groupList.value.find((item: { id: string | number }) => String(item.id) === String(id))?.name)
      .filter(Boolean)
      .join('、');
  });

  const selectedSceneId = computed({
    get: () => props.modelValue.scene_ids?.[0] ?? '',
    set: (val: string | number | '') => {
      emits('update:modelValue', {
        ...props.modelValue,
        scene_ids: val === '' || val === null || val === undefined ? [] : [val],
      });
    },
  });

  const checkResultMap = ref<Record<string, boolean>>({});

  const {
    loading: isGroupLoading,
    data: groupList,
    run: fetchGroupList,
  } = useRequest(NoticeManageService.fetchGroupSelectList, {
    defaultValue: [],
  });

  const {
    loading: isPersonnelGroupLoading,
    data: personnelGroupList,
    run: fetchPersonnelGroupList,
  } = useRequest(NoticeManageService.fetchGroupSelectList, {
    defaultValue: [],
  });

  const {
    run: fetchPermissionCheck,
  } = useRequest(IamManageService.check, {
    defaultValue: {},
    onSuccess: (data) => {
      checkResultMap.value = data || {};
    },
  });

  const hasSceneId = (sceneId: unknown): sceneId is string | number => (
    sceneId !== '' && sceneId !== null && sceneId !== undefined
  );

  const loadSceneRelatedData = (sceneId: string | number | '') => {
    if (!hasSceneId(sceneId)) {
      groupList.value = [];
      personnelGroupList.value = [];
      checkResultMap.value = {};
      return;
    }
    fetchGroupList({ scene_id: sceneId });
    fetchPersonnelGroupList({ scene_id: sceneId, exclude_email_only: true });
    fetchPermissionCheck({
      action_ids: 'list_notice_group_v2,create_notice_group_v2',
      resources: sceneId,
    });
  };

  const refreshGroupList = () => {
    if (!selectedSceneId.value) return;
    groupList.value = [];
    personnelGroupList.value = [];
    fetchGroupList({ scene_id: selectedSceneId.value });
    fetchPersonnelGroupList({ scene_id: selectedSceneId.value, exclude_email_only: true });
  };

  const clearSceneDependentFields = () => {
    const deadline = {
      ...(props.modelValue.deadline ?? emptyDeadline()),
      upgradeGroupIds: [] as Array<string | number>,
    };
    emits('update:modelValue', {
      ...props.modelValue,
      processors: [],
      notice_users: [],
      confirmers: [],
      deadline,
    });
  };

  watch(
    () => props.modelValue.scene_ids?.[0],
    (sceneId, prevSceneId) => {
      if (!hasSceneId(sceneId)) {
        groupList.value = [];
        personnelGroupList.value = [];
        checkResultMap.value = {};
        // 用户清空场景时，通知组一并清空；编辑回填（prev 为空）不能清
        if (hasSceneId(prevSceneId)) {
          clearSceneDependentFields();
        }
        return;
      }
      loadSceneRelatedData(sceneId);
      // 首次从空回填到有场景，不算用户切换
      if (!hasSceneId(prevSceneId)) {
        return;
      }
      if (`${sceneId}` !== `${prevSceneId}`) {
        clearSceneDependentFields();
      }
    },
    { immediate: true },
  );
</script>
<style lang="postcss" scoped>
.assign-rule-fields {
  .form-section {
    margin-bottom: var(--bk-theme-space-16);

    &:last-child {
      margin-bottom: 0;
    }
  }

  .form-section-row {
    display: flex;
    gap: var(--bk-theme-space-16);
  }

  .form-section-col {
    flex: 1;
    min-width: 0;
  }

  .form-label {
    margin-bottom: var(--bk-theme-space-8);
    font-size: 12px;
    color: var(--bk-theme-text-default);

    &.is-required::after {
      display: inline-block;
      width: 8px;
      color: var(--bk-theme-color-danger-2);
      text-align: center;
      content: '*';
    }
  }
}
</style>

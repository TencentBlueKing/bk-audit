<!--
  TencentBlueKing is pleased to support the open source community by making
  蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
-->
<template>
  <smart-action
    class="create-strategy-page assign-rules-page bk-theme-form--inline"
    :offset-target="getSmartActionOffsetTarget">
    <div class="create-strategy-main">
      <div class="assign-rules-card bk-theme-card bk-theme-card--flush">
        <div class="assign-rules-header">
          <div class="assign-rules-title-row">
            <span class="assign-rules-title">{{ t('风险分派规则') }}</span>
          </div>
          <p class="assign-rules-tip">
            {{ t('分派规则按从上到下的顺序匹配，首条命中后停止；未命中任何分派规则时，将执行默认分派规则。') }}
          </p>
          <bk-button
            class="add-assign-rule-btn"
            @click="handleAddRule">
            <audit-icon
              class="add-icon"
              type="add" />
            {{ t('添加分派规则') }}
          </bk-button>
        </div>

        <div class="assign-rule-list">
          <vuedraggable
            class="assign-rule-draggable"
            ghost-class="assign-rule-item-ghost"
            handle=".rule-drag-handle"
            item-key="id"
            :list="assignRules">
            <template #item="{ element: rule, index }">
              <div
                class="assign-rule-item"
                :class="{ 'is-collapsed': rule.collapsed }">
                <div
                  class="assign-rule-item-header"
                  @click="() => toggleCollapse(index)">
                  <span
                    class="rule-drag-handle"
                    v-bk-tooltips="t('拖拽排序')"
                    @click.stop>
                    <audit-icon type="move" />
                  </span>
                  <audit-icon
                    class="collapse-icon"
                    :class="{ 'is-collapsed': rule.collapsed }"
                    type="angle-line-down" />
                  <template v-if="rule.editingName">
                    <input
                      v-model="rule.name"
                      class="rule-name-input"
                      type="text"
                      @blur="() => stopEditName(index)"
                      @click.stop
                      @keydown.enter="() => stopEditName(index)">
                  </template>
                  <template v-else>
                    <div class="rule-name-wrap">
                      <span class="rule-name">{{ rule.name }}</span>
                      <audit-icon
                        class="rule-name-edit-icon"
                        type="edit-fill"
                        @click.stop="() => startEditName(index)" />
                    </div>
                  </template>
                  <div
                    class="header-actions"
                    @click.stop>
                    <audit-icon
                      v-bk-tooltips="t('复制')"
                      class="action-icon"
                      type="copy"
                      @click="() => handleCloneRule(index)" />
                    <audit-popconfirm
                      :cancel-text="t('取消')"
                      :confirm-handler="() => handleDeleteRule(index)"
                      :confirm-text="t('删除')"
                      :content="t('确认删除「{name}」？删除后不可恢复。', { name: rule.name })"
                      placement="bottom-end"
                      :title="t('确认删除该规则？')">
                      <audit-icon
                        v-bk-tooltips="t('删除')"
                        class="action-icon action-delete"
                        type="delete" />
                    </audit-popconfirm>
                  </div>
                </div>

                <div
                  v-show="!rule.collapsed"
                  class="assign-rule-item-content">
                  <div class="form-section">
                    <div class="form-label is-required">
                      <span
                        v-bk-tooltips="{
                          content: t('命中条件的风险记录将分派至指定场景'),
                          placement: 'top-start',
                        }"
                        class="form-label-tip">
                        {{ t('命中条件') }}
                      </span>
                    </div>
                    <bk-form
                      class="assign-hit-condition-form"
                      form-type="vertical"
                      :model="getAssignFormModel(rule)">
                      <rules-component
                        :ref="(el: unknown) => setWhereRef(el, index)"
                        :aggregate-list="aggregateList"
                        :config-type="configType"
                        :expected-result="expectedResult"
                        :table-fields="assignTableFields"
                        :table-fields-loading="schemaFieldsLoading"
                        @update-where="(where) => handleUpdateWhere(index, where)" />
                    </bk-form>
                  </div>
                  <assign-rule-fields
                    :ref="(el: unknown) => setAssignFieldsRef(el, index)"
                    :model-value="rule"
                    :scene-options="sceneOptions"
                    :cite-basic-event-fields="citeBasicEventFields"
                    :cite-other-event-fields="citeOtherEventFields"
                    :cite-risk-fields="citeRiskFields"
                    :event-fields="citeEventFieldNames"
                    :cite-scene-id="sceneIdForCite"
                    :strategy-id="strategyIdForCiteFields"
                    :variable-groups="deadlineVariableGroups"
                    @update:model-value="(val) => { assignRules[index] = { ...assignRules[index], ...val }; }" />
                </div>
              </div>
            </template>
          </vuedraggable>

          <!-- 默认分派规则 -->
          <div
            class="assign-rule-item default-rule"
            :class="{ 'is-collapsed': defaultRule.collapsed, 'has-assign-rules': assignRules.length }">
            <div
              class="assign-rule-item-header"
              @click="toggleDefaultCollapse">
              <audit-icon
                class="collapse-icon"
                :class="{ 'is-collapsed': defaultRule.collapsed }"
                type="angle-line-down" />
              <span class="rule-name">{{ t('默认分派规则') }}</span>
            </div>
            <div
              v-show="!defaultRule.collapsed"
              class="assign-rule-item-content">
              <assign-rule-fields
                ref="defaultAssignFieldsRef"
                v-model="defaultRule"
                :scene-options="sceneOptions"
                :cite-basic-event-fields="citeBasicEventFields"
                :cite-other-event-fields="citeOtherEventFields"
                :cite-risk-fields="citeRiskFields"
                :event-fields="citeEventFieldNames"
                :cite-scene-id="sceneIdForCite"
                :strategy-id="strategyIdForCiteFields"
                :variable-groups="deadlineVariableGroups" />
            </div>
          </div>
        </div>
      </div>
    </div>

    <template #action>
      <bk-button @click="handlePrevious">
        {{ t('上一步') }}
      </bk-button>
      <bk-button
       
        theme="primary"
        @click="submit" style="margin-left: var(--bk-theme-space-8)">
        {{ t('提交') }}
      </bk-button>
      <bk-button
        v-if="showSaveDraftButton"
       
        @click="handleSaveDraft" style="margin-left: var(--bk-theme-space-8)">
        {{ t('保存草稿') }}
      </bk-button>
      <bk-button
       
        @click="handleCancel" style="margin-left: var(--bk-theme-space-8)">
        {{ t('取消') }}
      </bk-button>
    </template>
  </smart-action>
</template>
<script setup lang="ts">
  import { computed, inject, nextTick, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRoute, useRouter } from 'vue-router';
  import Vuedraggable from 'vuedraggable';

  import LinkDataManageService from '@service/link-data-manage';
  import NotificationService from '@service/notification';
  import SceneManageService from '@service/scene-manage';
  import StrategyManageService from '@service/strategy-manage';

  import CommonDataModel from '@model/strategy/common-data';
  import DatabaseTableFieldModel from '@model/strategy/database-table-field';
  import StrategyFieldEvent from '@model/strategy/strategy-field-event';
  import StrategyModel from '@model/strategy/strategy';

  import AssignRuleFields from './components/assign-rule-fields.vue';
  import RulesComponent from '../step1/components/customize/components/rules/index.vue';
  import type { VariableGroup, VariableItem } from '../step-bksec/variable-groups';

  import {
    getStrategyRouteNames,
    isStrategyCloneRoute,
    isStrategyEditRoute,
  } from '../../../utils/strategy-routes';
  import type { NoticeTemplateMap } from '@/components/notification-template/catalog';
  import {
    collectEventFieldNames,
    toNoticeCiteFields,
    toSelectCiteFields,
  } from '@/components/notification-template/cite-fields';
  import { collectNoticeVariableTokens } from '@/components/notification-template/cite-variables';
  import useMessage from '@/hooks/use-message';
  import useRequest from '@/hooks/use-request';

  import { fromDeadlineAndTemplate } from '../../utils/deadline-protocol';
  import {
    type AssignWhere,
    createEmptyAssignWhere,
    enrichAssignWhereFields,
    hasValidAssignCondition,
    isEmptyDispatchConditions,
    toAssignWhere,
    pickNoticeGroupIds,
    toNoticeGroupIds,
  } from '../../utils/strategy-protocol';
  import { STRATEGY_SHOW_SAVE_DRAFT_KEY } from '../../composables/use-strategy-config-lock';

  import { isCustomTemplate, validateRiskHandleTemplates } from '../step-risk-rules/risk-deadline/validate-template';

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

  interface AssignRuleItem {
    id: number;
    rule_id?: number;
    name: string;
    collapsed: boolean;
    editingName: boolean;
    conditions: AssignWhere;
    scene_ids: Array<string | number>;
    processors: Array<string | number>;
    notice_users: Array<string | number>;
    assign_mode: 'confirm' | 'direct';
    confirmers: Array<string | number>;
    deadline: AssignDeadline;
  }

  const createEmptyAssignDeadline = (): AssignDeadline => ({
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

  interface IFormData {
    assign_rules: AssignRuleItem[];
    default_assign_rule: Omit<AssignRuleItem, 'id' | 'name' | 'conditions' | 'editingName'>;
    processor_groups: Array<any>;
    notice_groups: Array<any>;
  }

  interface Emits {
    (e: 'previousStep', step: number, params: IFormData): void;
    (e: 'nextStep', step: number, params: IFormData): void;
    (e: 'saveDraft', params: IFormData): void;
    (e: 'submitData'): void;
  }
  interface Props {
    editData: StrategyModel;
    formData?: Record<string, any>;
    select?: Array<DatabaseTableFieldModel>;
  }

  const props = defineProps<Props>();
  const emits = defineEmits<Emits>();

  const router = useRouter();
  const route = useRoute();
  const strategyRoutes = getStrategyRouteNames(route);
  const { t } = useI18n();
  const { messageError } = useMessage();

  const isEditMode = isStrategyEditRoute(route.name);
  const isCloneMode = isStrategyCloneRoute(route.name);
  const showSaveDraftButton = inject(STRATEGY_SHOW_SAVE_DRAFT_KEY, computed(() => true));

  let ruleIdSeq = 1;

  const createConditionForm = (): AssignWhere => createEmptyAssignWhere();

  const cloneConditionForm = (form: AssignWhere): AssignWhere => JSON.parse(JSON.stringify(form));

  const normalizeDeadline = (raw?: Partial<AssignDeadline> | null): AssignDeadline => {
    const upgradeGroupIds = raw?.upgradeGroupIds;
    return {
      ...createEmptyAssignDeadline(),
      ...(raw || {}),
      upgradeGroupIds: Array.isArray(upgradeGroupIds) ? [...upgradeGroupIds] : [],
    };
  };

  const createRule = (overrides: Partial<AssignRuleItem> = {}): AssignRuleItem => {
    const id = ruleIdSeq;
    ruleIdSeq += 1;
    const { deadline: deadlineOverride, ...rest } = overrides;
    return {
      id,
      name: overrides.name ?? `规则${id}`,
      collapsed: false,
      editingName: false,
      conditions: createConditionForm(),
      scene_ids: [],
      processors: [],
      notice_users: [],
      assign_mode: 'confirm',
      confirmers: [],
      ...rest,
      deadline: normalizeDeadline(deadlineOverride),
    };
  };

  const createDefaultRule = (): IFormData['default_assign_rule'] => ({
    collapsed: false,
    scene_ids: [] as Array<string | number>,
    processors: [] as Array<string | number>,
    notice_users: [] as Array<string | number>,
    assign_mode: 'confirm' as 'confirm' | 'direct',
    confirmers: [] as Array<string | number>,
    deadline: createEmptyAssignDeadline(),
  });

  const normalizeSceneIds = (item: Record<string, any> = {}): Array<string | number> => {
    let ids: Array<string | number> = [];
    if (Array.isArray(item.scene_ids)) {
      ids = item.scene_ids.filter((id: string | number | '' | null | undefined) => id !== '' && id !== null && id !== undefined);
    } else if (Array.isArray(item.scene_id)) {
      ids = item.scene_id.filter((id: string | number | '' | null | undefined) => id !== '' && id !== null && id !== undefined);
    } else if (item.scene_id !== undefined && item.scene_id !== null && item.scene_id !== '') {
      ids = [item.scene_id];
    } else if (item.scene_space?.id) {
      ids = [item.scene_space.id];
    }
    return ids.length ? [ids[0]] : [];
  };

  const assignRules = ref<AssignRuleItem[]>([]);
  const defaultRule = ref<IFormData['default_assign_rule']>(createDefaultRule());
  const whereRefs = ref<Array<{ setWhere?:(where: AssignWhere, having: AssignWhere) => void } | null>>([]);
  const schemaTableFields = ref<Array<Record<string, any>>>([]);
  const schemaFieldsLoading = ref(false);
  const aggregateList = ref<Array<Record<string, any>>>([]);

  const tableFields = computed(() => props.formData?.configs?.table_fields || []);
  const configType = computed(() => props.formData?.configs?.config_type || '');
  const expectedResult = computed(() => {
    if (props.select?.length) return props.select;
    const select = props.formData?.configs?.select;
    return Array.isArray(select) ? select : [];
  });

  /** 时限变量：事件字段，不含风险字段（与发现规则一致） */
  const deadlineVariableGroups = computed<VariableGroup[]>(() => {
    const eventItems = (expectedResult.value || [])
      .map((item: DatabaseTableFieldModel): VariableItem | null => {
        const fieldName = item.display_name || item.raw_name;
        if (!fieldName) return null;
        return {
          token: `event_data["${fieldName}"]`,
          label: fieldName,
          sample: '',
          insertText: `{{ event_data["${fieldName}"] }}`,
        };
      })
      .filter((item): item is VariableItem => !!item);
    if (!eventItems.length) return [];
    return [{ key: 'event', label: '事件字段', items: eventItems }];
  });
  const strategyIdForCiteFields = computed(() => String(
    props.editData?.strategy_id || props.formData?.strategy_id || route.params.id || '',
  ));
  const sceneIdForCite = computed(() => props.formData?.scene_id || '');
  const {
    data: citeFieldConfig,
    run: fetchCiteFieldConfig,
  } = useRequest(StrategyManageService.fetchStrategyEvent, {
    defaultValue: new StrategyFieldEvent(),
    manual: false,
  });
  watch(strategyIdForCiteFields, (id) => {
    fetchCiteFieldConfig(id ? { strategy_id: id } : {});
  }, { immediate: true });
  const citeRiskFields = computed(() => {
    const fetched = citeFieldConfig.value?.risk_meta_field_config || [];
    return toNoticeCiteFields(fetched.length ? fetched : props.formData?.risk_meta_field_config);
  });
  const citeBasicEventFields = computed(() => {
    const fetched = citeFieldConfig.value?.event_basic_field_configs || [];
    return toNoticeCiteFields(fetched.length ? fetched : props.formData?.event_basic_field_configs);
  });
  const citeOtherEventFields = computed(() => {
    const selected = toSelectCiteFields(expectedResult.value);
    const configuredData = toNoticeCiteFields(props.formData?.event_data_field_configs);
    const dataFields = selected.length ? selected : configuredData;
    const fetchedEvidence = citeFieldConfig.value?.event_evidence_field_configs || [];
    const evidence = toNoticeCiteFields(
      fetchedEvidence.length ? fetchedEvidence : props.formData?.event_evidence_field_configs,
    );
    return [...dataFields, ...evidence];
  });
  const citeEventFieldNames = computed(() => collectEventFieldNames({
    basicEventFields: citeBasicEventFields.value,
    otherEventFields: citeOtherEventFields.value,
  }));
  const {
    data: templateVariables,
    run: fetchTemplateVariables,
  } = useRequest(NotificationService.fetchTemplateVariables, {
    defaultValue: [],
    manual: false,
  });
  const citeAllowedKeys = computed(() => collectNoticeVariableTokens(templateVariables.value));
  watch(() => [
    strategyIdForCiteFields.value,
    sceneIdForCite.value,
    citeEventFieldNames.value.join(','),
  ], () => {
    fetchTemplateVariables({
      noticeType: 'risk_handle',
      strategyId: strategyIdForCiteFields.value,
      sceneId: strategyIdForCiteFields.value ? '' : sceneIdForCite.value,
      eventFields: citeEventFieldNames.value,
    });
  }, { immediate: true });
  const assignTableFields = computed(() => (
    tableFields.value.length ? tableFields.value : schemaTableFields.value
  ));
  const assignLookupFields = computed(() => {
    const expected = expectedResult.value || [];
    const schema = assignTableFields.value || [];
    if (!expected.length) return schema;
    if (!schema.length) return expected;
    return [...expected, ...schema];
  });

  const resolveRtId = (rtId: unknown) => {
    if (Array.isArray(rtId)) {
      return rtId.length ? String(rtId[rtId.length - 1]) : '';
    }
    return rtId ? String(rtId) : '';
  };

  const mapRtFields = (
    data: Array<Record<string, any>> = [],
    table = '',
  ) => data.map(item => ({
    table,
    raw_name: item.value || item.raw_name || '',
    display_name: item.label || item.display_name || '',
    field_type: item.field_type || '',
    aggregate: null,
    spec_field_type: item.spec_field_type || '',
    remark: '',
    property: item.property || {},
  }));

  const emptyHaving = (): AssignWhere => ({ connector: 'and', conditions: [] });

  const getAssignFormModel = (rule: AssignRuleItem) => ({
    configs: {
      where: rule.conditions,
    },
  });

  const setWhereRef = (el: unknown, index: number) => {
    whereRefs.value[index] = el as typeof whereRefs.value[number];
  };

  const applyWhereToComponents = () => {
    nextTick(() => {
      assignRules.value.forEach((rule, index) => {
        whereRefs.value[index]?.setWhere?.(rule.conditions, emptyHaving());
      });
    });
  };

  const enrichRuleConditions = () => {
    const fields = assignLookupFields.value;
    if (!fields.length) return;
    assignRules.value = assignRules.value.map(rule => ({
      ...rule,
      conditions: enrichAssignWhereFields(rule.conditions, fields),
    }));
    applyWhereToComponents();
  };

  let schemaFetchSeq = 0;
  const loadSchemaTableFields = async () => {
    const seq = schemaFetchSeq + 1;
    schemaFetchSeq = seq;
    const configs = props.formData?.configs || {};
    if (Array.isArray(configs.table_fields) && configs.table_fields.length) {
      schemaTableFields.value = configs.table_fields;
      schemaFieldsLoading.value = false;
      enrichRuleConditions();
      return;
    }
    const dataSource = configs.data_source || {};
    schemaFieldsLoading.value = true;
    try {
      if (configs.config_type === 'LinkTable') {
        const uid = dataSource.link_table?.uid;
        if (!uid) {
          if (seq === schemaFetchSeq) {
            schemaTableFields.value = [];
            schemaFieldsLoading.value = false;
          }
          return;
        }
        const detail = await LinkDataManageService.fetchLinkDataDetail({
          uid,
          version: dataSource.link_table?.version ?? 0,
        });
        if (seq !== schemaFetchSeq) return;
        const links = detail.config?.links || [];
        const idArr = Array.from(new Set(links.flatMap((item: Record<string, any>) => [
          resolveRtId(item.left_table?.rt_id),
          resolveRtId(item.right_table?.rt_id),
        ]).filter(Boolean)));
        const displayArr = Array.from(new Set(links.flatMap((item: Record<string, any>) => [
          item.left_table?.display_name,
          item.right_table?.display_name,
        ]).filter(Boolean)));
        if (!idArr.length) {
          schemaTableFields.value = [];
          schemaFieldsLoading.value = false;
          return;
        }
        const data = await StrategyManageService.fetchBatchTableRtFields({
          table_ids: idArr.join(','),
        });
        if (seq !== schemaFetchSeq) return;
        schemaTableFields.value = (data || []).flatMap((item: Record<string, any>, index: number) => (
          mapRtFields(item.fields || [], displayArr[index] || '')
        ));
        schemaFieldsLoading.value = false;
        enrichRuleConditions();
        return;
      }
      const rtId = resolveRtId(dataSource.rt_id);
      if (!rtId) {
        if (seq === schemaFetchSeq) {
          schemaTableFields.value = [];
          schemaFieldsLoading.value = false;
        }
        return;
      }
      const data = await StrategyManageService.fetchTableRtFields({ table_id: rtId });
      if (seq !== schemaFetchSeq) return;
      schemaTableFields.value = mapRtFields(data || [], rtId);
      schemaFieldsLoading.value = false;
      enrichRuleConditions();
    } catch {
      if (seq === schemaFetchSeq) {
        schemaTableFields.value = [];
        schemaFieldsLoading.value = false;
      }
    }
  };

  watch(
    () => JSON.stringify({
      tableFieldsLen: props.formData?.configs?.table_fields?.length || 0,
      configType: props.formData?.configs?.config_type,
      rtId: resolveRtId(props.formData?.configs?.data_source?.rt_id),
      linkUid: props.formData?.configs?.data_source?.link_table?.uid,
      linkVersion: props.formData?.configs?.data_source?.link_table?.version,
    }),
    () => {
      loadSchemaTableFields();
    },
    { immediate: true },
  );

  const {
    data: commonData,
  } = useRequest(StrategyManageService.fetchStrategyCommon, {
    defaultValue: new CommonDataModel(),
    manual: true,
    onSuccess() {
      aggregateList.value = [
        { label: t('不聚合'), value: null },
        ...commonData.value.rule_audit_aggregate_type,
      ];
    },
  });

  const handleUpdateWhere = (index: number, where: AssignWhere) => {
    const prev = assignRules.value[index]?.conditions;
    if (!hasValidAssignCondition(where) && hasValidAssignCondition(prev)) {
      return;
    }
    assignRules.value[index].conditions = where;
  };

  const {
    data: sceneList,
  } = useRequest(SceneManageService.fetchSceneAll, {
    defaultValue: [],
    defaultParams: { status: 'enabled' },
    manual: true,
  });

  const sceneOptions = computed(() => (sceneList.value || []).map((item: any) => ({
    id: item.scene_id,
    name: item.name,
  })));

  const getSmartActionOffsetTarget = () => document.querySelector('.create-strategy-page');

  interface AssignFieldsRef {
    confirmIfTemplateDirty: () => Promise<boolean>;
    validateUpgradeGroup: () => boolean;
    validateDeadlineNumbers: () => boolean;
    hasInvalidPersonnelGroup: () => boolean;
  }
  const assignFieldsRefs = ref<Array<AssignFieldsRef | null>>([]);
  const defaultAssignFieldsRef = ref<AssignFieldsRef | null>(null);

  const setAssignFieldsRef = (el: unknown, index: number) => {
    assignFieldsRefs.value[index] = el as AssignFieldsRef | null;
  };

  const confirmAssignTemplateLeave = async (
    fields: { confirmIfTemplateDirty: () => Promise<boolean> } | null,
  ) => {
    if (!fields?.confirmIfTemplateDirty) {
      return true;
    }
    return fields.confirmIfTemplateDirty();
  };

  const toggleCollapse = async (index: number) => {
    if (!assignRules.value[index].collapsed) {
      const allowed = await confirmAssignTemplateLeave(assignFieldsRefs.value[index]);
      if (!allowed) {
        return;
      }
    }
    assignRules.value[index].collapsed = !assignRules.value[index].collapsed;
  };

  const toggleDefaultCollapse = async () => {
    if (!defaultRule.value.collapsed) {
      const allowed = await confirmAssignTemplateLeave(defaultAssignFieldsRef.value);
      if (!allowed) {
        return;
      }
    }
    defaultRule.value.collapsed = !defaultRule.value.collapsed;
  };

  const startEditName = (index: number) => {
    assignRules.value[index].editingName = true;
    nextTick(() => {
      const container = document.querySelector('.assign-rule-draggable');
      const inputs = container?.querySelectorAll<HTMLInputElement>('.rule-name-input');
      inputs?.[index]?.focus();
    });
  };

  const stopEditName = (index: number) => {
    assignRules.value[index].editingName = false;
    if (!assignRules.value[index].name.trim()) {
      assignRules.value[index].name = `规则${index + 1}`;
    }
  };

  const handleAddRule = () => {
    const rule = createRule({ name: `规则${assignRules.value.length + 1}` });
    assignRules.value.push(rule);
    nextTick(() => {
      document.querySelector('.assign-rule-draggable .assign-rule-item:last-of-type')
        ?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
  };

  const handleCloneRule = (index: number) => {
    const source = assignRules.value[index];
    const cloned = createRule({
      name: `${source.name}_复制`,
      conditions: cloneConditionForm(source.conditions),
      scene_ids: [...source.scene_ids],
      processors: [...source.processors],
      notice_users: [...source.notice_users],
      assign_mode: source.assign_mode,
      confirmers: [...source.confirmers],
      deadline: normalizeDeadline(source.deadline),
    });
    assignRules.value.splice(index + 1, 0, cloned);
    nextTick(() => {
      whereRefs.value[index + 1]?.setWhere?.(cloned.conditions, emptyHaving());
    });
  };

  const handleDeleteRule = (index: number) => {
    assignRules.value.splice(index, 1);
    return Promise.resolve();
  };

  const buildStepParams = (): IFormData => ({
    assign_rules: assignRules.value.map(rule => ({
      ...rule,
      conditions: cloneConditionForm(rule.conditions),
      scene_ids: [...rule.scene_ids],
      processors: toNoticeGroupIds(rule.processors),
      notice_users: toNoticeGroupIds(rule.notice_users),
      confirmers: toNoticeGroupIds(rule.confirmers),
      deadline: normalizeDeadline(rule.deadline),
    })),
    default_assign_rule: {
      ...(defaultRule.value.rule_id ? { rule_id: defaultRule.value.rule_id } : {}),
      collapsed: defaultRule.value.collapsed,
      scene_ids: [...defaultRule.value.scene_ids],
      processors: toNoticeGroupIds(defaultRule.value.processors),
      notice_users: toNoticeGroupIds(defaultRule.value.notice_users),
      assign_mode: defaultRule.value.assign_mode,
      confirmers: toNoticeGroupIds(defaultRule.value.confirmers),
      deadline: normalizeDeadline(defaultRule.value.deadline),
    },
    // 兼容旧接口字段
    processor_groups: props.formData?.processor_groups ?? [],
    notice_groups: props.formData?.notice_groups ?? [],
  });

  const validateRules = () => {
    const validateOne = (rule: {
      scene_ids: Array<string | number>;
      processors: Array<string | number>;
      assign_mode: string;
      confirmers: Array<string | number>;
    }, label: string) => {
      if (!rule.scene_ids?.length) {
        messageError(t('{label}：分派场景空间不能为空', { label }));
        return false;
      }
      if (!rule.processors?.length) {
        messageError(t('{label}：风险单处理人不能为空', { label }));
        return false;
      }
      if (rule.assign_mode === 'confirm' && !rule.confirmers?.length) {
        messageError(t('{label}：确认人不能为空', { label }));
        return false;
      }
      return true;
    };

    for (const [index, rule] of assignRules.value.entries()) {
      const hasValidCondition = hasValidAssignCondition(rule.conditions);
      if (!hasValidCondition) {
        messageError(t('{label}：命中条件不能为空', { label: rule.name }));
        return false;
      }
      if (!validateOne(rule, rule.name)) return false;
      if (assignFieldsRefs.value[index]?.hasInvalidPersonnelGroup()) {
        messageError(t('仅含邮箱成员，不能作为处理人/关注人/确认人引用'));
        return false;
      }
      if (assignFieldsRefs.value[index]?.validateUpgradeGroup() === false) {
        rule.collapsed = false;
        return false;
      }
      if (assignFieldsRefs.value[index]?.validateDeadlineNumbers() === false) {
        rule.collapsed = false;
        return false;
      }
      if (isCustomTemplate(rule.deadline?.templateMode)) {
        const templateError = validateRiskHandleTemplates(rule.deadline.noticeTemplates, t, citeAllowedKeys.value);
        if (templateError) {
          messageError(t('{label}：{message}', { label: rule.name, message: templateError }));
          return false;
        }
      }
    }
    if (!validateOne(defaultRule.value, t('默认分派规则'))) return false;
    if (defaultAssignFieldsRef.value?.hasInvalidPersonnelGroup()) {
      messageError(t('仅含邮箱成员，不能作为处理人/关注人/确认人引用'));
      return false;
    }
    if (defaultAssignFieldsRef.value?.validateUpgradeGroup() === false) {
      defaultRule.value.collapsed = false;
      return false;
    }
    if (defaultAssignFieldsRef.value?.validateDeadlineNumbers() === false) {
      defaultRule.value.collapsed = false;
      return false;
    }
    if (isCustomTemplate(defaultRule.value.deadline?.templateMode)) {
      const templateError = validateRiskHandleTemplates(defaultRule.value.deadline.noticeTemplates, t, citeAllowedKeys.value);
      if (templateError) {
        messageError(t('{label}：{message}', { label: t('默认分派规则'), message: templateError }));
        return false;
      }
    }
    return true;
  };

  const handlePrevious = () => {
    emits('previousStep', 4, buildStepParams());
  };

  const handleCancel = () => {
    router.push({ name: strategyRoutes.list });
  };

  const submit = () => {
    if (!validateRules()) return;
    emits('nextStep', 5, buildStepParams());
    emits('submitData');
  };

  const handleSaveDraft = () => {
    emits('saveDraft', buildStepParams());
  };

  const applyEchoData = (data: Record<string, any>) => {
    try {
      const assignSource = data.assign_rules?.length
        ? data.assign_rules
        : (data.dispatch_rules || []).filter((item: any) => !isEmptyDispatchConditions(item?.conditions));
      if (assignSource?.length) {
        ruleIdSeq = 1;
        assignRules.value = assignSource.map((item: any, index: number) => createRule({
          rule_id: item.rule_id,
          name: item.rule_name || item.name || `分派规则${index + 1}`,
          conditions: enrichAssignWhereFields(
            toAssignWhere(item?.conditions, assignLookupFields.value),
            assignLookupFields.value,
          ),
          scene_ids: normalizeSceneIds({
            ...item,
            scene_ids: item.scene_ids ?? (item.target_scene_id !== undefined ? [item.target_scene_id] : []),
          }),
          processors: toNoticeGroupIds(item.processors ?? item.processor),
          notice_users: toNoticeGroupIds(item.notice_users ?? item.follower),
          assign_mode: item.assign_mode || (item.dispatch_mode === 'direct' ? 'direct' : 'confirm'),
          confirmers: toNoticeGroupIds(item.confirmers ?? item.confirmer),
          deadline: normalizeDeadline(item.deadline || fromDeadlineAndTemplate(item)),
        }));
        applyWhereToComponents();
      }
      const defaultSource = (data.default_assign_rule && Object.keys(data.default_assign_rule).length)
        ? data.default_assign_rule
        : (data.dispatch_rules || []).find((item: any) => isEmptyDispatchConditions(item?.conditions));
      if (defaultSource) {
        defaultRule.value = {
          ...createDefaultRule(),
          ...defaultSource,
          scene_ids: normalizeSceneIds({
            ...defaultSource,
            scene_ids: defaultSource.scene_ids
              ?? (defaultSource.target_scene_id !== undefined ? [defaultSource.target_scene_id] : []),
          }),
          processors: data.dispatch_rules?.length
            ? pickNoticeGroupIds(defaultSource.processors, defaultSource.processor)
            : pickNoticeGroupIds(
              defaultSource.processors,
              defaultSource.processor,
              data.processor_groups,
              data.processor,
            ),
          notice_users: data.dispatch_rules?.length
            ? pickNoticeGroupIds(defaultSource.notice_users, defaultSource.follower)
            : pickNoticeGroupIds(
              defaultSource.notice_users,
              defaultSource.follower,
              data.notice_groups,
              data.follower,
            ),
          confirmers: toNoticeGroupIds(defaultSource.confirmers ?? defaultSource.confirmer),
          assign_mode: defaultSource.assign_mode || (defaultSource.dispatch_mode === 'direct' ? 'direct' : 'confirm'),
          deadline: normalizeDeadline(defaultSource.deadline || fromDeadlineAndTemplate(defaultSource)),
        };
      } else if (data.processor_groups?.length || data.notice_groups?.length) {
        defaultRule.value = {
          ...createDefaultRule(),
          processors: pickNoticeGroupIds(data.processor_groups, data.processor),
          notice_users: pickNoticeGroupIds(data.notice_groups, data.follower),
        };
      }
    } catch (e) {
      console.error('[assign-rules] echo failed', e);
    }
  };

  watch(
    () => props.formData,
    (data) => {
      if (!data) return;
      if (data.assign_rules || data.default_assign_rule || data.dispatch_rules) {
        applyEchoData(data);
      }
    },
    { immediate: true },
  );

  watch(
    () => props.editData,
    (data) => {
      if (!(isEditMode || isCloneMode) || !data) return;
      const anyData = data as any;
      // formData 覆盖详情：预期结果变更清空命中条件后，不能再用接口原始分派条件回填
      const merged = {
        ...anyData,
        ...(props.formData || {}),
      };
      if (merged.assign_rules || merged.default_assign_rule || merged.dispatch_rules) {
        applyEchoData(merged);
      }
    },
    { immediate: isEditMode || isCloneMode },
  );

  watch(
    () => props.formData?.hit_conditions_reset_seq,
    (seq) => {
      if (!seq) return;
      assignRules.value = assignRules.value.map(rule => ({
        ...rule,
        conditions: createEmptyAssignWhere(),
      }));
      applyWhereToComponents();
    },
  );
</script>
<style lang="postcss" scoped>
.assign-rules-page {
  .create-strategy-main {
    padding-top: var(--bk-theme-space-4);
    margin-bottom: var(--bk-theme-space-24);
  }

  .assign-rules-header {padding: var(--bk-theme-space-12) var(--bk-theme-space-24) 0;
    border-bottom: 1px solid var(--bk-theme-border-weak);
  }

  .assign-rules-title {
    font-size: var(--bk-theme-font-size-base);
    font-weight: var(--bk-theme-font-weight-bold);
    line-height: var(--bk-theme-line-height-base);
    color: var(--bk-theme-text-strong);
  }

  .assign-rules-tip {
    margin: var(--bk-theme-space-8) 0 var(--bk-theme-space-16);
    font-size: 12px;
    line-height: 20px;
    color: var(--bk-theme-text-weak);
  }

  .add-assign-rule-btn {
    margin-bottom: var(--bk-theme-space-16);
    color: var(--bk-theme-color-brand-2);
    border-color: var(--bk-theme-color-brand-2);

    .add-icon {
      margin-right: var(--bk-theme-space-4);
      color: var(--bk-theme-color-brand-2);
    }
  }

  .assign-rule-list {
    padding: 0 var(--bk-theme-space-24) var(--bk-theme-space-24);
  }

  .assign-rule-draggable {
    display: flex;
    flex-direction: column;
    gap: 0;
  }

  .assign-rule-item-ghost {
    opacity: 0.5;
    background: var(--bk-theme-select-banner-bg);
  }

  .assign-rule-item {
    margin-bottom: var(--bk-theme-space-8);
    background: var(--bk-theme-surface-default);
    border: 1px solid var(--bk-theme-border-default);
    border-radius: var(--bk-theme-tag-radius);

    &.default-rule.has-assign-rules {
      margin-top: var(--bk-theme-space-8);
    }

    &:last-child {
      margin-bottom: 0;
    }

    .assign-rule-item-header {
      display: flex;
      align-items: center;
      height: 48px;
      padding: 0 var(--bk-theme-space-16);
      cursor: pointer;
      background: var(--bk-theme-surface-subtle);
      border-bottom: 1px solid var(--bk-theme-border-default);
      gap: var(--bk-theme-space-8);

      .rule-drag-handle {
        font-size: 14px;
        color: var(--bk-theme-border-strong);
        cursor: grab;
        flex-shrink: 0;

        &:active {
          cursor: grabbing;
        }
      }

      .collapse-icon {
        font-size: 14px;
        color: var(--bk-theme-text-default);
        cursor: pointer;
        transition: transform 0.2s ease;

        &.is-collapsed {
          transform: rotate(-90deg);
        }
      }

      .rule-name-wrap {
        display: flex;
        flex: 1;
        gap: var(--bk-theme-space-8);
        align-items: center;
        min-width: 0;
      }

      .rule-name {
        min-width: 0;
        overflow: hidden;
        font-size: 14px;
        font-weight: 600;
        color: var(--bk-theme-text-strong);
        text-overflow: ellipsis;
        white-space: nowrap;
      }

      .rule-name-input {
        flex: 1;
        min-width: 0;
        height: 28px;
        padding: 0 var(--bk-theme-space-8);
        font-size: 14px;
        color: var(--bk-theme-text-strong);
        background: var(--bk-theme-surface-default);
        border: 1px solid var(--bk-theme-color-brand-2);
        border-radius: var(--bk-theme-tag-radius);
        outline: none;
      }

      .rule-name-edit-icon {
        font-size: 14px;
        color: var(--bk-theme-text-weak);
        cursor: pointer;
        flex-shrink: 0;

        &:hover {
          color: var(--bk-theme-color-brand-2);
        }
      }

      .header-actions {
        display: flex;
        gap: var(--bk-theme-space-12);
        margin-left: auto;

        .action-icon {
          font-size: 16px;
          color: var(--bk-theme-text-default);
          cursor: pointer;

          &:hover {
            color: var(--bk-theme-color-brand-2);
          }

          &.action-delete:hover {
            color: var(--bk-theme-color-danger-2);
          }
        }
      }
    }

    &.is-collapsed .assign-rule-item-header {
      border-bottom: none;
    }

    .assign-rule-item-content {padding: var(--bk-theme-space-16) var(--bk-theme-space-24) var(--bk-theme-space-24);
      background: var(--bk-theme-table-header-bg);
    }

    .form-section {
      margin-bottom: var(--bk-theme-space-16);
    }

    .assign-hit-condition-form {
      :deep(.bk-form-item) {
      }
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

      .form-label-tip {
        cursor: pointer;
        border-bottom: 1px dashed var(--bk-theme-text-weak);
      }
    }
  }
}
</style>

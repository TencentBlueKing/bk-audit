import { computed, type ComputedRef, toRaw } from 'vue';
import { useI18n } from 'vue-i18n';

import type StrategyModel from '@model/strategy/strategy';

import {
  type AssignConditionForm,
  dispatchToAssignConditionForm,
  formatHitConditionFieldLabel,
  isWhereHavingConditions,
  mergeHavingIntoWhere,
  parseStrategyDetailToForm,
  toNoticeGroupIds,
} from '../../strategy-create/utils/strategy-protocol';

export interface RuleWhereDisplay {
  connector: string;
  conditions: Array<Record<string, any>>;
}

export interface RuleDeadlineDisplay {
  enabled: boolean;
  valueText: string;
  remindText: string;
  upgradeEnabled: boolean;
  upgradeLead: string;
  upgradeGroupIds: Array<string | number>;
  templateCustom: boolean;
}

export interface RuleDisplayItem {
  id?: string | number;
  name: string;
  where: RuleWhereDisplay;
  risk_title: string;
  risk_level: string;
  risk_hazard: string;
  risk_guidance: string;
  processor: Array<string | number>;
  follower: Array<string | number>;
  deadline: RuleDeadlineDisplay;
}

export interface ConditionDisplayRow {
  showInnerConnector: boolean;
  innerConnector: string;
  fieldLabel: string;
  operatorLabel: string;
  values: string[];
}

export const emptyDeadline = (): RuleDeadlineDisplay => ({
  enabled: false,
  valueText: '',
  remindText: '',
  upgradeEnabled: false,
  upgradeLead: '',
  upgradeGroupIds: [],
  templateCustom: false,
});

const isTemplateCustom = (source: unknown) => (
  Boolean(source && typeof source === 'object' && (source as { templateMode?: string }).templateMode === 'custom')
);

const deadlineUnitWord = (unit: unknown, t: (key: string) => string) => (
  unit === 'hour' || unit === '小时' ? t('小时') : t('天')
);

const readRuleDeadline = (
  rule: Record<string, any>,
  t: (key: string) => string,
): RuleDeadlineDisplay => {
  const source = rule.deadline;
  const templateCustom = isTemplateCustom(source);
  if (!source || typeof source !== 'object' || !source.deadlineEnabled) {
    return {
      ...emptyDeadline(),
      templateCustom,
    };
  }
  const valueUnit = deadlineUnitWord(source.deadlineUnit, t);
  const remindUnit = deadlineUnitWord(source.remindUnit, t);
  const upgradeUnit = deadlineUnitWord(source.upgradeUnit, t);
  const remindText = source.remindUnlimited
    ? `${t('每')} ${source.remindInterval} ${remindUnit}${t('提醒一次，不限次数')}`
    : `${t('每')} ${source.remindInterval} ${remindUnit}${t('提醒一次，最多提醒')} ${source.remindCount} ${t('次')}`;
  return {
    enabled: true,
    valueText: `${source.deadlineValue ?? ''}${valueUnit}`,
    remindText,
    upgradeEnabled: Boolean(source.upgradeEnabled),
    upgradeLead: `${t('超过处理时限')} ${source.upgradeDelay ?? ''} ${upgradeUnit}${t('后，通知')}`,
    upgradeGroupIds: toNoticeGroupIds(source.upgradeGroupIds),
    templateCustom,
  };
};

export const emptyWhere = (): RuleWhereDisplay => ({
  connector: 'and',
  conditions: [],
});

export const getConditionFieldLabel = (
  field: Record<string, any> | undefined,
  aggregateList: Array<{ label?: string; value?: unknown }> = [],
) => {
  if (!field) return '';
  return formatHitConditionFieldLabel({
    display_name: field.display_name || field.field_name || '',
    raw_name: field.raw_name || field.field_name || '',
    aggregate: field.aggregate,
    parent_aggregate: field.parent_aggregate,
  }, aggregateList);
};

const getGroupChildConditions = (group: Record<string, any>) => {
  if (group.conditions?.length) {
    return group.conditions;
  }
  if (group.condition) {
    return [{ condition: group.condition }];
  }
  return [];
};

const getConditionValues = (condition: Record<string, any>) => {
  if (condition.filters?.length) {
    return condition.filters.map((item: unknown) => String(item));
  }
  if (condition.filter !== undefined && condition.filter !== null && condition.filter !== '') {
    return [String(condition.filter)];
  }
  return [];
};

export { mergeHavingIntoWhere };

export const getRuleWhere = (rule: Record<string, any>): RuleWhereDisplay => {
  const where = rule.conditions?.where ?? rule.configs?.where;
  const having = rule.conditions?.having ?? rule.configs?.having;
  return mergeHavingIntoWhere(where, having);
};

export const buildConditionDisplayRows = (
  where: RuleWhereDisplay,
  getOperatorLabel: (operator: string) => string,
  aggregateList: Array<{ label?: string; value?: unknown }> = [],
): ConditionDisplayRow[] => {
  const rows: ConditionDisplayRow[] = [];
  where.conditions.forEach((group, groupIndex) => {
    const childConditions = getGroupChildConditions(group);
    childConditions.forEach((child: Record<string, any>, childIndex: number) => {
      const condition = child.condition ?? child;
      if (!condition) return;

      const fieldLabel = getConditionFieldLabel(condition.field, aggregateList)
        || condition.field_name
        || '';
      const operatorLabel = condition.operator ? getOperatorLabel(condition.operator) : '';
      const values = getConditionValues(condition);

      if (!fieldLabel && !operatorLabel && !values.length) {
        return;
      }

      const innerConnector = (group.connector || 'and').toUpperCase();
      const outerConnector = (where.connector || 'and').toUpperCase();

      rows.push({
        showInnerConnector: childIndex > 0 || groupIndex > 0,
        innerConnector: childIndex > 0 ? innerConnector : outerConnector,
        fieldLabel,
        operatorLabel,
        values,
      });
    });
  });
  return rows;
};

export const assignConditionFormToWhereDisplay = (
  form: AssignConditionForm,
  getFieldLabel: (fieldName: string) => string,
): RuleWhereDisplay => ({
  connector: form.connector,
  conditions: form.groups.map(group => ({
    connector: group.connector,
    conditions: group.conditions
      .filter(row => row.field)
      .map(row => ({
        condition: {
          field: {
            field_name: getFieldLabel(row.field),
          },
          operator: row.operator,
          filter: row.value,
        },
      })),
  })).filter(group => group.conditions.length),
});

const isNestedWhereTree = (value: unknown): value is RuleWhereDisplay => {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
  const record = value as Record<string, any>;
  if (Array.isArray(record.groups) || !Array.isArray(record.conditions)) return false;
  return record.conditions.some((group: Record<string, any>) => (
    Array.isArray(group?.conditions) || !!group?.condition
  ));
};

export const dispatchConditionsToWhere = (
  conditions: Record<string, any> | AssignConditionForm | undefined,
  getFieldLabel: (fieldName: string) => string,
): RuleWhereDisplay => {
  if (isWhereHavingConditions(conditions)) {
    return dispatchConditionsToWhere(
      mergeHavingIntoWhere(conditions.where, conditions.having),
      getFieldLabel,
    );
  }
  // 属于/不属于的多值在 filters 上，filter 是空字符串。
  // 收成单个 value 时空字符串会挡住 filters，查看态就没有值。
  if (isNestedWhereTree(conditions)) {
    return conditions;
  }
  const form = dispatchToAssignConditionForm(conditions);
  if (!form.groups.some(group => group.conditions.some(row => row.field))) {
    // 已是风险发现规则 where 结构时，直接用于展示
    if (conditions && typeof conditions === 'object' && Array.isArray((conditions as Record<string, any>).conditions)
      && !Array.isArray((conditions as AssignConditionForm).groups)) {
      return conditions as RuleWhereDisplay;
    }
    return emptyWhere();
  }
  return assignConditionFormToWhereDisplay(form, getFieldLabel);
};

const toStrategyRecord = (data: StrategyModel | Record<string, any>): Record<string, any> => {
  const raw = toRaw(data) as Record<string, any>;
  return {
    ...raw,
    rules: raw.rules,
    configs: raw.configs,
    dispatch_rules: raw.dispatch_rules,
    assign_rules: raw.assign_rules,
    default_assign_rule: raw.default_assign_rule,
    risk_title: raw.risk_title,
    risk_level: raw.risk_level,
    risk_hazard: raw.risk_hazard,
    risk_guidance: raw.risk_guidance,
  };
};

export const useStrategyDetailRules = (data: ComputedRef<StrategyModel> | StrategyModel) => {
  const { t } = useI18n();

  const strategyData = computed(() => ('value' in data ? data.value : data));

  const riskLevelMap: Record<string, { label: string; color: string }> = {
    HIGH: {
      label: t('高'),
      color: '#ea3636',
    },
    MIDDLE: {
      label: t('中'),
      color: '#ff9c01',
    },
    LOW: {
      label: t('低'),
      color: '#979ba5',
    },
  };

  const mapCurrentRules = (
    current: Record<string, any>,
    rules: Array<Record<string, any>>,
  ) => rules.map((rule: Record<string, any>, index: number) => ({
    id: rule.id ?? rule.rule_id ?? rule.strategy_rule_id,
    rule_id: rule.rule_id ?? rule.id ?? rule.strategy_rule_id,
    name: rule.rule_name || rule.name || `${t('规则')}${index + 1}`,
    rule_name: rule.rule_name || rule.name,
    risk_title: rule.risk_title ?? current.risk_title ?? '',
    risk_level: rule.risk_level ?? current.risk_level ?? 'HIGH',
    risk_hazard: rule.risk_hazard ?? current.risk_hazard ?? '',
    risk_guidance: rule.risk_guidance ?? current.risk_guidance ?? '',
    processor: toNoticeGroupIds(rule.processor),
    follower: toNoticeGroupIds(rule.follower),
    conditions: rule.conditions ?? {
      where: rule.configs?.where ?? (index === 0 ? current.configs?.where : null),
      having: rule.conditions?.having ?? rule.configs?.having ?? (index === 0 ? current.configs?.having : null),
    },
    configs: rule.configs,
  }));

  const resolveRuleList = (current: Record<string, any>, parsed: ReturnType<typeof parseStrategyDetailToForm>) => {
    if (parsed.rules?.length) {
      return parsed.rules;
    }
    if (Array.isArray(current.rules) && current.rules.length) {
      return mapCurrentRules(current, current.rules);
    }
    return [];
  };

  const displayRules = computed<RuleDisplayItem[]>(() => {
    const current = toStrategyRecord(strategyData.value);
    const parsed = parseStrategyDetailToForm(current);
    const ruleList = resolveRuleList(current, parsed);
    const rawRules = Array.isArray(current.rules) ? current.rules : [];
    if (!ruleList.length) {
      return [];
    }
    return ruleList.map((rule: Record<string, any>, index: number) => {
      const raw = rawRules[index] || rule;
      return {
        id: rule.id ?? rule.rule_id ?? rule.strategy_rule_id,
        name: rule.rule_name || rule.name || `${t('规则')}${index + 1}`,
        where: getRuleWhere(rule),
        risk_title: rule.risk_title ?? '',
        risk_level: rule.risk_level ?? '',
        risk_hazard: rule.risk_hazard ?? '',
        risk_guidance: rule.risk_guidance ?? '',
        processor: toNoticeGroupIds(rule.processor),
        follower: toNoticeGroupIds(rule.follower),
        deadline: readRuleDeadline(raw.deadline ? raw : rule, t),
      };
    });
  });

  return {
    displayRules,
    riskLevelMap,
    getConditionFieldLabel,
  };
};

export type NoticeGroupOption = { id: string | number; name: string };

export { toNoticeGroupIds };

export const resolveNoticeGroupTags = (
  ids: unknown,
  groups: Array<NoticeGroupOption> | Record<string, string>,
): Array<{ id: string; name: string }> => {
  const idList = toNoticeGroupIds(ids);
  if (!idList.length) {
    return [];
  }
  const getName = (key: string) => {
    if (Array.isArray(groups)) {
      return groups.find(item => `${item.id}` === key)?.name;
    }
    return groups[key];
  };
  return idList.map((id) => {
    const key = String(id);
    return {
      id: key,
      name: getName(key) || key,
    };
  });
};

export const resolveNoticeGroupNames = (
  ids: unknown,
  userGroupList: Array<NoticeGroupOption>,
) => {
  const tags = resolveNoticeGroupTags(ids, userGroupList);
  return tags.length ? tags.map(item => item.name).join('、') : '--';
};

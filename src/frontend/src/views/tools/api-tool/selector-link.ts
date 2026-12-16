/*
  TencentBlueKing is pleased to support the open source community by making
  蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
  Copyright (C) 2023 THL A29 Limited, a Tencent company. All rights reserved.
  Licensed under the MIT License (the "License");
  you may not use this file except in compliance with the License.
  You may obtain a copy of the License at http://opensource.org/licenses/MIT
  Unless required by applicable law or agreed to in writing,
  software distributed under the License is distributed on an "AS IS" BASIS,
  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
  See the License for the specific language governing permissions and
  limitations under the License.
*/

import type { DataSourceParameter } from '@model/tool/tool-manage-types';

import { toEpochRange } from '@views/tools/tools-square/utils/time-range-value';

import type { SelectorBinding } from './ui-extension';

export interface LinkParam {
  raw_name?: string;
  var_name?: string;
  display_name?: string;
  field_category?: string;
  position?: string;
  split_config?: {
    start_field?: string;
    end_field?: string;
  };
  is_show?: boolean | string;
  selector_binding?: SelectorBinding;
  value?: unknown;
  default_value?: unknown;
}

const keyOf = (item: LinkParam) => item.raw_name || item.var_name || '';

/** 与参数表 getData 写入的 raw_name 一致：参数名加传参位置。 */
export const outputRawName = (item: LinkParam) => {
  const position = item.position || '';
  if (item.field_category === 'time_range_select' || item.field_category === 'time-ranger') {
    return `${item.split_config?.end_field || ''}${item.split_config?.start_field || ''}${position}`;
  }
  if (item.var_name && position) return `${item.var_name}${position}`;
  return keyOf(item);
};

const peerOf = (list: LinkParam[], rawName?: string) => list.find(item => rawName && (
  keyOf(item) === rawName || item.raw_name === rawName || item.var_name === rawName || outputRawName(item) === rawName
));

const isVisible = (item: LinkParam) => item.is_show === true || item.is_show === 'true';

export const personCount = (value: unknown) => {
  if (Array.isArray(value)) return value.filter(item => item !== '' && item !== null && item !== undefined).length;
  if (value === '' || value === null || value === undefined) return 0;
  return 1;
};

export const paramLabel = (item?: LinkParam) => item?.display_name || item?.var_name || item?.raw_name || '';

export const findParam = (list: LinkParam[], rawName?: string) => peerOf(list, rawName);

export const isPersonCategory = (category?: string) => category === 'person_select' || category === 'single_person_select';

/** 数据源 schema 里人员参数是否必填。配置前就能从 parameter_schema 看出来。 */
export const schemaRequiresPerson = (schema?: DataSourceParameter[]) => (schema || []).some(item => (
  item.required === true && isPersonCategory(item.source?.field_category)
));

export const isSinglePerson = (category?: string) => category === 'single_person_select';

export const personParams = (list: LinkParam[], exceptKey?: string) => list.filter(item => (
  isPersonCategory(item.field_category) && keyOf(item) !== exceptKey
));

export const timeRangeRawName = (list: LinkParam[], exceptKey?: string) => {
  const fields = list.filter(item => (
    (item.field_category === 'time_range_select' || item.field_category === 'time-ranger')
    && keyOf(item) !== exceptKey
  ));
  if (fields.length !== 1) return '';
  return keyOf(fields[0]);
};

export const buildParamBindings = (
  schema: DataSourceParameter[] | undefined,
  picked: { personRaw?: string; platformRaw?: string; timeRaw?: string },
) => {
  const bindings: Record<string, string> = {};
  let pending = false;
  (schema || []).forEach((item) => {
    const category = item.source?.field_category;
    let raw = '';
    if (item.source?.kind === 'platform') raw = picked.platformRaw || '';
    else if (isPersonCategory(category)) raw = picked.personRaw || '';
    else if (category === 'time_range_select') raw = picked.timeRaw || '';
    if (raw) bindings[item.name] = raw;
    else if (item.required && (
      item.source?.kind === 'platform' || isPersonCategory(category) || category === 'time_range_select'
    )) {
      pending = true;
    }
  });
  return { bindings, pending };
};

export const isEmptyDependency = (value: unknown) => (
  value === undefined || value === null || value === ''
  || (Array.isArray(value) && value.length === 0)
);

const linkedText = (value: unknown): string => {
  if (value === null || value === undefined) return '';
  if (typeof value === 'string') return value.trim();
  if (typeof value === 'number' && Number.isFinite(value)) return String(value);
  if (typeof value === 'object') {
    const row = value as Record<string, unknown>;
    const text = row.username || row.bk_username || row.id || row.login_name || row.name || row.display_name || '';
    return String(text || '').trim();
  }
  return '';
};

const writeDependency = (
  params: Record<string, unknown>,
  name: string,
  peer: LinkParam,
  value: unknown,
) => {
  if (peer.field_category === 'time_range_select' || peer.field_category === 'time-ranger') {
    const range = toEpochRange(value);
    if (!range) return false;
    params[name] = range;
    return true;
  }
  if (peer.field_category === 'single_person_select') {
    const person = Array.isArray(value) ? value.find(item => item !== '' && item != null) : value;
    const text = linkedText(person);
    if (!text || text.includes(',')) return false;
    params[name] = text;
    return true;
  }
  if (peer.field_category === 'person_select') {
    const people = (Array.isArray(value) ? value : [value]).map(linkedText).filter(Boolean);
    if (!people.length) return false;
    params[name] = people.length === 1 ? people[0] : people;
    return true;
  }
  if (isEmptyDependency(value)) return false;
  params[name] = value;
  return true;
};

export const dependencyParams = (bindings: Record<string, string> | undefined, list: LinkParam[]) => {
  const params: Record<string, unknown> = {};
  const missing = Object.entries(bindings || {}).some(([name, rawName]) => {
    const peer = findParam(list, rawName);
    const value = peer?.value ?? peer?.default_value;
    if (!peer || !writeDependency(params, name, peer, value)) return true;
    return false;
  });
  return { params, missing };
};

const bindingsEqual = (left: Record<string, string>, right: Record<string, string>) => {
  const leftKeys = Object.keys(left);
  const rightKeys = Object.keys(right);
  return leftKeys.length === rightKeys.length && leftKeys.every(key => left[key] === right[key]);
};

const dropPersonBindings = (bindings: Record<string, string>, list: LinkParam[], personRaw = '') => {
  const next = { ...bindings };
  const linked = personRaw ? findParam(list, personRaw) : undefined;
  // 绑定值必须是提交用的 raw_name（参数名加位置），不能写回编辑态的短名。
  const personKey = linked && isSinglePerson(linked.field_category) ? outputRawName(linked) : '';
  Object.entries(next).forEach(([name, rawName]) => {
    const peer = findParam(list, rawName);
    const pointsAtPerson = !peer || isPersonCategory(peer.field_category);
    if (!pointsAtPerson) return;
    if (personKey) next[name] = personKey;
    else delete next[name];
  });
  return next;
};

const sameParam = (list: LinkParam[], left?: string, right?: string) => {
  if (!left || !right) return false;
  if (left === right) return true;
  const from = findParam(list, left);
  return Boolean(from && from === findParam(list, right));
};

/** 依赖目标的参数名或类型变了，指向它的关联按这个目标已删除处理。显示名只影响文案。 */
export const unlinkDependents = <T extends LinkParam>(list: T[], sourceKey: string): T[] => {
  if (!sourceKey) return list;
  return list.map((item) => {
    const binding = item.selector_binding;
    if (!binding || (item.field_category !== 'game_business' && item.field_category !== 'game_account')) return item;
    const current = { ...(binding.param_bindings || {}) };
    const linked = sameParam(list, binding.source_raw_name, sourceKey)
      || Object.values(current).some(rawName => sameParam(list, rawName, sourceKey));
    if (!linked) return item;
    Object.entries(current).forEach(([name, rawName]) => {
      if (sameParam(list, rawName, sourceKey)) delete current[name];
    });
    const sourceGone = sameParam(list, binding.source_raw_name, sourceKey);
    // 原来是按人员关联时，人员目标失效后留在「待关联人员」，不要落到全部游戏业务。
    const keepPersonLink = sourceGone && item.field_category === 'game_business' && binding.mode === 'by_person';
    return {
      ...item,
      default_value: null,
      selector_binding: {
        ...binding,
        mode: keepPersonLink ? 'by_person' : (sourceGone ? 'all' : binding.mode),
        source_raw_name: sourceGone ? '' : binding.source_raw_name,
        param_bindings: current,
      },
    };
  });
};

/**
 * 关联关系变化后重写已保存的 param_bindings。
 * 业务改成全部游戏业务、或人员被换掉/删掉时，账号上旧的 rtx 不能留着。
 */
export const syncSelectorBindings = <T extends LinkParam>(list: T[], clearValues = false): T[] => list.map((item) => {
  const binding = item.selector_binding;
  if (!binding || (item.field_category !== 'game_business' && item.field_category !== 'game_account')) return item;
  const current = { ...(binding.param_bindings || {}) };
  if (item.field_category === 'game_business') {
    if (binding.mode === 'by_person') {
      const person = findParam(list, binding.source_raw_name);
      if (person && isSinglePerson(person.field_category)) return item;
      const next = dropPersonBindings(current, list);
      if (binding.source_raw_name === '' && bindingsEqual(current, next)) return item;
      return {
        ...item,
        default_value: clearValues ? null : item.default_value,
        selector_binding: { ...binding, source_raw_name: '', param_bindings: next },
      };
    }
    const next = dropPersonBindings(current, list);
    if (binding.source_raw_name === '' && bindingsEqual(current, next)) return item;
    return {
      ...item,
      default_value: clearValues && !bindingsEqual(current, next) ? null : item.default_value,
      selector_binding: { ...binding, mode: 'all', source_raw_name: '', param_bindings: next },
    };
  }
  const source = findParam(list, binding.source_raw_name);
  if (!source || source.field_category !== 'game_business') {
    const next = dropPersonBindings(current, list);
    if (binding.source_raw_name) {
      Object.entries(next).forEach(([name, rawName]) => {
        if (rawName === binding.source_raw_name) delete next[name];
      });
    }
    if (!binding.source_raw_name && bindingsEqual(current, next)) return item;
    return {
      ...item,
      default_value: clearValues ? null : item.default_value,
      selector_binding: { ...binding, mode: 'all', source_raw_name: '', param_bindings: next },
    };
  }
  if (source.selector_binding?.mode === 'by_person') {
    const personRaw = source.selector_binding.source_raw_name || '';
    const next = dropPersonBindings(current, list, personRaw);
    if (bindingsEqual(current, next) && binding.mode === (personRaw ? 'by_person' : 'all')) return item;
    return {
      ...item,
      default_value: clearValues ? null : item.default_value,
      selector_binding: { ...binding, mode: personRaw ? 'by_person' : 'all', param_bindings: next },
    };
  }
  // 业务行保存后是「全部」，人员绑定只写在账号上。账号自己指向单选人员时要留下，否则候选查询会丢掉 rtx。
  const savedPerson = Object.values(current).find((rawName) => {
    const peer = findParam(list, rawName);
    return Boolean(peer && isSinglePerson(peer.field_category));
  }) || '';
  const next = dropPersonBindings(current, list, savedPerson);
  if (binding.mode === (savedPerson ? 'by_person' : 'all') && bindingsEqual(current, next)) return item;
  return {
    ...item,
    default_value: clearValues ? null : item.default_value,
    selector_binding: {
      ...binding,
      mode: savedPerson ? 'by_person' : 'all',
      param_bindings: next,
    },
  };
});

/**
 * 业务数据源没有参数，提交后的 param_bindings 是空的，「按人员」只留在账号的 rtx 上。
 * 再进编辑时按账号把业务还原成按人员筛选，避免两条业务都变成全部游戏业务。
 */
export const restoreBusinessLinks = <T extends LinkParam>(list: T[]): T[] => list.map((item) => {
  if (item.field_category !== 'game_business') return item;
  const binding = item.selector_binding;
  if (!binding || (binding.mode === 'by_person' && binding.source_raw_name)) return item;
  const persons = new Set<string>();
  list.forEach((account) => {
    if (account.field_category !== 'game_account' || !account.selector_binding) return;
    const values = Object.values(account.selector_binding.param_bindings || {});
    const pointsHere = values.some(rawName => findParam(list, rawName) === item)
      || findParam(list, account.selector_binding.source_raw_name) === item;
    if (!pointsHere) return;
    values.forEach((rawName) => {
      const peer = findParam(list, rawName);
      if (peer && isSinglePerson(peer.field_category)) persons.add(keyOf(peer));
    });
  });
  if (persons.size !== 1) return item;
  return {
    ...item,
    selector_binding: {
      ...binding,
      mode: 'by_person',
      source_raw_name: [...persons][0],
    },
  };
});

/**
 * 按当前关联和数据源 schema 重写 param_bindings。
 * 账号要带上 schema 里的全部上游字段，例如 gameid 指向业务、rtx 指向该业务关联的单选人员。
 */
export const refillParamBindings = <T extends LinkParam>(
  list: T[],
  schemaOf: (uid?: string) => DataSourceParameter[] | undefined,
): T[] => list.map((item) => {
  const binding = item.selector_binding;
  const uid = binding?.data_source_uid;
  if (!uid || (item.field_category !== 'game_business' && item.field_category !== 'game_account')) return item;
  const schema = schemaOf(uid);
  if (!schema?.length) return item;
  let personRaw = '';
  let platformRaw = '';
  if (item.field_category === 'game_business') {
    if (binding?.mode === 'by_person') {
      const person = findParam(list, binding.source_raw_name);
      if (person && isSinglePerson(person.field_category)) personRaw = outputRawName(person);
    }
  } else {
    const business = findParam(list, binding?.source_raw_name);
    if (!business || business.field_category !== 'game_business') return item;
    platformRaw = outputRawName(business);
    if (business.selector_binding?.mode === 'by_person') {
      const person = findParam(list, business.selector_binding.source_raw_name);
      if (person && isSinglePerson(person.field_category)) personRaw = outputRawName(person);
    }
  }
  const { bindings } = buildParamBindings(schema, {
    personRaw,
    platformRaw,
    timeRaw: timeRangeRawName(list, keyOf(item)),
  });
  if (bindingsEqual(binding?.param_bindings || {}, bindings)) return item;
  return {
    ...item,
    selector_binding: {
      ...binding,
      param_bindings: bindings,
    },
  };
});

/** 账号挂在「全部游戏业务」上时，不把人员当成前置，只按所选业务拉账号。 */
export const accountQueryBindings = (item: LinkParam, list: LinkParam[]) => {
  const bindings = { ...(item.selector_binding?.param_bindings || {}) };
  if (item.field_category !== 'game_account') return bindings;
  const source = findParam(list, item.selector_binding?.source_raw_name);
  // 保存后业务自己的绑定是空的，「按人员」记在账号上。账号已是 by_person 时人员参数要留下。
  if (source?.selector_binding?.mode === 'by_person' || item.selector_binding?.mode === 'by_person') return bindings;
  Object.entries(bindings).forEach(([name, rawName]) => {
    const peer = findParam(list, rawName);
    if (isPersonCategory(peer?.field_category)) delete bindings[name];
  });
  return bindings;
};

/**
 * 候选查询只传当前数据源 param_bindings 里声明的参数名，值用对应工具字段的当前值，保留原始类型。
 * 没有声明依赖时 params 为空对象。工具字段名不放进这次查询。
 */
export const candidateParams = (item: LinkParam, list: LinkParam[]) => (
  dependencyParams(accountQueryBindings(item, list), list)
);

export const businessParams = (list: LinkParam[], exceptKey?: string) => list.filter(item => item.field_category === 'game_business' && keyOf(item) !== exceptKey);

export const bindingPending = (item: LinkParam, list: LinkParam[]) => {
  if (item.field_category !== 'game_business' && item.field_category !== 'game_account') return false;
  const source = item.selector_binding?.source_raw_name;
  if (item.field_category === 'game_business' && item.selector_binding?.mode !== 'by_person') return false;
  if (!source) return true;
  const found = findParam(list, source);
  if (!found) return true;
  if (item.field_category === 'game_business') return !isSinglePerson(found.field_category);
  return found.field_category !== 'game_business';
};

export const businessGate = (item: LinkParam, list: LinkParam[]) => {
  if (item.field_category !== 'game_business' || item.selector_binding?.mode !== 'by_person') {
    return { disabled: false, tip: '' };
  }
  const source = findParam(list, item.selector_binding?.source_raw_name);
  if (source && !isSinglePerson(source.field_category)) {
    return { disabled: true, tip: '不支持多选人员选择器' };
  }
  const count = personCount(source?.value ?? source?.default_value);
  if (count !== 1) {
    return { disabled: true, tip: '请先选择人员' };
  }
  return { disabled: false, tip: '' };
};

export const accountGate = (item: LinkParam, list: LinkParam[]) => {
  if (item.field_category !== 'game_account') return { disabled: false, tip: '' };
  const source = findParam(list, item.selector_binding?.source_raw_name);
  const businessValue = source?.value ?? source?.default_value;
  if (!source) {
    return { disabled: true, tip: '待关联业务' };
  }
  if (businessValue === '' || businessValue === null || businessValue === undefined) {
    return { disabled: true, tip: '请先选择游戏业务' };
  }
  if (source.selector_binding?.mode === 'by_person') {
    const person = findParam(list, source.selector_binding.source_raw_name);
    if (person && !isSinglePerson(person.field_category)) {
      return { disabled: true, tip: '不支持多选人员选择器' };
    }
    if (personCount(person?.value ?? person?.default_value) !== 1) {
      return { disabled: true, tip: '请先选择人员' };
    }
  }
  return { disabled: false, tip: '' };
};

export const emptyCandidateText = (item: LinkParam) => {
  if (item.field_category === 'game_business' && item.selector_binding?.mode === 'by_person') {
    return '暂无该人员关联的游戏业务';
  }
  if (item.field_category === 'game_account' && item.selector_binding?.mode === 'by_person') {
    return '暂无该人员在所选游戏业务下的账号';
  }
  if (item.field_category === 'game_account') return '暂无该游戏业务下的账号';
  return '暂无游戏业务';
};

const clearValue = <T extends LinkParam>(item: T): T => ({
  ...item,
  value: null,
  default_value: null,
});

export const clearDownstream = <T extends LinkParam>(list: T[], changedKey: string): T[] => {
  const changed = list.find(item => keyOf(item) === changedKey);
  if (!changed) return list;
  const dropBusiness = new Set<string>();
  if (isPersonCategory(changed.field_category)) {
    list.forEach((item) => {
      if (item.field_category === 'game_business' && item.selector_binding?.source_raw_name === changedKey) {
        dropBusiness.add(keyOf(item));
      }
    });
  }
  if (changed.field_category === 'game_business') dropBusiness.add(changedKey);
  return list.map((item) => {
    if (dropBusiness.has(keyOf(item)) && keyOf(item) !== changedKey) return clearValue(item);
    if (item.field_category === 'game_account' && dropBusiness.has(item.selector_binding?.source_raw_name || '')) {
      return clearValue(item);
    }
    return item;
  });
};

export const enforceVisibleDownstream = <T extends LinkParam>(list: T[]): T[] => list.map((item) => {
  if (item.field_category !== 'game_business' && item.field_category !== 'game_account') return item;
  const source = findParam(list, item.selector_binding?.source_raw_name);
  if (source && isVisible(source) && !isVisible(item)) {
    return { ...item, is_show: typeof item.is_show === 'string' ? 'true' : true };
  }
  return item;
});

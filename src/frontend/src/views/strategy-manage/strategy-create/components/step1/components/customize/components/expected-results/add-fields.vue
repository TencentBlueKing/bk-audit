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
  <bk-popover
    ref="popoverRef"
    ext-cls="field-custom-popover"
    height="500"
    :is-show="isShow"
    theme="light"
    trigger="manual"
    width="auto"
    @after-hidden="handleAfterHidden">
    <div
      class="add-field-btn"
      @click="handleShowPop">
      <audit-icon
        type="add" />
    </div>
    <template #content>
      <div class="add-field-pop-content">
        <div
          class="flex"
          style="flex: 1; min-height: 0;">
          <div class="field-pop-select">
            <!-- 搜索框 -->
            <div class="field-pop-select-search">
              <bk-input
                v-model="searchKey"
                behavior="simplicity"
               
                :placeholder="t('请输入关键字')" style="margin-bottom: var(--bk-theme-space-8)">
                <template #prefix>
                  <span class="input-icon">
                    <audit-icon type="search1" />
                  </span>
                </template>
              </bk-input>
            </div>
            <div class="field-pop-select-list">
              <scroll-faker v-if="renderFieldList.length">
                <div v-if="isEdit">
                  <div
                    v-for="(item, index) in renderFieldList"
                    :key="index"
                    class="field-pop-select-item">
                    <div style="display: flex; align-items: center;">
                      <bk-checkbox-group>
                        <bk-checkbox
                          :checked="isEdit"
                          :disabled="isEdit"
                          @change="() => handleSelectField()">
                          <div style="display: flex; align-items: center">
                            <audit-icon
                              style="margin-right: 4px;font-size: 14px;"
                              svg
                              :type="item.spec_field_type" />
                            <span
                              v-if="configType === 'LinkTable'"
                              style="color: var(--bk-theme-color-brand-2);">{{ item.table }}.</span>
                            <span>{{ item?.display_name.replace(/\(.*?\)/g, '').trim() }}</span>
                          </div>
                        </bk-checkbox>
                      </bk-checkbox-group>
                    </div>
                    <div style="margin-right: 5px;margin-left: 5px;">
                      <span v-if="'self_name' in item">{{ item.self_name }} / {{ item.self_key_name }}</span>
                      <span v-else>{{ item.raw_name }}
                        <span
                          v-for="key in item.keys"
                          :key="key">/ {{ key }}</span>
                      </span>
                    </div>
                  </div>
                </div>
                <node-select
                  v-else
                  :key="tableFieldsSign"
                  ref="nodeSelectRef"
                  :config-data="localTableFields"
                  :config-type="configType"
                  :expected-result-list="props.expectedResultList"
                  :search-key="searchKey"
                  @handle-node-checked="onHandleNodeChecked" />
              </scroll-faker>
              <bk-exception
                v-else-if="isSearching"
                scene="part"
                style="height: 200px;padding-top: 40px;"
                type="search-empty">
                <div>
                  <div class="field-pop-empty-title">
                    {{ t('搜索结果为空') }}
                  </div>
                  <div class="field-pop-empty-desc">
                    {{ t('可以尝试调整关键词') }} {{ t('或') }}
                    <bk-button
                      text
                      theme="primary"
                      @click="handleClearSearch">
                      {{ t('清空搜索条件') }}
                    </bk-button>
                  </div>
                </div>
              </bk-exception>
              <bk-exception
                v-else
                class="exception-part"
                scene="part"
                type="empty">
                {{ t('暂无数据') }}
              </bk-exception>
            </div>
          </div>
          <div class="field-pop-radio">
            <div class="field-pop-title">
              {{ t('预期结果') }}
            </div>
            <table class="field-pop-radio-table-head">
              <thead class="field-pop-radio-table-head">
                <tr>
                  <th>
                    <span>{{ t('字段名') }}</span>
                  </th>
                  <th>
                    <span
                      v-bk-tooltips="{
                        content: t('指合并同类数据，计算总和、平均等统计值；同时选择多个字段时，可用聚合算法是最小公集。')
                      }"
                      class="field-pop-dashed">
                      {{ t('聚合算法') }}
                    </span>
                    <bk-popover
                      ref="commAggRef"
                      allow-html
                      boundary="parent"
                      content="#hidden_pop_content"
                      ext-cls="comm-agg-pop"
                      placement="bottom"
                      theme="light"
                      trigger="click"
                      width="150">
                      <audit-icon
                        v-bk-tooltips="{
                          content: t('批量设置聚合算法')
                        }"
                        style="margin-left: var(--bk-theme-space-4); color: var(--bk-theme-color-brand-2);"
                        type="edit-fill" />
                    </bk-popover>
                    <div style="display: none">
                      <div id="hidden_pop_content">
                        <div
                          v-for="(item, index) in commonAggs"
                          :key="index"
                          class="common-agg-item"
                          :class="[item.disabled ? 'is-disabled' : '']"
                          @click="handleCommonAggClick(item)">
                          {{ item.label }}
                        </div>
                      </div>
                    </div>
                  </th>
                  <th>
                    <span
                      v-bk-tooltips="{
                        content: t('字段别名类似 SQL 中的 `字段名 AS 字段别名`，设置后将改变数据入库后的原始字段名，请谨慎使用')
                      }"
                      class="field-pop-dashed">
                      {{ t('字段别名') }}
                    </span>
                  </th>
                </tr>
              </thead>
            </table>
            <div
              v-if="tableData.length"
              style="height: 370px;">
              <scroll-faker>
                <table class="field-pop-radio-table-body">
                  <tbody v-if="tableData.length">
                    <tr
                      v-for="(item, index) in tableData"
                      :key="index">
                      <td class="field-name-cell">
                        <div class="table-field">
                          <tool-tip-text :data="item.raw_name" />
                          <span v-if="item?.keys && item?.keys.length > 0">
                            <span
                              v-for="(field, fieldIndex) in item.keys"
                              :key="fieldIndex">
                              <span class="subscript">/</span>
                              <span>{{ field }}</span>
                            </span>
                          </span>
                        </div>
                      </td>
                      <td class="field-edit-cell">
                        <bk-select
                          v-model="item.aggregate"
                          :allow-empty-values="allowEmptyAggregateValues"
                          :popover-options="{ boundary: 'parent'}"
                          @change="(val: string) => handleAggregateChange(val, item)">
                          <bk-option
                            v-for="aggItem in item.aggregateList"
                            :key="String(aggItem.value)"
                            :disabled="aggItem.disabled"
                            :label="aggItem.label"
                            :value="aggItem.value" />
                        </bk-select>
                      </td>
                      <td class="field-edit-cell">
                        <bk-input
                          v-model="item.display_name"
                          behavior="simplicity"
                          :class="{
                            'is-duplicate': item.isDuplicate,
                            'is-invalid': !fieldComplianceMap.get(`${item.table}_${item.raw_name}`)
                          }"
                          @change="(val: string) => handleInputChange(val, item)">
                          <template
                            v-if="item.isDuplicate"
                            #suffix>
                            <span class="duplicate-icon">
                              {{ t('重复') }}
                            </span>
                          </template>
                          <template
                            v-else-if="!fieldComplianceMap.get(`${item.table}_${item.raw_name}`)"
                            #suffix>
                            <span
                              v-bk-tooltips="{
                                content: t('不能为空，且不超过50个字符')
                              }"
                              class="invalid-icon">
                              {{ t('输入不合法') }}
                            </span>
                          </template>
                        </bk-input>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </scroll-faker>
            </div>
            <div v-else>
              <bk-exception
                class="exception-part"
                scene="part"
                type="empty">
                {{ t('暂无数据') }}
              </bk-exception>
            </div>
          </div>
        </div>
        <div class="field-pop-bth">
          <bk-button
           
            :disabled="!tableData.length || exist || isTableAggregate || hasInvalidFields"
            size="small"
            theme="primary"
            @click="handleAddField" style="margin-right: var(--bk-theme-space-8)">
            {{ t('确定') }}
          </bk-button>
          <bk-button
            size="small"
            @click="handleCancel">
            {{ t('取消') }}
          </bk-button>
        </div>
      </div>
    </template>
  </bk-popover>
</template>
<script setup lang="tsx">
  import _ from 'lodash';
  import { computed, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  import DatabaseTableFieldModel from '@model/strategy/database-table-field';

  import useDebouncedRef from '@hooks/use-debounced-ref';

  import { encodeRegexp } from '@utils/assist';

  import nodeSelect from './tree.vue';

  import ToolTipText from '@/components/show-tooltips-text/index.vue';

  // 扩展DatabaseTableFieldModel类型，添加aggregateList属性
  interface ExDatabaseTableFieldModel extends DatabaseTableFieldModel {
    aggregateList: Record<string, any>[];
    isDuplicate: boolean;
    display_name: string;
    keys?: string[];
    self_key_name?: string;
    self_name?: string;
  }
  interface NodeSelectComponent {
    handleSearch: (data: string) => void;  // 根据你的实际参数类型调整
  }
  interface Emits {
    (e: 'addExpectedResult', item: DatabaseTableFieldModel, index?: number): void;
    /** 「+」弹窗确认：右侧含回显项，整表覆盖避免重复 push */
    (e: 'syncExpectedResult', items: Array<DatabaseTableFieldModel>): void;
  }
  interface Props {
    aggregateList: Array<Record<string, any>>
    expectedResultList: Array<DatabaseTableFieldModel & { keys?: string[] }>
    tableFields: Array<DatabaseTableFieldModel>
    configType: string,
  }
  interface Expose {
    handleEditShowPop: (index: number) => void,
    handleEditNode: (node: Record<string, any>) =>void
  }

  const props = defineProps<Props>();
  const emits = defineEmits<Emits>();
  const nodeSelectRef = ref<NodeSelectComponent | null>(null);
  const editNode = ref();
  const isEdit = defineModel<boolean>({
    required: true,
  });
  const { t } = useI18n();

  // bk-select 无法正确回显 null，「不聚合」在弹窗内用空字符串作为选项值
  const NO_AGGREGATE_VALUE = '';
  // 允许空字符串作为合法选项，否则会显示「请选择」
  const allowEmptyAggregateValues = [NO_AGGREGATE_VALUE, null];
  const toSelectAggregate = (value: unknown) => (
    value === null || value === undefined ? NO_AGGREGATE_VALUE : value
  );
  const fromSelectAggregate = (value: unknown) => (
    value === NO_AGGREGATE_VALUE || value === null || value === undefined ? null : value
  );
  const isNoAggregateOption = (item: Record<string, any>) => (
    item.value === NO_AGGREGATE_VALUE
    || item.value === null
    || item.value === undefined
    || item.label === t('不聚合')
  );

  const isShow = ref(false);
  const editIndex = ref(-1);
  const commAggRef = ref<{
    hide:() => void;
  } | null>(null);
  const localTableFields = ref<Array<ExDatabaseTableFieldModel>>([]);
  // const formData = ref<DatabaseTableFieldModel>(new DatabaseTableFieldModel());
  const isSearching = ref(false);
  const tableData = ref<Array<ExDatabaseTableFieldModel>>([]);
  const exist = ref(false);

  // 用于跟踪每个字段的合规状态，避免在item中添加属性
  const fieldComplianceMap = ref<Map<string, boolean>>(new Map());

  const searchKey = useDebouncedRef('');

  const tableFieldsSign = computed(() => (props.tableFields || [])
    .map(item => `${item.raw_name || ''}:${item.table || ''}`)
    .join('|'));

  // 检查是否有不合规的字段
  const hasInvalidFields = computed(() => Array.from(fieldComplianceMap.value.values()).some(isValid => !isValid));

  // 输入合规性检查函数
  const validateInput = (value: string): boolean => {
    if (!value || value.trim().length === 0) {
      return false; // 空值不合规
    }

    // 检查长度限制（例如：最大50个字符）
    if (value.length > 50) {
      return false;
    }

    return true; // 合规
  };

  const renderFieldList = computed(() => localTableFields.value.reduce((result, item) => {
    const reg = new RegExp(encodeRegexp(searchKey.value), 'i');
    if (reg.test(item.raw_name) || reg.test(item.display_name)) {
      result.push(item);
    }
    isSearching.value = true;
    return result;
  }, [] as Array<ExDatabaseTableFieldModel>));

  const fieldAggregateMap = {
    string: ['COUNT', 'DISCOUNT'],
    text: ['COUNT', 'DISCOUNT'],
    double: ['SUM', 'AVG', 'MIN', 'MAX', 'COUNT'],
    float: ['SUM', 'AVG', 'MIN', 'MAX', 'COUNT'],
    int: ['SUM', 'AVG', 'MIN', 'MAX', 'COUNT'],
    long: ['SUM', 'AVG', 'MIN', 'MAX', 'COUNT'],
    timestamp: ['COUNT', 'MIX', 'MAX'],
  };

  // 计算公共聚合算法
  const commonAggs = computed(() => props.aggregateList
    .filter(agg => tableData.value
      .every(field => field.aggregateList
        .some(item => item.value === toSelectAggregate(agg.value))))
    .map(agg => ({
      ...agg,
      value: toSelectAggregate(agg.value),
      disabled: tableData.value
        .some(field => field.aggregateList
          .find(item => item.value === toSelectAggregate(agg.value))?.disabled),
    })) as Array<{
      label: string,
      value: string,
      disabled: boolean,
    }>);

  // 处理公共聚合算法点击
  const handleCommonAggClick = (item: Record<string, any>) => {
    if (!item.disabled) {
      tableData.value = tableData.value.map(field => ({
        ...field,
        aggregate: toSelectAggregate(item.value),
      }));
    }
    commAggRef.value?.hide();
  };

  const handleClearSearch = () => {
    searchKey.value = '';
    isSearching.value = false;
  };

  const handleShowPop = () => {
    isEdit.value = false;
    isShow.value = !isShow.value;
  };

  // 生成可用聚合算法列表
  const createAggregateList = (field: ExDatabaseTableFieldModel) => {
    const typeAggs = fieldAggregateMap[field.field_type as keyof typeof fieldAggregateMap] || [];
    const baseList = props.aggregateList.filter(item => (
      typeAggs.includes(item.value) || isNoAggregateOption(item)
    ));

    // 检测重复聚合算法（排除当前字段自身已占用的同聚合，避免回显时把当前项禁用）
    const existingAggregates = new Set(props.expectedResultList
      .filter(item => `${item.table}${item.raw_name}` === `${field.table}${field.raw_name}`
        && toSelectAggregate(item.aggregate) !== toSelectAggregate(field.aggregate))
      .map(item => toSelectAggregate(item.aggregate)));

    // 禁用已存在的选项；不聚合统一用空字符串，避免 bk-select 无法回显 null
    return baseList.map<Record<string, any>>(item => ({
      ...item,
      value: toSelectAggregate(item.value),
      disabled: existingAggregates.has(toSelectAggregate(item.value)),
    }));
  };

  // 处理字段数据
  const processField = (field: ExDatabaseTableFieldModel) => {
    // 创建新对象避免参数修改
    const processedField = {
      ...field,
      aggregateList: createAggregateList(field),
      // 编辑回显：null/undefined 映射为不聚合占位值
      aggregate: toSelectAggregate(field.aggregate ? field.aggregate : null),
    };

    // 新增字段时默认「不聚合」
    if (!isEdit.value && processedField.aggregate === NO_AGGREGATE_VALUE) {
      const noAggregate = processedField.aggregateList.find(item => (
        !item.disabled && isNoAggregateOption(item)
      ));
      processedField.aggregate = noAggregate?.value
        ?? processedField.aggregateList.find(item => !item.disabled)?.value
        ?? NO_AGGREGATE_VALUE;
    }

    // 字段别名：编辑 / 「+」回显已有项保留别名；新勾选才按字段名生成
    const fieldKeys = Array.isArray(field.keys) ? field.keys.filter(Boolean).join('/') : '';
    const isEchoedExpected = !isEdit.value && props.expectedResultList.some((item) => {
      const itemKeys = Array.isArray(item.keys) ? item.keys.filter(Boolean).join('/') : '';
      return item.table === field.table
        && item.raw_name === field.raw_name
        && itemKeys === fieldKeys;
    });

    let displayName: string;
    if (isEdit.value) {
      if ('textValue' in field) {
        processedField.display_name = field.textValue as string;
      }
      displayName = processedField.display_name;
    } else if (isEchoedExpected && field.display_name) {
      // #44：打开 + 回显时不要覆盖策略里已有别名
      processedField.display_name = field.display_name;
      const echoFieldKey = `${processedField.table}_${processedField.raw_name}`;
      fieldComplianceMap.value.set(echoFieldKey, validateInput(processedField.display_name));
      return {
        ...processedField,
        aggregateList: processedField.aggregateList,
      };
    } else {
      displayName = `${processedField.raw_name}${processedField.aggregate ? `_${processedField.aggregate}` : ''}`;
    }

    // 统计重复别名(包含已存在的和当前已选的)
    const allDisplayNames = [
      ...props.expectedResultList,
      ...tableData.value,
    ];
    // 编辑模式下排除当前字段自身
    // eslint-disable-next-line max-len
    const filteredDisplayNames = allDisplayNames.filter(item => !(item.table === field.table && item.raw_name === field.raw_name));


    const displayNameCount = filteredDisplayNames.reduce<Record<string, number>>(
      (acc, cur) => ({ ...acc, [cur.display_name]: (acc[cur.display_name] || 0) + 1 }),
      {},
    );

    // 生成最终字段别名
    if (props.configType === 'LinkTable') {
      processedField.display_name = `${processedField.table}.${displayName}`;
    } else {
      processedField.display_name = displayNameCount[displayName] >= 1
        ? `${processedField.table}.${displayName}`
        : displayName;
    }

    // 初始化合规状态
    const fieldKey = `${processedField.table}_${processedField.raw_name}`;
    const isValid = validateInput(processedField.display_name);
    fieldComplianceMap.value.set(fieldKey, isValid);

    return {
      ...processedField,
      aggregateList: processedField.aggregateList,
    };
  };

  // 选择字段
  const handleSelectField = () => {
    localTableFields.value = [editNode.value];
    tableData.value = [editNode.value].map(field => processField(field));
  };
  const onHandleNodeChecked = (node: Array<ExDatabaseTableFieldModel>) => {
    tableData.value = node.map(field => processField(field));
  };
  // 聚合算法变更时动态更新显示名后缀
  const handleAggregateChange = (val: string, currentItem: ExDatabaseTableFieldModel) => {
    // 判断当前显示名是否已经带有后缀，去除旧后缀
    // eslint-disable-next-line no-param-reassign
    const baseName = currentItem.display_name.replace(/(_[A-Z]+)?$/, '');
    // 拼接新后缀（空字符串表示不聚合）
    if (val && val !== NO_AGGREGATE_VALUE) {
      // eslint-disable-next-line no-param-reassign
      currentItem.display_name = `${baseName}_${val}`;
    } else {
      // eslint-disable-next-line no-param-reassign
      currentItem.display_name = baseName;
    }
    // 触发重复校验
    handleInputChange(currentItem.display_name, currentItem);
  };

  // 修改显示名
  const handleInputChange = (value: string, currentItem: ExDatabaseTableFieldModel) => {
    if (!value) return;

    // 生成字段的唯一标识符
    const fieldKey = `${currentItem.table}_${currentItem.raw_name}`;

    // 1. 合规性检查
    const isValid = validateInput(value);
    fieldComplianceMap.value.set(fieldKey, isValid);

    // 合并所有显示名(包括已存在的和当前已选的)
    const allDisplayNames = [
      ...props.expectedResultList,
      ...tableData.value,
    ];

    // 2. 检查当前字段是否重复(排除自身)
    // eslint-disable-next-line max-len
    const filteredDisplayNames = allDisplayNames.filter(d => !(d.table === currentItem.table && d.raw_name === currentItem.raw_name));
    // eslint-disable-next-line no-param-reassign
    currentItem.isDuplicate = filteredDisplayNames.some(d => d.display_name === value);

    // 3. 检查其他字段是否与当前字段重复
    tableData.value.forEach((item) => {
      if (item !== currentItem && item.display_name === value) {
        // eslint-disable-next-line no-param-reassign
        item.isDuplicate = true;
      } else if (item !== currentItem) {
        // 重新检查该字段是否与其他字段重复
        const otherFiltered = allDisplayNames.filter(d => !(d.table === item.table && d.raw_name === item.raw_name));
        // eslint-disable-next-line no-param-reassign
        item.isDuplicate = otherFiltered.some(d => d.display_name === item.display_name);
      }
    });

    exist.value = tableData.value.some(item => item.isDuplicate);
  };

  const reset = () => {
    searchKey.value = '';
    isSearching.value = false;
    isEdit.value = false;
    editIndex.value = -1;
    // 重置tableData
    tableData.value = [];
    // 清理合规性状态
    fieldComplianceMap.value.clear();
  };

  const handleAfterHidden = (value: { isShow: boolean}) => {
    isShow.value = value.isShow;
    reset();
  };

  const handleCancel = () => {
    isShow.value = false;
    reset();
  };

  const handleAddField = () => {
    if (!isEdit.value) {
      const items = tableData.value.map((item) => {
        // 过滤不需要的属性；提交时把不聚合占位值还原为 null
        // eslint-disable-next-line @typescript-eslint/no-unused-vars
        const { isDuplicate, aggregateList, ...pureItem } = item;
        return {
          ...pureItem,
          aggregate: fromSelectAggregate(pureItem.aggregate),
        };
      });
      emits('syncExpectedResult', items);
    } else {
      // 处理编辑模式
      const [currentItem] = tableData.value;
      if (currentItem) {
        // 过滤不需要的属性
        // eslint-disable-next-line @typescript-eslint/no-unused-vars
        const { isDuplicate, aggregateList, ...pureItem } = currentItem;
        emits('addExpectedResult', {
          ...pureItem,
          aggregate: fromSelectAggregate(pureItem.aggregate),
        }, editIndex.value);
      }
    }

    handleCancel();
  };

  watch(() => props.tableFields, (data) => {
    localTableFields.value = data.map(item => ({
      ...item,
      aggregateList: _.cloneDeep(props.aggregateList),
      isDuplicate: false,
    }));
    if (isEdit.value) {
      handleSelectField();
    }
  }, {
    immediate: true,
    deep: true,
  });

  watch(() => searchKey.value, (data) => {
    setTimeout(() => {
      if (nodeSelectRef.value) {
        nodeSelectRef.value.handleSearch(data);
      }
    }, 200);
  });
  const isTableAggregate = ref(false);
  watch(() => tableData.value, (data) => {
    // 空字符串表示「不聚合」，不算未选择；仅 undefined/null 视为未填
    const hasEmptyAggregate = data.some(item => item.aggregate === undefined || item.aggregate === null);

    // 设置isTableAggregate的值
    isTableAggregate.value = hasEmptyAggregate;
  }, { deep: true });

  defineExpose<Expose>({
    handleEditShowPop: (index: number) => {
      isShow.value = true;
      editIndex.value = index;
      // 确保编辑单条时右侧立即回显（不依赖 tableFields watch 时序）
      if (editNode.value) {
        handleSelectField();
      }
    },
    handleEditNode: (node: Record<string, any>) => {
      editNode.value = node;
    },
  });
</script>
<style scoped lang="postcss">
  .add-field-btn {
    display: flex;
    width: 26px;
    height: 26px;
    margin: var(--bk-theme-space-4) 0;
    font-size: 16px;
    color: var(--bk-theme-color-brand-2);
    cursor: pointer;
    background: var(--bk-theme-fill-selected);
    border-radius: var(--bk-theme-tag-radius);
    justify-content: center;
    align-items: center;

    &:hover {
      color: var(--bk-theme-surface-default);
      background: var(--bk-theme-color-brand-2);
    }
  }

  .add-field-pop-content {
    display: flex;
    height: 100%;
    overflow: hidden;
    border-radius: var(--bk-theme-card-radius);
    flex-direction: column;

    .field-pop-select {
      display: flex;
      width: auto;
      height: 100%;
      min-width: 350px;
      flex-direction: column;

      .input-icon {
        display: flex;
        padding-left: var(--bk-theme-space-8);
        font-size: 16px;
        color: var(--bk-theme-border-strong);
        align-items: center;
        justify-content: center;
      }

      .field-pop-select-search {
        padding-top: var(--bk-theme-space-8);

        :deep(.bk-input.is-simplicity),
        :deep(.bk-input.is-simplicity:hover:not(.is-disabled)),
        :deep(.bk-input.is-focused:not(.is-readonly).is-simplicity) {
          position: relative;
          border-right-width: 0;
          border-bottom-color: transparent;
          border-left-width: 0;
        }

        :deep(.bk-input.is-simplicity)::after {
          position: absolute;
          right: var(--bk-theme-space-12);
          bottom: 0;
          left: var(--bk-theme-space-12);
          height: 1px;
          pointer-events: none;
          content: '';
          background: var(--bk-theme-border-weak);
        }

        :deep(.bk-input.is-focused:not(.is-readonly).is-simplicity)::after {
          background: var(--bk-theme-color-brand-2);
        }
      }

      .field-pop-select-list {
        height: 100%;
        overflow: auto;

        .field-pop-select-item {
          display: flex;
          min-height: 32px;
          padding: 0 var(--bk-theme-space-12);
          line-height: 32px;
          justify-content: space-between;
          align-items: center;
          box-sizing: border-box;
          cursor: pointer;

          &:hover {
            background-color: var(--bk-theme-surface-subtle);
          }
        }

        .select-item-active {
          color: var(--bk-theme-color-brand-2);
          background: var(--bk-theme-fill-selected);
        }

        .field-pop-empty-title {
          color: var(--bk-theme-text-default);
        }

        .field-pop-empty-desc {
          margin-top: var(--bk-theme-space-8);
          color: var(--bk-theme-text-weak);
        }

        .select-item-disabled {
          color: var(--bk-theme-text-disabled);
          cursor: not-allowed;
        }
      }
    }

    .field-pop-radio {
      flex: none;
      padding: var(--bk-theme-space-16);
      background: var(--bk-theme-surface-subtle);

      .field-pop-title {
        margin-bottom: var(--bk-theme-space-12);
        font-weight: 700;
        color: var(--bk-theme-text-strong);
      }

      .field-pop-dashed {
        border-bottom: var(--bk-theme-cell-tip-underline);
      }

      .field-name-cell {
        background-color: var(--bk-theme-surface-soft);
      }

      .field-edit-cell {
        background-color: var(--bk-theme-surface-default);
      }

      :deep(.field-pop-radio-table-head) {
        width: 100%;
        border-collapse: collapse;

        th,
        td {
          padding: var(--bk-theme-space-8);
          border: none;
          border-bottom: 1px solid var(--bk-theme-border-default);
        }

        th {
          color: var(--bk-theme-table-header-text);
          text-align: left;
          background-color: var(--bk-theme-surface-soft);
        }
      }

      :deep(.field-pop-radio-table-body) {
        width: 100%;
        border-collapse: collapse;

        .table-field {
          width: 180px;
          padding-left: var(--bk-theme-space-8);
          overflow-wrap: break-word;
        }

        th,
        td {
          padding: 0;
          border: none;
          border-bottom: 1px solid var(--bk-theme-border-default);
        }

        th:not(:last-child),
        td:not(:last-child) {
          border-right: 1px solid var(--bk-theme-border-default);
        }

        tr:last-child td {
          border-bottom: none;
        }

        .is-duplicate {
          position: relative;

          input {
            background-color: var(--bk-theme-fill-danger);
          }

          .duplicate-icon {
            position: absolute;
            top: 15px;
            right: 10px;
            padding: var(--bk-theme-space-2);
            font-size: 10px;
            color: var(--bk-theme-status-danger-text);
            background: var(--bk-theme-status-danger-bg);
            border-radius: var(--bk-theme-tag-radius);
          }
        }

        .is-invalid {
          position: relative;

          input {
            background-color: var(--bk-theme-fill-warn);
            border-color: var(--bk-theme-color-warn-2);
          }

          .invalid-icon {
            position: absolute;
            top: 15px;
            right: 10px;
            padding: var(--bk-theme-space-2);
            font-size: 10px;
            color: var(--bk-theme-status-warn-text);
            background: var(--bk-theme-color-warn-5);
            border-radius: var(--bk-theme-tag-radius);
          }
        }

        .bk-input--default {
          height: 42px;
          border: none;

          /* 预留透明边框，hover/focus 只改颜色，避免 1px 边框增宽导致抖动 */
          .bk-input--text {
            border: 1px solid transparent;
            box-sizing: border-box;

            &:hover {
              border-color: var(--bk-theme-color-brand-4);
            }

            &:focus {
              border-color: var(--bk-theme-color-brand-2);
            }
          }
        }
      }
    }

    .field-pop-bth {
      display: flex;
      height: 42px;
      padding: 0 var(--bk-theme-space-16);
      background: var(--bk-theme-surface-subtle);
      border-top: 1px solid var(--bk-theme-border-default);
      box-shadow: none;
      align-items: center;
      justify-content: flex-end;
    }
  }
</style>
<style scoped>
.field-custom-popover {
  padding: 0 !important;
}

.comm-agg-pop {
  padding: var(--bk-theme-space-4) 0 !important;

  .common-agg-item {
    position: relative;
    display: flex;
    min-height: 32px;
    padding: 0 var(--bk-theme-space-12);
    overflow: hidden;
    color: var(--bk-theme-text-default);
    text-align: left;
    text-overflow: ellipsis;
    white-space: nowrap;
    cursor: pointer;
    user-select: none;
    align-items: center;

    &:hover {
      background-color: var(--bk-theme-surface-subtle);
    }
  }

  .is-disabled {
    color: var(--bk-theme-text-disabled);
    cursor: not-allowed;
    background-color: transparent;
  }
}

.subscript {
  margin-right: var(--bk-theme-space-4);
  margin-left: var(--bk-theme-space-4);
  font-weight: 700;
  color: var(--bk-theme-text-strong);
  text-align: center;
}
</style>

<style lang="postcss">
/* 浮层挂到 body，scoped 选择器带不上 data-v。外壳按气泡：中灰描边 + 气泡阴影，不用卡片阴影。 */
.bk-popover.bk-pop2-content.field-custom-popover[data-theme^='light'] {
  padding: 0 !important;
  color: var(--bk-theme-text-default);
  background-color: var(--bk-theme-surface-default);
  border: 1px solid var(--bk-theme-border-default);
  border-radius: var(--bk-theme-overlay-radius);
  box-shadow: var(--bk-theme-shadow-popover) !important;

  /* 浮层挂到 body，scoped 宽度带不上。右侧保持原来的列宽总和，三列均分，不再跟着页面拉满。 */
  .add-field-pop-content {
    width: max-content;
    max-width: none;
  }

  .field-pop-select {
    flex: none;
    width: auto;
    min-width: 350px;
  }

  .field-pop-radio {
    flex: none;
    box-sizing: border-box;
    width: 563px;
  }

  .field-pop-radio-table-head,
  .field-pop-radio-table-body {
    width: 100%;
    table-layout: fixed;
    border-collapse: collapse;
  }

  .field-pop-radio-table-head th,
  .field-pop-radio-table-body td {
    width: 33.33%;
  }
}

.bk-popover.bk-pop2-content.comm-agg-pop[data-theme^='light'] {
  color: var(--bk-theme-text-default);
  background-color: var(--bk-theme-surface-default);
  border: 1px solid var(--bk-theme-border-default);
  border-radius: var(--bk-theme-overlay-radius);
  box-shadow: var(--bk-theme-shadow-popover) !important;
}
</style>

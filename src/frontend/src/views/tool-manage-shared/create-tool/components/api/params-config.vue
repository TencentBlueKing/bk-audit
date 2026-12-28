<!-- eslint-disable vue/no-template-shadow -->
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
  <div class="params-box bk-theme-form--inline">
    <bk-form-item
      label-width="160">
      <div
        ref="renderFieldRef"
        class="render-field"
        :class="{
          'is-scrollable-left': stickyScrollLeft,
          'is-scrollable-right': stickyScrollRight,
        }"
        @scroll="syncStickyColumns">
        <div class="params-table-track">
        <div class="field-header-row">
          <div
            class="field-value is-required"
>
            {{ t('参数名') }}
          </div>
          <div
            class="field-value"
>
            {{ t('显示名') }}
          </div>
          <div
            class="field-value"
>
            <span
              v-bk-tooltips="{ content: positionContentText}"
              class="underline-dashed">
              {{ t('传参方式') }}
            </span>
          </div>
          <div
            class="field-value"
>
            <span
              v-bk-tooltips="{ content: t('在接口调试页，鼠标移入label，即可显示参数说明') }"
              class="underline-dashed">
              {{ t('参数说明') }}
            </span>
          </div>
          <div
            class="field-value"
>
            {{ t('是否必填') }}
            <bk-popover
              ref="requiredListRef"
              allow-html
              content="#hidden_pop_content"
              ext-cls="field-required-pop"
              placement="top"
              theme="light"
              trigger="click"
              width="100">
              <audit-icon
                style="margin-left: 4px; font-size: 16px;color: #3a84ff; cursor: pointer;"
                type="piliangbianji" />
            </bk-popover>
            <div style="display: none">
              <div id="hidden_pop_content">
                <div
                  v-for="(item, index) in requiredList"
                  :key="index"
                  class="field-required-item"
                  @click="handleRequiredClick(item)">
                  {{ item.label }}
                </div>
              </div>
            </div>
          </div>
          <div
            class="field-value is-required"
>
            {{ t('前端类型') }}
          </div>
          <div
            class="field-value"
>
            {{ t('默认值') }}
          </div>
          <div
            class="field-value"
>
            <span
              v-bk-tooltips="{ content: t(`可见：用户打开工具后，可以查看和输入该参数值
              不可见：参数将作为后台参数传递给接口，建议设置默认值`) }"
              class="underline-dashed">{{ t('是否可见') }}</span>
            <bk-popover
              ref="requiredListRef"
              allow-html
              content="#hidden_pop_content2"
              ext-cls="field-required-pop"
              placement="top"
              theme="light"
              trigger="click"
              width="100">
              <audit-icon
                style="margin-left: 4px; font-size: 16px;color: #3a84ff; cursor: pointer;"
                type="piliangbianji" />
            </bk-popover>
            <div style="display: none">
              <div id="hidden_pop_content2">
                <div
                  v-for="(item, index) in isViewsList"
                  :key="index"
                  class="field-required-item"
                  @click="handleViewsClick(item)">
                  {{ item.label }}
                </div>
              </div>
            </div>
          </div>
          <div
            class="field-value"
 />
        </div>
      <audit-form
        ref="tableInputFormRef"
        class="params-table-body"
        form-type="vertical"
        :model="formData"
        :rules="rules">
        <template
          v-for="(item, index) in paramList"
          :key="index">
          <div class="field-row">
            <div
              class="field-value"
>
              <bk-form-item
                error-display-type="tooltips"
                label=""
                label-width="0">
                <div class="cell-control">
                  <bk-input
                    v-if="item.field_category !== 'time_range_select'"
                    v-model="item.var_name"
                    :class="nameIssue(item) ? 'var-name-rules' : ''"
                    @blur="onVarNameBlur(item, $event)"
                    @change="refreshVarPass(item, false)" />
                <div
                  v-else
                  class="var-split-group"
                  :class="nameIssue(item) ? 'var-split-rules' : ''">
                  <div
                    class="var-split is-start">
                    <div class="var-split-input">
                      <bk-input
                        v-model="item.split_config.start_field"
                        @blur="refreshVarPass(item, true)"
                        @change="refreshVarPass(item, false)" />
                      <audit-icon
                        v-if="nameIssue(item)"
                        v-bk-tooltips="{ content: nameIssue(item) }"
                        class="cell-error-icon"
                        type="remind-fill" />
                    </div>
                    <span>
                      <bk-tag theme="info">
                        {{ t('开始时间') }}
                      </bk-tag>
                    </span>
                  </div>
                  <div
                    class="var-split"
                    style="display: flex;">
                    <bk-input
                      v-model="item.split_config.end_field"
                      @blur="refreshVarPass(item, true)"
                      @change="refreshVarPass(item, false)" />
                    <span>
                      <bk-tag theme="warning">
                        {{ t('结束时间') }}
                      </bk-tag>
                    </span>
                  </div>
                </div>
                <audit-icon
                  v-if="nameIssue(item) && item.field_category !== 'time_range_select'"
                  v-bk-tooltips="{ content: nameIssue(item) }"
                  class="cell-error-icon"
                  type="remind-fill" />
              </div>
              </bk-form-item>
            </div>
            <!-- 显示名 -->
            <div
              class="field-value"
>
              <bk-form-item
                error-display-type="tooltips"
                label=""
                label-width="0">
                <bk-input
                  v-model="item.display_name" />
              </bk-form-item>
            </div>
            <!-- 传参方式 -->
            <div
              class="field-value"
>
              <bk-form-item
                error-display-type="tooltips"
                label=""
                label-width="0">
                <bk-select
                  v-model="item.position"
                  class="bk-select"
                  :clearable="false"
                  size="small">
                  <bk-option
                    v-for="paramsTypeItem in apiVariablePosition"
                    :id="paramsTypeItem.id"
                    :key="paramsTypeItem.id"
                    :name="paramsTypeItem.lable" />
                </bk-select>
              </bk-form-item>
            </div>
            <!-- 参数说明 -->
            <div
              class="field-value"
>
              <bk-form-item
                error-display-type="tooltips"
                label=""
                label-width="0">
                <bk-input
                  v-model="item.description" />
              </bk-form-item>
            </div>
            <!-- 是否必填 -->
            <div
              class="field-value"
>
              <bk-form-item
                :clearable="false"
                error-display-type="tooltips"
                label=""
                label-width="0">
                <bk-select
                  v-model="item.required"
                  :allow-empty-values="[false]"
                  class="bk-select"
                  :clearable="false"
                  size="small">
                  <bk-option
                    v-for="(requiredItem, requiredIndex) in requiredList"
                    :id="requiredItem.value"
                    :key="requiredIndex"
                    :name="requiredItem.label" />
                </bk-select>
              </bk-form-item>
            </div>
            <!-- 前端类型 -->
            <div
              class="field-value"
              :class="typeIssue(item) ? 'selector-link-error' : ''">
              <bk-form-item
                error-display-type="tooltips"
                label=""
                label-width="0">
                <frontend-type-cascader
                  :binding="item.selector_binding"
                  :data-sources="dataSources"
                  :field-category="item.field_category"
                  :params="paramList"
                  :self-key="item.raw_name || item.var_name || String(index)"
                  @blur="onFieldTypeBlur(item)"
                  @change="payload => onFrontendTypePick(index, payload)" />
              </bk-form-item>
            </div>
            <!-- 默认值 -->
            <div
              class="field-value"
>
              <bk-form-item
                error-display-type="tooltips"
                label=""
                label-width="0">
                <div
                  class="default-value-cell"
                  :class="showEmptyDefault(item) ? 'default-value-box' : ''">
                  <bk-input
                    v-if="item.field_category == 'number_input'"
                    v-model="item.default_value"
                    clearable
                    type="number" />
                  <audit-user-selector-tenant
                    v-else-if="item.field_category === 'person_select'
                      || item.field_category === 'single_person_select'"
                    v-model="item.default_value"
                    allow-create
                    class="param-person-selector"
                    :multiple="item.field_category !== 'single_person_select'"
                    placeholder="请选择人员"
                    @change="() => clearLinkedDefaults(item)" />
                  <game-linked-select
                    v-else-if="item.field_category === 'game_business' || item.field_category === 'game_account'"
                    v-model="item.default_value"
                    :binding="item.selector_binding"
                    :field-category="item.field_category"
                    :options="[]"
                    :peers="linkedPeers"
                    :self-key="item.raw_name || item.var_name || String(index)"
                    @update:model-value="() => clearLinkedDefaults(item)" />
                  <div
                    v-else-if="item.field_category === 'time_range_select' || item.field_category === 'time-ranger'"
                    class="time-range-select-wrapper"
                    @mouseenter.stop="handleMouseEnterTimeRange(index)"
                    @mouseleave.stop="handleMouseLeaveTimeRange">
                    <div class="time-range-select-inner">
                      <tool-time-range-picker
                        v-model="item.time_range"
                        class="time-range-picker"
                        :placeholder="t('请选择')"
                        @update:model-value="() => handelTimeVarItem(item)" />
                      <audit-icon
                        v-show="MouseEnterTimeRange === index && item.time_range.length > 0"
                        class="delete-fill-btn"
                        type="delete-fill"
                        @click.stop="handleDeleteTimeRange(index)" />
                    </div>
                  </div>
                  <bk-date-picker
                    v-else-if="item.field_category === 'time_select' || item.field_category === 'time-picker'"
                    v-model="item.default_value"
                    append-to-body
                    clearable
                    style="width: 100%"
                    type="datetime" />
                  <bk-input
                    v-else
                    v-model="item.default_value"
                    clearable />
                  <audit-icon
                    v-if="defaultIssue(item)"
                    v-bk-tooltips="{ content: defaultIssue(item) }"
                    class="cell-error-icon"
                    type="remind-fill" />
                </div>
              </bk-form-item>
            </div>
            <!-- 是否可见 -->
            <div
              class="field-value"
>
              <bk-form-item
                error-display-type="tooltips"
                label=""
                label-width="0">
                <bk-select
                  v-model="item.is_show"
                  :allow-empty-values="[false]"
                  class="bk-select"
                  :clearable="false"
                  size="small"
                  @change="onVisibilityChange">
                  <bk-option
                    v-for="(isViewItem, isViewItemIndex) in isViewsList"
                    :id="isViewItem.value"
                    :key="isViewItemIndex"
                    :name="isViewItem.label" />
                </bk-select>
              </bk-form-item>
            </div>
            <!-- 按钮 -->
            <div
              class="field-value"
>
              <bk-form-item
                error-display-type="tooltips"
                label=""
                label-width="0">
                <audit-icon
                  class="add-fill field-icon"
                  type="add-fill"
                  @click="handelAddItem(item.position)" />
                <audit-icon
                  v-if="paramList.length > 1"
                  class="reduce-fill field-icon"
                  type="reduce-fill"
                  @click="handelDeleteItem(index)" />
              </bk-form-item>
            </div>
          </div>
        </template>
      </audit-form>
        </div>
      </div>
    </bk-form-item>
  </div>
</template>
<script setup lang='tsx'>
  import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  import ToolManageService from '@service/tool-manage';

  import type { DataSourceInfo } from '@model/tool/tool-manage-types';

  import { getConcreteSceneId } from '@utils/assist/scene-system-params';

  import { useToolManageContext } from '@views/tool-manage-shared/context';

  import GameLinkedSelect from '@views/tools/api-tool/components/game-linked-select.vue';
  import FrontendTypeCascader from '@views/tools/api-tool/components/frontend-type-cascader.vue';
  import ToolTimeRangePicker from '@views/tools/api-tool/components/tool-time-range-picker.vue';
  import { accountNeedsPersonLink, accountPersonBindingReady, bindingPending, clearDownstream, enforceVisibleDownstream, findParam, outputRawName, refillParamBindings, syncSelectorBindings, unlinkDependents } from '@views/tools/api-tool/selector-link';
  import type { SelectorBinding } from '@views/tools/api-tool/ui-extension';

  interface Props {
    inputVariable: any;
    apiVariablePosition: Array<{
      id: string,
      name: string,
      lable: string,
    }>;
  }

  interface Exposes {
    getData: () => void;
    validatePass: () => void;
    changeMethod: (method: string) => void;
  }
  const props = defineProps<Props>();
  const { t } = useI18n();
  const linkedPeers = computed(() => paramList.value.map((item: any) => ({
    ...item,
    value: item.default_value,
  })));
  const formData = ref();
  const rules = ref();
  const paramList = ref([
    {
      is_show: 'true',
      position: 'query',
      raw_name: '',
      var_name: '',
      required: 'true',
      description: '',
      display_name: '',
      split_config: {
        end_field: '',
        start_field: '',
      },
      default_value: '',
      time_range: [],
      field_category: 'input',
      selector_binding: {} as SelectorBinding,
      isPass: true,
      isDefaultValuePass: true,
    },
  ]);
  const requiredList = ref([{
    id: '1',
    value: 'true',
    label: t('是'),
  }, {
    id: '2',
    value: 'false',
    label: t('否'),
  }]);
  const frontendTypeList = ref([{
    value: 'input',
    label: '输入框',
  }, {
    value: 'number_input',
    label: '数字输入框',
  }, {
    value: 'person_select',
    label: '人员选择器(多选)',
  }, {
    value: 'single_person_select',
    label: '人员选择器(单选)',
  }, {
    value: 'time_range_select',
    label: '时间范围选择器',
  }, {
    value: 'time_select',
    label: '时间选择器',
  },
  ]);
  const isVarNameNOPass = ref(false);
  const haveSameName = ref(false);
  const isViewsList = ref([{
    id: '1',
    value: 'true',
    label: t('可见'),
  }, {
    id: '2',
    value: 'false',
    label: t('不可见'),
  }]);
  const MouseEnterTimeRange = ref<number | null>(null);
  const handleMouseEnterTimeRange = (e: number) => {
    MouseEnterTimeRange.value = e;
  };
  const handleMouseLeaveTimeRange = () => {
    MouseEnterTimeRange.value = null;
  };
  const positionContentText = ref(`Query: 参数位于URL的?后，例如：?page=1&status=active
Path: 参数位于URL路径中,例如：/users/123
Body: 请求体中,一般用于Post请求参数,例如：{ "name": "Tom", "age": "19" }`);
  // 时间组件删除
  const handleDeleteTimeRange = (index: number) => {
    paramList.value = paramList.value.map((listItem: any, listIndex: number) => {
      if (listIndex === index) {
        return {
          ...listItem,
          time_range: [],
        };
      }
      return listItem;
    });
  };
  // 添加一项
  const handelAddItem = (positionType: string) => {
    paramList.value.push({
      is_show: 'true',
      position: positionType,
      raw_name: '',
      var_name: '',
      required: 'true',
      description: '',
      display_name: '',
      split_config: {
        end_field: '',
        start_field: '',
      },
      time_range: [],
      default_value: '',
      field_category: 'input',
      selector_binding: {} as SelectorBinding,
      isPass: true,
      isDefaultValuePass: true,
    });
    seedBaselines(paramList.value);
  };
  // 删除一项
  const handelDeleteItem = (index: number) => {
    const removed = paramList.value[index];
    const key = removed?.raw_name || removed?.var_name;
    paramList.value.splice(index, 1);
    if (!key) return;
    paramList.value = syncSelectorBindings(paramList.value, true);
  };

  const handleRequiredClick = (item: Record<string, any>) => {
    paramList.value = paramList.value.map((listItem: any) => ({
      ...listItem,
      required: item.value,
    }));
  };
  const handleViewsClick = (item: Record<string, any>) => {
    paramList.value = paramList.value.map((listItem: any) => ({
      ...listItem,
      is_show: item.value,
    }));
  };
  const refreshVarPass = (item: Record<string, any>, force: boolean) => {
    const names: string[] = [];
    paramList.value.forEach((row: any) => {
      if (row.field_category === 'time_range_select' || row.field_category === 'time-ranger') {
        if (row.split_config?.start_field) names.push(row.split_config.start_field);
        if (row.split_config?.end_field) names.push(row.split_config.end_field);
      } else if (row.var_name) names.push(row.var_name);
    });
    const own = item.field_category === 'time_range_select' || item.field_category === 'time-ranger'
      ? [item.split_config?.start_field, item.split_config?.end_field]
      : [item.var_name];
    const empty = own.some(name => !String(name || '').trim());
    const duplicate = own.filter(Boolean).some(name => names.indexOf(name) !== names.lastIndexOf(name));
    if (force || item.isPass === false) {
      item.isPass = !empty && !duplicate;
    }
  };

  // 处理时间范围选择器的更新事件
  const handelTimeVarItem = (item: Record<string, any>) => {
    // 规范化：确保 time_range 始终为数组（date-picker 首次选择可能发出非数组值）
    // eslint-disable-next-line no-param-reassign
    if (!Array.isArray(item.time_range)) {
      // eslint-disable-next-line no-param-reassign
      item.time_range = item.time_range !== null && item.time_range !== undefined ? [item.time_range] : [];
    }
    // eslint-disable-next-line no-param-reassign
    item.isDefaultValuePass = true;
    haveSameName.value = false;
    isVarNameNOPass.value = false;
  };
  // 前端类型改变时，仅重置当前行的默认值
  // 不能按 raw_name 匹配：新增行的 raw_name 均为空，直到 getData 才生成
  const onFrontendTypePick = (index: number, payload: { fieldCategory: string; binding: SelectorBinding | null }) => {
    const target = paramList.value[index];
    if (!target) return;
    const previous = target.field_category;
    const previousMode = target.selector_binding?.mode;
    target.field_category = payload.fieldCategory;
    target.selector_binding = payload.binding || {};
    const leftPersonBusiness = previous === 'game_business'
      && previousMode === 'by_person'
      && (target.field_category !== 'game_business' || target.selector_binding?.mode !== 'by_person');
    if (target.field_category !== previous) {
      handleFrontendTypeChange(index);
      target.isDefaultValuePass = true;
      onFieldTypeBlur(target);
    } else if (leftPersonBusiness) {
      unlinkByRow(target);
    }
    settleSelectorLinks();
  };

  const onVisibilityChange = () => {
    paramList.value = enforceVisibleDownstream(paramList.value);
  };

  const seedBaselines = (list: Array<Record<string, any>>) => {
    list.forEach((item) => {
      if (item._varNameBase === undefined) item._varNameBase = item.var_name ?? '';
      if (item._fieldTypeBase === undefined) item._fieldTypeBase = item.field_category || '';
    });
  };
  const schemaOf = (uid?: string) => dataSources.value.find(source => source.uid === uid)?.parameter_schema;
  const shown = (item: Record<string, any>) => item.is_show === true || item.is_show === 'true';
  const hiddenDefaultMissing = (item: Record<string, any>) => {
    if (item.required !== 'true' || shown(item)) return false;
    if (item.field_category === 'time_range_select' || item.field_category === 'time-ranger') {
      return !Array.isArray(item.time_range) || item.time_range.length === 0;
    }
    const value = item.default_value;
    return value === '' || value === undefined || value === null || (Array.isArray(value) && value.length === 0);
  };
  const linkInvalid = (item: Record<string, any>, list: Array<Record<string, any>>) => {
    if (bindingPending(item, list)) return true;
    if (item.field_category !== 'game_account') return false;
    const business = findParam(list, item.selector_binding?.source_raw_name);
    if (!business || business.field_category !== 'game_business') return true;
    return !accountPersonBindingReady(item, list, schemaOf(item.selector_binding?.data_source_uid));
  };
  const clearResolvedErrors = (list: Array<Record<string, any>>) => list.map((item) => {
    if (item.isDefaultValuePass !== false) return item;
    if (linkInvalid(item, list) || hiddenDefaultMissing(item)) return item;
    return { ...item, isDefaultValuePass: true };
  });
  const settleSelectorLinks = () => {
    let next = syncSelectorBindings(paramList.value, true) as typeof paramList.value;
    next = releaseAccountsWithoutPerson(next) as typeof paramList.value;
    next = refillParamBindings(next, schemaOf) as typeof paramList.value;
    next = enforceVisibleDownstream(next) as typeof paramList.value;
    paramList.value = clearResolvedErrors(next) as typeof paramList.value;
  };
  const unlinkByRow = (item: Record<string, any>) => {
    const keys = [item.raw_name, item.var_name].filter((key, index, list) => key && list.indexOf(key) === index);
    if (!keys.length) return;
    let next = paramList.value;
    keys.forEach((key) => {
      next = unlinkDependents(next, key);
    });
    paramList.value = next as typeof paramList.value;
    settleSelectorLinks();
  };
  const onVarNameBlur = (item: Record<string, any>, event?: Event) => {
    const typed = readInputValue(event);
    const current = typed !== undefined ? typed : (item.var_name ?? '');
    if (item.var_name !== current) item.var_name = current;
    refreshVarPass(item, true);
    const previous = item._varNameBase as string | undefined;
    if (previous === undefined) {
      item._varNameBase = current;
      return;
    }
    if (previous === current) return;
    item._varNameBase = current;
    const keys = [item.raw_name, previous].filter((key, index, list) => key && list.indexOf(key) === index);
    if (!keys.length) return;
    let next = paramList.value;
    keys.forEach((key) => {
      next = unlinkDependents(next, key);
    });
    paramList.value = next as typeof paramList.value;
    settleSelectorLinks();
  };
  const releaseAccountsWithoutPerson = (list: Array<Record<string, any>>) => list.map((item) => {
    if (item.field_category !== 'game_account') return item;
    const schema = dataSources.value.find(source => source.uid === item.selector_binding?.data_source_uid)
      ?.parameter_schema;
    if (!accountNeedsPersonLink(schema)) return item;
    const businessKey = item.selector_binding?.source_raw_name || '';
    const business = list.find(row => (row.raw_name || row.var_name) === businessKey
      || row.var_name === businessKey
      || row.raw_name === businessKey);
    if (businessKey && business?.field_category === 'game_business'
      && business.selector_binding?.mode === 'by_person') return item;
    if (!businessKey && !(item.selector_binding?.param_bindings && Object.keys(item.selector_binding.param_bindings).length)) {
      return item;
    }
    return {
      ...item,
      default_value: null,
      selector_binding: {
        ...(item.selector_binding || {}),
        mode: 'all',
        source_raw_name: '',
        param_bindings: {},
      },
    };
  });
  const readInputValue = (event?: Event) => {
    const target = event?.target as HTMLInputElement | null;
    if (target && typeof target.value === 'string') return target.value;
    return undefined;
  };
  const onFieldTypeBlur = (item: Record<string, any>) => {
    const current = item.field_category || '';
    const previous = item._fieldTypeBase as string | undefined;
    if (previous === undefined) {
      item._fieldTypeBase = current;
      return;
    }
    if (previous === current) return;
    item._fieldTypeBase = current;
    unlinkByRow(item);
  };
  const paramChecked = ref(false);
  const trimmedName = (value: unknown) => String(value || '').trim();
  const collectedNames = (list: Array<Record<string, any>>) => {
    const names: string[] = [];
    list.forEach((row) => {
      if (row.field_category === 'time_range_select' || row.field_category === 'time-ranger') {
        const start = trimmedName(row.split_config?.start_field);
        const end = trimmedName(row.split_config?.end_field);
        if (start) names.push(start);
        if (end) names.push(end);
      } else {
        const name = trimmedName(row.var_name);
        if (name) names.push(name);
      }
    });
    return names;
  };
  const nameIssue = (item: Record<string, any>) => {
    if (!paramChecked.value) return '';
    const names = collectedNames(paramList.value);
    const own = item.field_category === 'time_range_select' || item.field_category === 'time-ranger'
      ? [item.split_config?.start_field, item.split_config?.end_field]
      : [item.var_name];
    if (own.some(name => !trimmedName(name))) return '不能为空';
    const duplicated = own.some((name) => {
      const text = trimmedName(name);
      return text && names.indexOf(text) !== names.lastIndexOf(text);
    });
    return duplicated ? '参数名重复' : '';
  };
  const missingDataSource = (item: Record<string, any>) => (
    (item.field_category === 'game_business' || item.field_category === 'game_account')
    && !item.selector_binding?.data_source_uid
  );
  const typeIssue = (item: Record<string, any>) => {
    if (!paramChecked.value) return '';
    if (missingDataSource(item)) return '请选择数据源';
    if (!linkInvalid(item, paramList.value)) return '';
    return item.field_category === 'game_business' ? '请关联人员' : '请关联业务';
  };
  const showEmptyDefault = (item: Record<string, any>) => item.isDefaultValuePass === false
    && hiddenDefaultMissing(item)
    && !linkInvalid(item, paramList.value)
    && !missingDataSource(item);
  const defaultIssue = (item: Record<string, any>) => {
    if (item.field_category === 'game_business' || item.field_category === 'game_account') return '';
    return showEmptyDefault(item) ? '不能为空' : '';
  };

  const clearLinkedDefaults = (item: any) => {
    const key = item.raw_name || item.var_name;
    if (!key) return;
    paramList.value = clearDownstream(paramList.value.map((row: any) => ({
      ...row,
      value: row.default_value,
    })), key).map(({ value, ...row }: any) => row);
  };

  const handleFrontendTypeChange = (index: number) => {
    const target: Record<string, any> = paramList.value[index];
    if (!target) return;
    if (target.field_category === 'person_select') {
      target.default_value = [];
    } else if (target.field_category === 'single_person_select') {
      target.default_value = '';
    } else if (target.field_category === 'time_range_select') {
      target.default_value = '';
      target.time_range = Array.isArray(target.time_range) ? target.time_range : [];
    } else {
      target.default_value = '';
    }
  };
  // 校验 - 纯函数，不修改响应式状态，避免在模板渲染时触发递归更新
  const validatePass = () => {
    paramChecked.value = true;
    // 收集所有字段名用于重复性检查
    const allFieldNames: string[] = [];
    const tempParamList = JSON.parse(JSON.stringify(paramList.value));

    tempParamList.forEach((item: any) => {
      if (item.field_category === 'time_range_select' || item.field_category === 'time-ranger') {
        if (item.split_config.start_field) allFieldNames.push(item.split_config.start_field);
        if (item.split_config.end_field) allFieldNames.push(item.split_config.end_field);
      } else if (item.var_name) {
        allFieldNames.push(item.var_name);
      }
    });

    // 检查是否存在重复的字段名
    const haveSameVarName = allFieldNames.some((name: string, index: number) => allFieldNames.indexOf(name) !== index);
    haveSameName.value = haveSameVarName;

    // 检查是否有空值
    const haveEmptyVarName = tempParamList.some((item: any) => {
      if (item.field_category === 'time_range_select' || item.field_category === 'time-ranger') {
        return item.split_config.end_field === '' || item.split_config.start_field === '';
      }
      return item.var_name === '';
    });

    isVarNameNOPass.value = haveEmptyVarName;

    // 修改list中的数据以改变isPass的值显示样式
    paramList.value = paramList.value.map((item: any) => {
      let isPass = true;
      let isDefaultValuePass = true;
      if (item.field_category === 'time_range_select' || item.field_category === 'time-ranger') {
        // 检查空值
        if (item.split_config.end_field === '' || item.split_config.start_field === '') {
          isPass = false;
        } else if (haveSameVarName) {
          // 检查重复名
          const fieldNames = [item.split_config.start_field, item.split_config.end_field].filter(Boolean);
          if (fieldNames.some(name => allFieldNames.indexOf(name) !== allFieldNames.lastIndexOf(name))) {
            isPass = false;
          }
        }
        // 只有隐藏的必填项才要求配置默认值。可见字段留空由使用时填写。
        if (item.required === 'true' && !shown(item) && item.time_range.length === 0) {
          isDefaultValuePass = false;
        } else {
          isDefaultValuePass = true;
        }
      } else {
        // 检查空值
        if (item.var_name === '') {
          isPass = false;
        // eslint-disable-next-line max-len
        } else if (haveSameVarName && allFieldNames.indexOf(item.var_name) !== allFieldNames.lastIndexOf(item.var_name)) {
          // 检查重复名
          isPass = false;
        }
        // 只有隐藏的必填项才要求配置默认值。可见字段留空由使用时填写。
        if (item.required === 'true' && !shown(item) && (item.default_value === '' || item.default_value === undefined || item.default_value === null)) {
          isDefaultValuePass = false;
        } else {
          isDefaultValuePass = true;
        }
      }
      // eslint-disable-next-line no-param-reassign
      item.isPass = isPass;
      // eslint-disable-next-line no-param-reassign
      const sourceSchema = dataSources.value.find(source => source.uid === item.selector_binding?.data_source_uid)
        ?.parameter_schema;
      const accountNeedsPerson = item.field_category === 'game_account'
        && !accountPersonBindingReady(item, paramList.value, sourceSchema);
      item.isDefaultValuePass = isDefaultValuePass
        && !bindingPending(item, paramList.value)
        && !accountNeedsPerson
        && !missingDataSource(item);
      return item;
    });
    // 判断是否存在默认值校验不通过的项
    const defaultValueResults = paramList.value.map((item: any) => item.isDefaultValuePass);
    const haveDefaultValueError = defaultValueResults.some((item: boolean) => item === false);
    const pendingBinding = paramList.value.some((item: any) => bindingPending(item, paramList.value) || !item.isDefaultValuePass);
    const sourceMissing = paramList.value.some((item: any) => missingDataSource(item));
    // true 不通过 false 通过
    return haveEmptyVarName || haveSameVarName || haveDefaultValueError || pendingBinding || sourceMissing;
  };
  watch(paramList, (list) => {
    seedBaselines(list);
  }, { immediate: true });

  const dataSources = ref<DataSourceInfo[]>([]);
  const toolManageScope = useToolManageContext().scope;
  const renderFieldRef = ref<HTMLElement | null>(null);
  const stickyScrollLeft = ref(false);
  const stickyScrollRight = ref(false);
  let stickyObserver: ResizeObserver | null = null;

  const syncStickyColumns = () => {
    const field = renderFieldRef.value;
    if (!field) {
      return;
    }
    const nameCell = field.querySelector('.field-header-row > .field-value:nth-child(1)') as HTMLElement | null;
    if (nameCell) {
      field.style.setProperty('--params-sticky-name-width', `${nameCell.getBoundingClientRect().width}px`);
    }
    const maxScroll = field.scrollWidth - field.clientWidth;
    stickyScrollLeft.value = field.scrollLeft > 1;
    stickyScrollRight.value = maxScroll > 1 && field.scrollLeft < maxScroll - 1;
  };

  onMounted(() => {
    const sceneId = toolManageScope === 'scene' ? getConcreteSceneId() : undefined;
    ToolManageService.fetchDataSources(sceneId ? { scene_id: sceneId } : {}).then((list) => {
      dataSources.value = list || [];
    })
      .catch(() => {
        dataSources.value = [];
      });
    // 编辑复现
    if (props.inputVariable && props.inputVariable.length > 0) {
      paramList.value = props.inputVariable.map((item: any) => {
        const defaultValue = item.default_value;
        const timeRange = item.time_range;
        if (item.field_category === 'time_range_select' || item.field_category === 'time-ranger') {
          return {
            ...item,
            is_show: String(item.is_show),
            required: String(item.required),
            time_range: defaultValue || [],
            default_value: [],
            isPass: true,
            isDefaultValuePass: true,
          };
        }
        return {
          ...item,
          split_config: {
            start_field: '',
            end_field: '',
          },
          is_show: String(item.is_show),
          required: String(item.required),
          time_range: timeRange,
          default_value: defaultValue,
          isPass: true,
          isDefaultValuePass: true,
        };
      });
    }
    nextTick(() => {
      syncStickyColumns();
      const field = renderFieldRef.value;
      if (!field || typeof ResizeObserver === 'undefined') {
        return;
      }
      stickyObserver = new ResizeObserver(() => {
        syncStickyColumns();
      });
      stickyObserver.observe(field);
      const track = field.querySelector('.params-table-track');
      if (track) {
        stickyObserver.observe(track);
      }
    });
  });
  onBeforeUnmount(() => {
    stickyObserver?.disconnect();
    stickyObserver = null;
  });
  watch(() => paramList.value.length, () => {
    nextTick(syncStickyColumns);
  });
  defineExpose<Exposes>({
    getData() {
      const normalizePersonSelectValue = (val: any) => {
        if (!val) return [];
        const arr = Array.isArray(val) ? val : [val];
        return arr
          .map((u) => {
            if (!u) return '';
            if (typeof u === 'string') return u;
            // bk-user-selector 允许创建自定义 tag：这里容错把对象归一化成字符串 id
            return u.id
              || u.bk_username
              || u.username
              || u.login_name
              || u.name
              || u.display_name
              || '';
          })
          .filter(Boolean);
      };

      const data = paramList.value.map((item: any) => {
        const isTimeRange = item.field_category === 'time_range_select'
          || item.field_category === 'time-ranger';
        let defaultValue = item.default_value;
        if (isTimeRange) {
          const range = Array.isArray(item.time_range) ? item.time_range : [];
          defaultValue = range.length ? range : '';
        } else if (item.field_category === 'person_select') {
          defaultValue = normalizePersonSelectValue(item.default_value);
        }
        return {
          ...item,
          // 生成唯一row_name，和参数绑定里指向的字段名是同一套
          raw_name: outputRawName(item),
          default_value: defaultValue,
        };
      });
      // 删除isPass
      const cleanedData = data.map((item: any) => {
        const itemCopy = { ...item };
        delete itemCopy.isPass;
        delete itemCopy._displayNameBase;
        delete itemCopy._varNameBase;
        delete itemCopy._fieldTypeBase;
        return itemCopy;
      });
      return cleanedData;
    },
    validatePass() {
      return validatePass();
    },
    changeMethod(method: string) {
      paramList.value = paramList.value.map((item: any) => ({
        ...item,
        position: method === 'POST' ? 'body' : 'query',
      }));
    },
  });

</script>

<style lang="postcss" scoped>
.render-field :deep(.bk-input),
.render-field :deep(.bk-select-trigger),
.render-field :deep(.bk-date-picker-editor),
.render-field :deep(.bk-tag-input),
.render-field :deep(.type-trigger) {
  border: 1px solid transparent;
  border-radius: 0;
  outline: none !important;
  box-shadow: none !important;
}

.render-field :deep(.bk-input:hover:not(.is-focused)),
.render-field :deep(.bk-select:hover:not(.is-focus) .bk-select-trigger),
.render-field :deep(.bk-date-picker-editor:hover),
.render-field :deep(.type-trigger:hover:not(.is-open)) {
  border: 1px solid var(--bk-theme-border-hover) !important;
  outline: none !important;
  box-shadow: none !important;
}

.render-field :deep(.bk-input.is-focused),
.render-field :deep(.bk-select.is-focus .bk-select-trigger),
.render-field :deep(.type-trigger.is-open) {
  border: 1px solid var(--bk-theme-color-brand-2) !important;
  outline: none !important;
  box-shadow: none !important;
}

.render-field :deep(.bk-select .bk-input),
.render-field :deep(.bk-select .bk-input:hover),
.render-field :deep(.bk-select .bk-input.is-focused),
.render-field :deep(.bk-select-tag),
.render-field :deep(.bk-tag:not(.user-tag)) {
  height: 100% !important;
  background: transparent !important;
  border: 0 !important;
  border-radius: 0 !important;
  outline: none !important;
  box-shadow: none !important;
}

.render-field :deep(.bk-user-selector),
.render-field :deep(.game-linked-select),
.render-field :deep(.bk-select),
.render-field :deep(.bk-form-item),
.render-field :deep(.bk-form-content) {
  width: 100%;
  height: 100%;
}

.render-field :deep(.bk-user-selector .tags-container),
.render-field :deep(.bk-user-selector .tags-container:hover),
.render-field :deep(.bk-user-selector .tags-container.focused) {
  width: 100%;
  height: 100% !important;
  min-height: 42px;
  background: transparent !important;
  border: 1px solid transparent !important;
  border-radius: 0 !important;
  outline: none !important;
  box-shadow: none !important;
}

.render-field :deep(.bk-user-selector .tags-container:hover:not(.focused)) {
  border-color: transparent !important;
}

.default-value-cell :deep(.param-person-selector),
.render-field :deep(.param-person-selector.bk-user-selector) {
  display: flex;
  flex: 1 1 auto;
  align-self: stretch;
  width: 100%;
  height: 100%;
  min-height: 42px;
  line-height: 22px;
}

.render-field :deep(.param-person-selector .tags-container),
.render-field :deep(.param-person-selector .tags-container:hover),
.render-field :deep(.param-person-selector .tags-container.focused),
.render-field :deep(.param-person-selector .tags-container.tags-container-collapsed) {
  display: flex;
  align-items: center;
  align-content: center;
  height: 100% !important;
  min-height: 42px;
  padding-top: 0;
  padding-bottom: 0;
}

.render-field :deep(.param-person-selector .user-tag),
.render-field :deep(.param-person-selector .user-tag:hover) {
  background-color: var(--bk-theme-surface-muted) !important;
  color: var(--bk-theme-text-default) !important;
}

.render-field :deep(.param-person-selector .search-input) {
  height: 22px;
  line-height: 22px;
}

.render-field :deep(.param-person-selector .tag-list) {
  align-items: center;
  align-content: center;
}

.render-field {
  display: flex;
  min-width: 640px;
  border: 1px solid var(--bk-theme-border-default);
  border-radius: var(--bk-theme-editable-table-radius);
  overflow: auto;
  user-select: none;
  flex-direction: column;
  flex: 1;

  .field-select {
    width: 40px;
    text-align: center;
    background: var(--bk-theme-table-header-bg);
  }

  .field-operation {
    width: 170px;
    padding-left: var(--bk-theme-space-16);
    background: var(--bk-theme-table-header-bg);
    border-left: 1px solid var(--bk-theme-border-default);
  }


}

:deep(.field-value) {
  position: relative;
  display: flex;
  align-self: stretch;
  height: auto;
  min-width: 0;
  overflow: hidden;
  box-sizing: border-box;
  align-items: stretch;

  &:first-child {
    border-left: none;
  }

  .field-value-div {
    display: flex;
    padding: 0 var(--bk-theme-space-8);
    cursor: pointer;
    align-items: center;

    &:hover {
      .remove-btn {
        display: block;
      }
    }

    .remove-btn {
      position: absolute;
      top: 36%;
      right: 28px;
      z-index: 1;
      display: none;
      font-size: 12px;
      color: var(--bk-theme-border-strong);
      transition: all .15s;

      &:hover {
        color: var(--bk-theme-text-weak);
      }

      &.is-popconfirm-visible {
        display: block;
      }
    }

    .remove-mappings-btn {
      top: 40%;
      right: 8px;
    }

    .renew-tips {
      position: absolute;
      right: 8px;
      font-size: 14px;
      color: var(--bk-theme-color-brand-2);
    }
  }

  .bk-form-item.is-error {
    .bk-input--text {background-color: var(--bk-theme-fill-danger);
    }
  }

  .bk-form-item {
    display: flex;
    flex: 1 1 auto;
    flex-direction: column;
    width: 100%;
    height: 100%;

    .bk-input,
    .bk-select,
    .bk-date-picker,
    .bk-date-picker-editor,
    .bk-select-trigger,
    .bk-select-tag,
    .type-trigger,
    .date-picker {
      flex: 1 1 auto;
      height: 100% !important;
      min-height: 42px;
      background: var(--bk-theme-surface-default);
      border: 1px solid transparent;
      border-radius: 0;
      outline: none !important;
      box-shadow: none !important;
    }

    .bk-input:hover:not(.is-focused),
    .bk-select:hover:not(.is-focus) .bk-select-trigger,
    .bk-date-picker-editor:hover,
    .type-trigger:hover:not(.is-open) {
      border: 1px solid var(--bk-theme-border-hover) !important;
      outline: none !important;
      box-shadow: none !important;
    }

    .icon-wrapper {
      top: 6px;
    }

    .bk-input.is-focused:not(.is-readonly),
    .bk-select.is-focus .bk-select-trigger,
    .type-trigger.is-open {
      border: 1px solid var(--bk-theme-color-brand-2) !important;
      outline: none !important;
      box-shadow: none !important;
    }

    .bk-select .bk-input,
    .bk-select .bk-input:hover,
    .bk-select .bk-input.is-focused {
      border: 0 !important;
      outline: none !important;
      box-shadow: none !important;
    }

    .bk-form-error-tips {
      top: 12px
    }
  }
}


.params-table-track {
  display: flex;
  flex-direction: column;
  width: max-content;
  min-width: 100%;
}

.params-table-body {
  width: 100%;
}

.field-header-row,
.field-row {
  display: flex;
  width: max-content;
  min-width: 100%;
}

.field-header-row > .field-value,
.field-row > .field-value {
  flex-shrink: 0;
}

.field-header-row > .field-value:nth-child(1),
.field-row > .field-value:nth-child(1) {
  flex: 1.5 0 120px;
  min-width: 120px;
}

.field-header-row > .field-value:nth-child(2),
.field-row > .field-value:nth-child(2) {
  flex: 1 0 88px;
  min-width: 88px;
}

.field-header-row > .field-value:nth-child(3),
.field-row > .field-value:nth-child(3) {
  flex: 1.5 0 120px;
  min-width: 120px;
}

.field-header-row > .field-value:nth-child(4),
.field-row > .field-value:nth-child(4) {
  flex: 4 0 160px;
  min-width: 160px;
}

.field-header-row > .field-value:nth-child(5),
.field-row > .field-value:nth-child(5) {
  flex: 0 0 148px;
  min-width: 148px;
}

.field-header-row > .field-value:nth-child(6),
.field-row > .field-value:nth-child(6) {
  flex: 0 0 168px;
  min-width: 168px;
}

.field-header-row > .field-value:nth-child(7),
.field-row > .field-value:nth-child(7) {
  flex: 2.4 0 180px;
  min-width: 180px;
}

.field-header-row > .field-value:nth-child(8),
.field-row > .field-value:nth-child(8) {
  flex: 0 0 128px;
  min-width: 128px;
}

.field-header-row > .field-value:nth-child(9),
.field-row > .field-value:nth-child(9) {
  flex: 0 0 72px;
  min-width: 72px;
}

.field-header-row {
  height: 42px;
  font-size: 12px;
  line-height: 40px;
  color: var(--bk-theme-text-strong);
  background: var(--bk-theme-surface-muted);

  .field-value {
    padding-left: var(--bk-theme-space-8);
    overflow: hidden;
    white-space: nowrap;
    align-items: center;
  }

  .audit-icon {
    flex: none;
    height: 16px;
    font-size: 16px;
    line-height: 16px;
  }

  .field-value.is-required {
    &::after {
      margin-left: var(--bk-theme-space-4);
      color: red;
      content: '*';
    }
  }

  .field-select,
  .field-operation {
    background: var(--bk-theme-surface-muted);
  }
}

.field-header-row > .field-value + .field-value,
.field-row > .field-value + .field-value {
  border-left: 1px solid var(--bk-theme-border-default);
}

.field-row {
  font-size: 12px;
  line-height: var(--bk-theme-line-height-sm);
  color: var(--bk-theme-text-default);
  border-top: 1px solid var(--bk-theme-border-default);
}

.render-field .field-row:last-child > .field-value:first-child :deep(.bk-input),
.render-field .field-row:last-child > .field-value:first-child :deep(.bk-select-trigger),
.render-field .field-row:last-child > .field-value:first-child :deep(.bk-date-picker-editor),
.render-field .field-row:last-child > .field-value:first-child :deep(.type-trigger),
.render-field .field-row:last-child > .field-value:first-child :deep(.tags-container) {
  border-bottom-left-radius: var(--bk-theme-editable-table-radius) !important;
}

.render-field .field-row:last-child > .field-value:first-child :deep(.var-split .bk-input) {
  border-bottom-left-radius: 0 !important;
}

.render-field .field-row:last-child > .field-value:first-child .var-split-group {
  overflow: hidden;
  border-bottom-left-radius: calc(var(--bk-theme-editable-table-radius) - 1px);
}

.render-field .field-row:last-child > .field-value:last-child :deep(.bk-input),
.render-field .field-row:last-child > .field-value:last-child :deep(.bk-select-trigger),
.render-field .field-row:last-child > .field-value:last-child :deep(.bk-date-picker-editor),
.render-field .field-row:last-child > .field-value:last-child :deep(.type-trigger),
.render-field .field-row:last-child > .field-value:last-child :deep(.tags-container) {
  border-bottom-right-radius: var(--bk-theme-editable-table-radius) !important;
}

.field-row :deep(.bk-form-content),
.field-row :deep(.bk-select),
.field-row :deep(.bk-input),
.field-row :deep(.bk-cascader) {
  width: 100%;
}

.field-row > .field-value :deep(.bk-form-item) {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  height: 100%;
  min-height: 42px;
}

.field-row > .field-value :deep(.bk-form-content) {
  display: flex;
  flex: 1 1 auto;
  align-items: stretch;
  height: 100%;
  min-height: 42px;
}

.field-row > .field-value :deep(.bk-form-content > .bk-input),
.field-row > .field-value :deep(.bk-form-content > .bk-select),
.field-row > .field-value :deep(.bk-form-content > .bk-date-picker),
.field-row > .field-value :deep(.bk-form-content > .type-cascader),
.field-row > .field-value :deep(.bk-form-content > .default-value-cell),
.field-row > .field-value :deep(.bk-form-content > .time-range-select-wrapper) {
  flex: 1 1 auto;
  align-self: stretch;
  min-height: 42px;
}

.field-row > .field-value :deep(.type-cascader) {
  display: flex;
  align-items: stretch;
  height: 100% !important;
}

.field-row > .field-value :deep(.bk-select) {
  display: flex;
  align-items: stretch;
  height: 100% !important;
}

.field-row > .field-value :deep(.bk-select-trigger),
.field-row > .field-value :deep(.type-trigger) {
  display: flex;
  flex: 1 1 auto;
  align-items: center;
  height: 100% !important;
  min-height: 42px;
}

.field-header-row > .field-value:nth-child(1),
.field-row > .field-value:nth-child(1),
.field-header-row > .field-value:nth-child(2),
.field-row > .field-value:nth-child(2),
.field-header-row > .field-value:last-child,
.field-row > .field-value:last-child {
  position: sticky;
  z-index: 3;
  overflow: visible;
}

.field-header-row > .field-value:nth-child(1),
.field-row > .field-value:nth-child(1) {
  left: 0;
}

.field-header-row > .field-value:nth-child(2),
.field-row > .field-value:nth-child(2) {
  left: var(--params-sticky-name-width, 120px);
}

.field-header-row > .field-value:last-child,
.field-row > .field-value:last-child {
  right: 0;
  z-index: 2;
}

.field-header-row > .field-value:nth-child(1),
.field-header-row > .field-value:nth-child(2),
.field-header-row > .field-value:last-child {
  background: var(--bk-theme-editable-table-header-bg);
}

.field-row > .field-value:nth-child(1),
.field-row > .field-value:nth-child(2),
.field-row > .field-value:last-child {
  background: var(--bk-theme-table-row-bg);
}

.field-header-row > .field-value:nth-child(2),
.field-row > .field-value:nth-child(2),
.field-header-row > .field-value:last-child,
.field-row > .field-value:last-child {
  &::before {
    position: absolute;
    inset: 0;
    z-index: -1;
    pointer-events: none;
    background: inherit;
    content: '';
  }

  &::after {
    position: absolute;
    top: 0;
    bottom: 0;
    width: 0;
    pointer-events: none;
    content: '';
    z-index: -2;
  }
}

.field-header-row > .field-value:nth-child(2)::after,
.field-row > .field-value:nth-child(2)::after {
  right: 0;
}

.field-header-row > .field-value:last-child::after,
.field-row > .field-value:last-child::after {
  left: 0;
}

.render-field.is-scrollable-left .field-header-row > .field-value:nth-child(2)::before,
.render-field.is-scrollable-left .field-row > .field-value:nth-child(2)::before {
  right: -1px;
}

.render-field.is-scrollable-right .field-header-row > .field-value:last-child,
.render-field.is-scrollable-right .field-row > .field-value:last-child {
  border-left-color: transparent;
}

.render-field.is-scrollable-right .field-header-row > .field-value:last-child::before,
.render-field.is-scrollable-right .field-row > .field-value:last-child::before {
  left: -1px;
}

.render-field.is-scrollable-left .field-header-row > .field-value:nth-child(2)::after,
.render-field.is-scrollable-left .field-row > .field-value:nth-child(2)::after,
.render-field.is-scrollable-right .field-header-row > .field-value:last-child::after,
.render-field.is-scrollable-right .field-row > .field-value:last-child::after {
  box-shadow: var(--bk-theme-table-fixed-shadow);
}

.field-row > .field-value:last-child {
  align-items: center;
  justify-content: center;
}

.field-row > .field-value:last-child :deep(.bk-form-item),
.field-row > .field-value:last-child :deep(.bk-form-content) {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  height: 100%;
  margin: 0;
}

.field-row > .field-value:last-child :deep(.bk-form-content) {
  gap: var(--bk-theme-space-16);
}

.field-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  margin: 0;
  font-size: 14px;
  line-height: 1;
  color: var(--bk-theme-border-strong);
}

.var-name-rules,
.var-split-rules,
.default-value-box {
  width: 100%;
  border: 1px solid var(--bk-theme-status-danger-text) !important;
  box-shadow: inset 0 0 0 1px var(--bk-theme-status-danger-text);
}

.selector-link-error :deep(.type-trigger) {
  border: 1px solid var(--bk-theme-status-danger-text) !important;
  box-shadow: inset 0 0 0 1px var(--bk-theme-status-danger-text);
}

.default-value-cell {
  position: relative;
  display: flex;
  width: 100%;
  height: 100%;
}

.cell-control {
  position: relative;
  width: 100%;
  min-width: 0;
}

.cell-error-icon {
  position: absolute;
  top: 50%;
  right: 8px;
  z-index: 2;
  font-size: 16px;
  line-height: 16px;
  color: var(--bk-theme-status-danger-text);
  cursor: pointer;
  transform: translateY(-50%);
}

.cell-control:has(> .cell-error-icon) :deep(.bk-input--text),
.default-value-cell:has(.cell-error-icon) :deep(.bk-input--text),
.var-split-input:has(.cell-error-icon) :deep(.bk-input--text) {
  padding-right: 28px;
}

.var-split {
  display: flex;
  background: var(--bk-theme-surface-default);

  &:first-child {
    border-bottom: 1px solid  var(--bk-theme-border-default);
  }

  :deep(.bk-input) {
    background: var(--bk-theme-surface-default) !important;
  }
}

.var-split-input {
  position: relative;
  flex: 1 1 auto;
  min-width: 0;
}

.params-box {
  :deep(.bk-form-item) {
  }
}

.have-same-name {
  border: 1px solid red !important;
}

.have-same-name-text {
  font-size: 12px;
  color: red;
}

.delete-fill-btn {
  position: absolute;
  top: 50%;
  right: 10px;
  z-index: 1000;
  color: var(--bk-theme-border-strong);
  transform: translateY(-50%);

  &:hover {
    color: var(--bk-theme-text-weak);
  }
}

.underline-dashed {
  text-decoration: underline;
  text-decoration-style: dashed;
  text-decoration-color: var(--bk-theme-border-strong);
  text-underline-offset: 5px;
  cursor: pointer;
}

/* 时间范围选择器tag样式 */
.var-split span {
  margin-top: var(--bk-theme-space-4);
  margin-right: var(--bk-theme-space-12);
}

.var-split .bk-tag.bk-tag-info,
.var-split .bk-tag.bk-tag-warning {
  width: 50px;
  height: 16px;
  padding: 0 var(--bk-theme-space-4);
  font-size: 10px;
  line-height: 16px;
}

.time-range-select-wrapper {
  display: flex;
  flex: 1 1 auto;
  align-self: stretch;
  width: 100%;
  height: 100%;
  min-height: 42px;
  cursor: pointer;
  background: var(--bk-theme-surface-default);
}

.time-range-select-inner {
  display: flex;
  flex: 1 1 auto;
  align-items: stretch;
  width: 100%;
  height: 100%;
  min-height: 42px;
}

.time-range-select-wrapper :deep(.__bk_date_picker__) {
  display: flex !important;
  flex: 1 1 auto;
  align-items: center;
  align-self: stretch;
  width: 100% !important;
  height: 100% !important;
  min-height: 42px !important;
  background: var(--bk-theme-surface-default) !important;
  border-color: transparent !important;
  box-sizing: border-box;
}

.time-range-select-wrapper :deep(.__bk_date_picker__ .date-icon) {
  flex: none;
  align-self: center;
  background: transparent;
}

.time-range-select-wrapper :deep(.__bk_date_picker__ .date-content) {
  display: flex;
  flex: 1 1 auto;
  align-items: center;
  height: 100% !important;
  min-height: 0;
  background: var(--bk-theme-surface-default);
}
</style>

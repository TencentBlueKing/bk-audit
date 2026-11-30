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
      <div class="render-field">
        <div class="params-table-track">
        <div class="field-header-row">
          <div
            class="field-value is-required"
            style="flex: 0 1 150px; min-width: 110px;">
            {{ t('参数名') }}
          </div>
          <div
            class="field-value"
            style="flex: 0 1 100px; min-width: 80px;">
            {{ t('显示名') }}
          </div>
          <div
            class="field-value"
            style="flex: 0 1 150px; min-width: 110px;">
            <span
              v-bk-tooltips="{ content: positionContentText}"
              class="underline-dashed">
              {{ t('传参方式') }}
            </span>
          </div>
          <div
            class="field-value"
            style="flex: 0 1 930px; min-width: 120px;">
            <span
              v-bk-tooltips="{ content: t('在接口调试页，鼠标移入label，即可显示参数说明') }"
              class="underline-dashed">
              {{ t('参数说明') }}
            </span>
          </div>
          <div
            class="field-value"
            style="flex: 0 1 200px; min-width: 90px;">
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
            style="flex: 0 1 120px; min-width: 110px;">
            {{ t('前端类型') }}
          </div>
          <div
            class="field-value"
            style="flex: 0 1 350px; min-width: 200px;">
            {{ t('默认值') }}
          </div>
          <div
            class="field-value"
            style="flex: 0 1 120px; min-width: 110px;">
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
            style="flex: 0 0 80px;" />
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
              style="flex: 0 1 150px; min-width: 110px;">
              <bk-form-item
                error-display-type="tooltips"
                label=""
                label-width="0">
                <bk-input
                  v-if="item.field_category !== 'time_range_select'"
                  v-model="item.var_name"
                  :class="!item.isPass
                    ? `var-name-rules` : ''"
                  @change="() => handelVarItem(item)" />
                <div
                  v-else
                  :class="!item.isPass ? `var-split-rules` : ''">
                  <div
                    class="var-split">
                    <bk-input
                      v-model="item.split_config.start_field"
                      @change="() => handelVarItem(item)" />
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
                      @change="() => handelVarItem(item)" />
                    <span>
                      <bk-tag theme="warning">
                        {{ t('结束时间') }}
                      </bk-tag>
                    </span>
                  </div>
                </div>
              </bk-form-item>
            </div>
            <!-- 显示名 -->
            <div
              class="field-value"
              style="flex: 0 1 100px; min-width: 80px;">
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
              style="flex: 0 1 150px; min-width: 110px;">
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
              style="flex: 0 1 930px; min-width: 120px;">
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
              style="flex: 0 1 200px; min-width: 90px;">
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
              style="flex: 0 1 120px; min-width: 110px;">
              <bk-form-item
                error-display-type="tooltips"
                label=""
                label-width="0">
                <bk-select
                  v-model="item.field_category"
                  :allow-empty-values="[false]"
                  class="bk-select"
                  :clearable="false"
                  size="small"
                  @change="handleFrontendTypeChange(index)">
                  <bk-option
                    v-for="(frontendTypeItem, frontendTypeItemIndex) in frontendTypeList"
                    :id="frontendTypeItem.value"
                    :key="frontendTypeItemIndex"
                    :name="frontendTypeItem.label" />
                </bk-select>
              </bk-form-item>
            </div>
            <!-- 默认值 -->
            <div
              class="field-value"
              style="flex: 0 1 350px; min-width: 200px;">
              <bk-form-item
                error-display-type="tooltips"
                label=""
                label-width="0">
                <div :class="!item.isDefaultValuePass ? 'default-value-box' : ''">
                  <bk-input
                    v-if="item.field_category == 'number_input'"
                    v-model="item.default_value"
                    clearable
                    type="number" />
                  <audit-user-selector-tenant
                    v-else-if="item.field_category === 'person_select'"
                    v-model="item.default_value"
                    allow-create />
                  <div
                    v-else-if="item.field_category === 'time_range_select' || item.field_category === 'time-ranger'"
                    class="time-range-select-wrapper"
                    @mouseenter.stop="handleMouseEnterTimeRange(index)"
                    @mouseleave.stop="handleMouseLeaveTimeRange">
                    <div style="position: relative; width: 100%; height: 100%;">
                      <date-picker
                        v-model="item.time_range"
                        class="time-range-picker"
                        :placeholder="t('请选择')"
                        style="width: 100%; height: 100%; border: none;"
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
                </div>
              </bk-form-item>
            </div>
            <!-- 是否可见 -->
            <div
              class="field-value"
              style="flex: 0 1 120px; min-width: 110px;">
              <bk-form-item
                error-display-type="tooltips"
                label=""
                label-width="0">
                <bk-select
                  v-model="item.is_show"
                  :allow-empty-values="[false]"
                  class="bk-select"
                  :clearable="false"
                  size="small">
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
              style="flex: 0 0 80px;">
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
  <div
    v-if="haveSameName"
    class="have-same-name-text">
    {{ t('存在重复的参数名') }}
  </div>
  <div
    v-if="isVarNameNOPass && !haveSameName"
    class="have-same-name-text">
    {{ t('参数名存在空值') }}
  </div>
</template>
<script setup lang='tsx'>
  import { onMounted, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  interface Props {
    inputVariable: any;
    isEditMode: boolean;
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
  interface Emits {
    (e: 'configChange', isSame: boolean): void;
  }

  const props = defineProps<Props>();
  const emits = defineEmits<Emits>();
  const initList = ref<any[]>([]);
  const { t } = useI18n();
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
    label: '人员选择器',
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
      isPass: true,
      isDefaultValuePass: true,
    });
  };
  // 删除一项
  const handelDeleteItem = (index: number) => {
    paramList.value.splice(index, 1);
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
  const handelVarItem = (item: Record<string, any>) => {
    const updatedItem = { ...item, isPass: true, isDefaultValuePass: true };
    haveSameName.value = false;
    isVarNameNOPass.value = false;
    return updatedItem;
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
  const handleFrontendTypeChange = (index: number) => {
    const target: Record<string, any> = paramList.value[index];
    if (!target) return;
    if (target.field_category === 'person_select') {
      target.default_value = [];
    } else if (target.field_category === 'time_range_select') {
      target.default_value = [];
      target.time_range = Array.isArray(target.time_range) ? target.time_range : [];
    } else {
      target.default_value = '';
    }
  };
  // 校验 - 纯函数，不修改响应式状态，避免在模板渲染时触发递归更新
  const validatePass = () => {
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
        // 检查默认值
        if (item.required === 'true' && item.is_show !== 'true'  && item.time_range.length === 0) {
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
        // 检查默认值
        if (item.required === 'true' && item.is_show !== 'true'  && (item.default_value === '' || item.default_value === undefined || item.default_value === null)) {
          isDefaultValuePass = false;
        } else {
          isDefaultValuePass = true;
        }
      }
      // eslint-disable-next-line no-param-reassign
      item.isPass = isPass;
      // eslint-disable-next-line no-param-reassign
      item.isDefaultValuePass = isDefaultValuePass;
      return item;
    });
    // 判断是否存在默认值校验不通过的项
    const defaultValueResults = paramList.value.map((item: any) => item.isDefaultValuePass);
    const haveDefaultValueError = defaultValueResults.some((item: boolean) => item === false);
    // true 不通过 false 通过
    return haveEmptyVarName || haveSameVarName || haveDefaultValueError;
  };
  const isSetConfigsSuccess = ref(false);
  watch(() => paramList.value, (newValue) => {
    if (isSetConfigsSuccess.value && props.isEditMode) {
      // 增减了参数
      if (newValue.length !== initList.value.length) {
        emits('configChange', true);
      } else {
        // 判断特定字段是否改变
        const hasChanged = newValue.some((item: any, index: number) => {
          const oldItem = initList.value[index];
          // 如果 oldItem 不存在，认为已改变
          if (!oldItem) {
            return true;
          }
          if (item.field_category === 'time_range_select' || item.field_category === 'time-ranger') {
            // 时间范围选择器：仅 split_config、position 变更需要重新调试
            // 显示名/参数说明/是否必填/前端类型/默认值/是否可见 变更无需重新调试
            return JSON.stringify(item.split_config) !== JSON.stringify(oldItem.split_config)
              || item.position !== oldItem.position;
          }
          // 普通字段：仅 var_name、position 变更需要重新调试
          return item.var_name !== oldItem.var_name
            || item.position !== oldItem.position;
        });

        if (hasChanged) {
          emits('configChange', true);
        } else {
          emits('configChange', false);
        }
      }
    }
  }, {
    deep: true,
  });


  onMounted(() => {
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
      setTimeout(() => {
        isSetConfigsSuccess.value = true;
        initList.value = JSON.parse(JSON.stringify(paramList.value));
      }, 0);
    }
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
          defaultValue = item.time_range;
        } else if (item.field_category === 'person_select') {
          defaultValue = normalizePersonSelectValue(item.default_value);
        }
        return {
          ...item,
          // 生成唯一row_name
          raw_name: isTimeRange
            ? (item.split_config.end_field + item.split_config.start_field + item.position)
            : (item.var_name + item.position),
          default_value: defaultValue,
        };
      });
      // 删除isPass
      const cleanedData = data.map((item: any) => {
        const itemCopy = { ...item };
        delete itemCopy.isPass;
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
.render-field {
  display: flex;
  min-width: 640px;
  border: 1px solid var(--bk-theme-border-default);
  border-radius: var(--bk-theme-radius-8);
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
  display: flex;
  flex: 1;

  /* width: 180px; */
  border-left: 1px solid var(--bk-theme-border-default);
  align-items: center;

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
    width: 100%;

    .bk-input,
    .bk-date-picker-editor,
    .bk-select-trigger,
    .bk-select-tag,
    .date-picker {
      height: 42px !important;
      border: none;
    }

    .icon-wrapper {
      top: 6px;
    }

    .bk-input.is-focused:not(.is-readonly) {
      border: 1px solid var(--bk-theme-color-brand-2);
      outline: 0;
     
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

.field-header-row {
  display: flex;
  width: 100%;
  height: 42px;
  font-size: 12px;
  line-height: 40px;
  color: var(--bk-theme-text-strong);
  background: var(--bk-theme-surface-muted);

  .field-value {
    padding-left: var(--bk-theme-space-8);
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

.field-row {
  display: flex;
  width: 100%;
  font-size: 12px;
  line-height: 42px;
  color: var(--bk-theme-text-default);
  border-top: 1px solid var(--bk-theme-border-default);
}

.field-icon {
  margin-left: var(--bk-theme-space-16);
  font-size: 14px;
  color: var(--bk-theme-border-strong);
}

.var-name-rules {
  border: 1px solid red !important;
}

.var-split-rules {
  border: 1px solid red !important;
}

.default-value-box {
  border: 1px solid red !important;
}

.var-split {
  display: flex;

  &:first-child {
    border-bottom: 1px solid  var(--bk-theme-border-default);
  }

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
  width: 100%;
  height: 100%;
  min-height: 42px;
  cursor: pointer;

  .time-range-picker {
    width: 100%;
    height: 100%;
    min-height: 42px;

    :deep(.date-content) {
      width: 100%;
      height: 100%;
      min-height: 42px;
      cursor: pointer;
    }

    :deep(.date-picker-input) {
      width: 100%;
      height: 100%;
      min-height: 42px;
      cursor: pointer;
    }
  }
}
</style>

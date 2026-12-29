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
  <div
    v-for="(field, index) in linkFields"
    :key="index"
    class="table-fields">
    <div class="left-fields">
      <bk-form-item
        class="no-label"
        label-width="0"
        style="margin-bottom: 8px;">
        <select-verify
          ref="selectVerifyRef"
          :default-value="field.left_field.field_name"
          theme="background">
          <bk-select
            v-model="field.left_field.field_name"
            filterable
            :placeholder="t('请选择匹配字段')"
            @change="(value: string) => selectField(value, field.left_field, 'left')">
            <template #prefix>
              <span style="padding: 0 14px; color: #63656e; border-right: 1px solid #c4c6cc;">{{ t('字段') }}</span>
            </template>
            <bk-option
              v-for="item in leftFieldsList"
              :key="item.value"
              :label="item.label"
              :value="item.value" />
          </bk-select>
        </select-verify>
      </bk-form-item>
    </div>
    <div style="width: 46px; margin-bottom: 8px; text-align: center;">
      =
    </div>
    <div class="right-fields">
      <bk-form-item
        class="no-label"
        label-width="0"
        style="margin-bottom: 8px;">
        <select-verify
          ref="selectVerifyRef"
          :default-value="field.right_field.field_name"
          theme="background">
          <bk-select
            v-model="field.right_field.field_name"
            filterable
            :placeholder="t('请选择匹配字段')"
            @change="(value: string) => selectField(value, field.right_field, 'right')">
            <template #prefix>
              <span style="padding: 0 14px; color: #63656e; border-right: 1px solid #c4c6cc;">{{ t('字段') }}</span>
            </template>
            <bk-option
              v-for="item in rightFieldsList"
              :key="item.value"
              :label="item.label"
              :value="item.value" />
          </bk-select>
        </select-verify>
      </bk-form-item>
    </div>
    <div class="icon-group">
      <audit-icon
        style="margin-right: 10px; cursor: pointer;"
        type="add-fill"
        @click="handleAdd" />
      <audit-icon
        v-if="linkFields.length > 1"
        style="cursor: pointer;"
        type="reduce-fill"
        @click="() => handleDelete(index)" />
    </div>
  </div>
</template>
<script setup lang="ts">
  import { ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  import StrategyManageService from '@service/strategy-manage';

  interface FieldItem {
    field_type: string;
    label: string;
    value: string;
  }

  interface Exposes {
    getValue: () => Promise<any>;
    clearFields: () => void;
  }

  interface Props {
    leftTableRtId: string | Array<string>
    rightTableRtId: string | Array<string>
  }

  const props = defineProps<Props>();

  const { t } = useI18n();
  const selectVerifyRef = ref();

  const linkFields = defineModel<Array<{
    left_field: {
      field_name: string,
      display_name: string,
    };
    right_field: {
      field_name: string,
      display_name: string,
    };
  }>>('linkFields', {
    required: true,
  });

  const leftFieldsList = ref<Array<FieldItem>>([]);
  const rightFieldsList = ref<Array<FieldItem>>([]);

  const selectField = (value: string, field: {
    field_name: string,
    display_name: string,
  }, type: 'left' | 'right') => {
    if (type === 'left') {
      const resultItem = leftFieldsList.value.find(item => item.value === value);
      // eslint-disable-next-line no-param-reassign
      field.display_name = resultItem ? resultItem.label : '';
    } else {
      const resultItem = rightFieldsList.value.find(item => item.value === value);
      // eslint-disable-next-line no-param-reassign
      field.display_name = resultItem ? resultItem.label : '';
    }
  };

  // 新增
  const handleAdd = () => {
    linkFields.value?.push({
      left_field: {
        field_name: '',
        display_name: '',
      },
      right_field: {
        field_name: '',
        display_name: '',
      },
    });
  };

  // 删除
  const handleDelete = (index: number) => {
    linkFields.value?.splice(index, 1);
  };

  const fetchTableFields = (id: string, isLeftTable: boolean) => {
    StrategyManageService.fetchTableRtFields({
      table_id: id,
    }).then((data) => {
      if (isLeftTable) {
        leftFieldsList.value = data;
        linkFields.value = linkFields.value.map(item => ({
          right_field: item.right_field,
          left_field: leftFieldsList.value.find(fieldItem => fieldItem.value === item.left_field.field_name)
            ? item.left_field
            : {
              field_name: '',
              display_name: '',
            },
        }));
      } else {
        rightFieldsList.value = data;
        linkFields.value = linkFields.value.map(item => ({
          left_field: item.left_field,
          right_field: rightFieldsList.value.find(fieldItem => fieldItem.value === item.right_field.field_name)
            ? item.right_field
            : {
              field_name: '',
              display_name: '',
            },
        }));
      }
    });
  };

  const stripEncodedTableId = (id: string) => {
    const sepIndex = id.indexOf('__');
    if (sepIndex <= 0) return id;
    const encodedType = id.slice(0, sepIndex);
    return /^[A-Za-z][A-Za-z0-9]*$/.test(encodedType)
      ? id.slice(sepIndex + 2)
      : id;
  };

  const lastFetchedTableId = {
    left: '',
    right: '',
  };

  const getTableFields = (id: string | string[], isLeftTable: boolean) => {
    const side = isLeftTable ? 'left' : 'right';
    if (id && id.length) {
      const rawId = Array.isArray(id) ? id[id.length - 1] : id;
      const tableId = stripEncodedTableId(String(rawId));
      // 级联中间节点或仍带类型前缀的值不能拿去查字段
      if (!tableId || tableId.includes('__') || /^(MineBizRt|BizRt|EventLog|LinkTable)$/.test(tableId)) {
        return;
      }
      if (lastFetchedTableId[side] === tableId) {
        return;
      }
      lastFetchedTableId[side] = tableId;
      fetchTableFields(tableId, isLeftTable);
    } else {
      lastFetchedTableId[side] = '';
      if (isLeftTable) {
        leftFieldsList.value = [];
      } else {
        rightFieldsList.value = [];
      }
    }
  };

  // 监听左边表字段
  watch(() => props.leftTableRtId, (data) => {
    getTableFields(data, true);
  }, {
    immediate: true,
  });

  // 监听右边表字段
  watch(() => props.rightTableRtId, (data) => {
    getTableFields(data, false);
  }, {
    immediate: true,
  });

  defineExpose<Exposes>({
    clearFields() {
      if (!selectVerifyRef.value) return;
      (selectVerifyRef.value as { clearFields: () => void }[]).map(item => item.clearFields());
    },
    getValue() {
      return Promise.all((selectVerifyRef.value as { getValue: () => any }[])?.map(item => item.getValue()));
    },
  });
</script>
<style scoped lang="postcss">
.table-fields {
  display: grid;
  grid-template-columns: 1fr auto 1fr auto;
  gap: var(--bk-theme-space-8);
  align-items: center;

  .icon-group {
    width: 36px;
    margin-bottom: var(--bk-theme-space-8);
    font-size: 14px;
    color: var(--bk-theme-border-strong);
  }
}
</style>

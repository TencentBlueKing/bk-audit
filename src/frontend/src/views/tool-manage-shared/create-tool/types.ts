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
/**
 * 工具创建/编辑 - 公共类型定义
 */

/** 场景/系统级参数默认值覆盖（后端 config.default_value_overrides） */
export interface DefaultValueOverrides {
  scenes?: Record<string, Record<string, any>>;
  systems?: Record<string, Record<string, any>>;
}

export type VisibilityType =
  | 'all_visible'
  | 'all_scenes'
  | 'all_systems'
  | 'specific_scenes'
  | 'specific_systems'
  | 'scenes_and_systems';

/** 可见范围（后端 visibility） */
export interface VisibilityScopePayload {
  visibility_type: VisibilityType;
  scene_ids: number[];
  system_ids: string[];
}

// 表单数据接口
export interface FormData {
  uid?: string; // 工具uid
  scene_id?: string; // 场景ID，场景级工具创建/编辑时使用
  scope_id?: string; // 作用域ID，用于接口传参
  source?: string;
  users?: string[];
  name: string;
  tags: string[];
  description: string;
  /** 是否在工具广场展示：published 展示，unpublished 不展示 */
  status?: 'published' | 'unpublished';
  tool_type: string;
  /** API 工具使用场景。空用途按后台展示为数据查询。 */
  usage_scene?: '' | 'data_query' | 'data_analysis';
  display_purpose?: 'query' | 'analysis';
  updated_at: string;
  updated_by: string;
  is_bkvision: boolean;
  updated_time: string | null;
  data_search_config_type: string;
  // 可见范围（平铺字段，提交时组装为 visibility 对象；平台级使用，场景级可不填）
  visibility_type?: VisibilityType;
  scene_ids: number[]; // 审计场景 ID 列表
  system_ids: string[]; // 接入系统 ID 列表（与 meta 接口 id / system_id 一致）
  // 各场景/系统的参数覆盖配置 key: `${type}-${id}` (scene-1 / system-5)
  scene_param_overrides?: Record<string, SceneParamOverride>;
  // 提交时的 visibility 字段（符合后端协议）
  visibility?: VisibilityScopePayload;
  // 提交时的 namespace 字段（后端协议字段名，对应表单的 source）
  namespace?: string;
  config: {
    referenced_tables: Array<{
      table_name: string | null;
      alias: string | null;
      permission: {
        result: boolean;
      };
    }>;
    input_variable: Array<{
      raw_name: string;
      display_name: string;
      description: string;
      required: boolean;
      is_show?: boolean;
      field_category: string;
      default_value: any;
      raw_default_value?: any;
      is_default_value?: boolean;
      choices: Array<{
        key: string;
        name: string;
      }>;
    }>;
    output_fields: Array<{
      raw_name: string;
      display_name: string;
      description: string;
      drill_config: Array<{
        tool: {
          uid: string;
          version: number;
        };
        drill_name: string;
        config: Array<{
          source_field: string;
          target_value_type: string;
          target_value: string;
        }>;
      }>;
      enum_mappings: {
        collection_id: string;
        mappings: Array<{
          key: string;
          name: string;
        }>;
      };
    }>;
    sql: string;
    uid: string;
    default_value_overrides?: DefaultValueOverrides;
    usage_restrictions?: {
      scenes?: Record<string, Array<{
        id: string;
        kind: 'allowed_values';
        param: 'type';
        allowed: string[];
      }>>;
      systems?: Record<string, Array<{
        id: string;
        kind: 'allowed_values';
        param: 'type';
        allowed: string[];
      }>>;
    };
    output_config: {
      enable_grouping: boolean;
      groups: Array<{
        name: string;
        output_fields: any[];
      }>;
      enable_pagination?: boolean;
      pagination_config?: Array<{
        list_field: string;
        total_field: string;
        page_param: {
          raw_name: string;
          var_name: string;
        };
        page_size_param: {
          raw_name: string;
          var_name: string;
        };
        default_page: number;
        default_page_size: number;
        position: string;
      }>;
      result_schema?: {
        tree_data?: string | any[] | Record<string, any>;
        kind?: 'json' | 'files' | 'mixed';
      };
      last_debug_execution_id?: string;
    };
  };
}

// 图表列表模型
export interface ChartListModel {
  uid: string;
  name: string;
  share: Array<{
    uid: string;
    name: string;
  }>;
}

// 场景/系统级参数覆盖配置
export interface SceneParamOverride {
  target_id: number | string; // 场景 scene_id（number）或系统 system_id（string）
  target_type: 'scene' | 'system';
  target_name: string;     // 显示名称
  override_param_keys: string[]; // 选中的参数 raw_name 列表
  param_default_values: Record<string, any>; // key=raw_name, value=默认值
}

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

/** 与 services/web/query/utils/json_path.py validate_log_json_keys 一致 */
export const LOG_JSON_KEY_MESSAGE = '字段子键不支持空白、控制字符、双引号、反斜杠或星号';

export const hasUnsupportedLogJsonKeyChar = (key: string) => {
  for (const char of key) {
    const code = char.codePointAt(0) ?? 0;
    if (
      /\s/u.test(char)
      || char === '\\'
      || char === '"'
      || char === '*'
      || code <= 0x1f
      || (code >= 0x7f && code <= 0x9f)
    ) {
      return true;
    }
  }
  return false;
};

/** 检索条件字段键形如 ["raw_name", "子键"]，子键命中后台限制时返回 true */
export const conditionKeyHasUnsupportedJsonKey = (fieldKey: string) => {
  if (!fieldKey.startsWith('[') || !fieldKey.endsWith(']')) {
    return false;
  }
  try {
    const parsed = JSON.parse(fieldKey);
    if (!Array.isArray(parsed) || parsed.length < 2) {
      return false;
    }
    return parsed.slice(1).some(item => typeof item === 'string' && hasUnsupportedLogJsonKeyChar(item));
  } catch {
    return false;
  }
};

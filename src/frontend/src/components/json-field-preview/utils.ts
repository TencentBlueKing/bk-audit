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

/** 转义 HTML，避免 JSON 注入 */
const escapeHtml = (text: string) => text
  .replace(/&/g, '&amp;')
  .replace(/</g, '&lt;')
  .replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;')
  .replace(/'/g, '&#39;');

/** 尝试解析为非空 plain object（不含数组） */
export const tryParseJsonObject = (value: unknown): Record<string, unknown> | null => {
  if (value === undefined || value === null) return null;

  if (typeof value === 'object') {
    if (Array.isArray(value)) return null;
    const keys = Object.keys(value as Record<string, unknown>);
    if (!keys.length) return null;
    return value as Record<string, unknown>;
  }

  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  if (!trimmed.startsWith('{') || !trimmed.endsWith('}')) return null;
  try {
    const parsed = JSON.parse(trimmed);
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null;
    if (!Object.keys(parsed).length) return null;
    return parsed as Record<string, unknown>;
  } catch {
    return null;
  }
};

/** 解析内容为 JSON 对象或数组的字符串，其余原样返回 */
const parseJsonContainerText = (text: string): unknown => {
  const trimmed = text.trim();
  const isContainer = (trimmed.startsWith('{') && trimmed.endsWith('}'))
    || (trimmed.startsWith('[') && trimmed.endsWith(']'));
  if (!isContainer) return text;
  try {
    let hasUnsafeInteger = false;
    const parsed = JSON.parse(trimmed, (_key, item) => {
      if (Number.isInteger(item) && !Number.isSafeInteger(item)) hasUnsafeInteger = true;
      return item;
    });
    // 超出安全范围的整数解析后会失真，保留原字符串
    return hasUnsafeInteger ? text : parsed;
  } catch {
    return text;
  }
};

/** 逐层展开字符串里的 JSON 对象或数组，不修改入参 */
export const expandNestedJson = (value: unknown): unknown => {
  if (typeof value === 'string') {
    const parsed = parseJsonContainerText(value);
    return typeof parsed === 'string' ? parsed : expandNestedJson(parsed);
  }
  if (Array.isArray(value)) return value.map(expandNestedJson);
  if (value && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, expandNestedJson(item)]));
  }
  return value;
};

/**
 * 表格预览：按常规紧凑 JSON 字符串展示完整字段，
 * 超长由单元格 CSS ellipsis 按列宽裁剪为「...」。
 */
export const getJsonCompactPreview = (obj: Record<string, unknown>): string => {
  try {
    return JSON.stringify(obj);
  } catch {
    return '';
  }
};

/** 格式化完整 JSON 文本（复制 / 纯文本兜底） */
export const getJsonPrettyText = (value: unknown): string => {
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
};

const renderJsonValueHtml = (value: unknown, indent: number): string => {
  const pad = '  '.repeat(indent);
  const nextPad = '  '.repeat(indent + 1);

  if (value === null) {
    return '<span class="json-literal">null</span>';
  }
  if (typeof value === 'boolean' || typeof value === 'number') {
    return `<span class="json-literal">${escapeHtml(String(value))}</span>`;
  }
  if (typeof value === 'string') {
    return `<span class="json-string">"${escapeHtml(value)}"</span>`;
  }
  if (Array.isArray(value)) {
    if (!value.length) return '[]';
    const items = value
      .map(item => `${nextPad}${renderJsonValueHtml(item, indent + 1)}`)
      .join(',\n');
    return `[\n${items}\n${pad}]`;
  }
  if (typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>);
    if (!entries.length) return '{}';
    const lines = entries.map(([key, child], index) => {
      const comma = index < entries.length - 1 ? ',' : '';
      return `${nextPad}<span class="json-key">"${escapeHtml(key)}"</span>: ${renderJsonValueHtml(child, indent + 1)}${comma}`;
    });
    return `{\n${lines.join('\n')}\n${pad}}`;
  }
  return `<span class="json-string">"${escapeHtml(String(value))}"</span>`;
};

/** 生成带简单语法高亮的 JSON HTML（key 蓝色） */
export const getJsonHighlightHtml = (value: unknown): string => renderJsonValueHtml(value, 0);

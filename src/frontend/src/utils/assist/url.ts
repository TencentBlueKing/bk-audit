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
import _ from 'lodash';

export const parseURL = (url: string) => {
  const a = document.createElement('a');
  a.href = url;

  return {
    source: url,
    protocol: a.protocol.replace(':', ''),
    host: a.hostname,
    pathname: a.pathname.replace(/\/?$/, '/'),
    port: a.port,
    search: a.search.replace(/^\?/, ''),
    hash: a.hash.replace('#', ''),
    origin: a.origin,
  };
};


export const buildURLParams = (params: any) => {
  function forEach(obj:any, fn:any) {
    // Don't bother if no value provided
    if (obj === null || typeof obj === 'undefined') {
      return;
    }

    // Force an array if not already something iterable
    if (typeof obj !== 'object') {
      /* eslint no-param-reassign:0*/
      obj = [obj];
    }

    if (_.isArray(obj)) {
      // Iterate over array values
      for (let i = 0, l = obj.length; i < l; i++) {
        fn(obj[i], i, obj);
      }
    } else {
      // Iterate over object keys
      Object.keys(obj).forEach((key) => {
        if (Object.prototype.hasOwnProperty.call(obj, key)) {
          fn(obj[key], key, obj);
        }
      });
    }
  }
  function encode(val:string) {
    return encodeURIComponent(val)
      .replace(/%40/gi, '@')
      .replace(/%3A/gi, ':')
      .replace(/%24/g, '$')
      .replace(/%2C/gi, ',')
      .replace(/%20/g, '+')
      .replace(/%5B/gi, '[')
      .replace(/%5D/gi, ']');
  }
  /* eslint no-param-reassign:0*/
  if (!params) {
    return '';
  }

  const parts: Array<string> = [];

  forEach(params, (val:any, key: any) => {
    if (val === null || typeof val === 'undefined') {
      return;
    }

    if (_.isArray(val)) {
      if (key !== 'sort') {
        key = `${key}[]`;
      }
    } else {
      val = [val];
    }

    forEach(val, (v:any) => {
      if (_.isDate(v)) {
        v = v.toISOString();
      } else if (_.isObject(v)) {
        v = JSON.stringify(v);
      }
      parts.push(`${encode(key)}=${encode(v)}`);
    });
  });
  return parts.join('&');
};

/** 判断当前页面是否为浏览器刷新（F5 / 刷新按钮）进入 */
export const isPageReload = (): boolean => {
  if (typeof performance === 'undefined' || typeof performance.getEntriesByType !== 'function') {
    return false;
  }
  const [navigation] = performance.getEntriesByType('navigation') as PerformanceNavigationTiming[];
  return navigation?.type === 'reload';
};

type RouteIdCarrier = {
  params: Record<string, any>;
  query: Record<string, any>;
};

const pickRouteId = (value: unknown) => {
  const raw = Array.isArray(value) ? value[0] : value;
  if (typeof raw !== 'string') return '';
  const text = raw.trim();
  // isShowSideBar 的 "true" 曾被误当成系统 ID
  if (!text || text === 'true') return '';
  return text;
};

/** 系统接入把 ID 放在 query.systemId，详情页和新建页放在 params.id / params.systemId。 */
export const readRouteSystemId = (route: RouteIdCarrier) => (
  pickRouteId(route.params.systemId)
  || pickRouteId(route.params.id)
  || pickRouteId(route.query.systemId)
);

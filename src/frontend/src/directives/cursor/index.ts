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
import type {
  ObjectDirective,
} from 'vue';

import './index.css';

interface CursorState {
  mouseEnterHandler: (event: MouseEvent) => void;
  mouseMoveHandler: (event: MouseEvent) => void;
  mouseLeaveHandler: (event: MouseEvent) => void;
  docMoveHandler?: (event: MouseEvent) => void;
  element?: HTMLElement;
}

interface Cursor {
  __bk_audit_cursor__: CursorState;
}

type TargetEl = HTMLElement & Cursor


/* eslint-disable no-param-reassign,no-underscore-dangle */

const removeLock = function (el: HTMLElement & Cursor) {
  const state = el.__bk_audit_cursor__;
  if (!state) {
    return;
  }
  state.element?.remove();
  state.element = undefined;
  if (state.mouseMoveHandler) {
    el.removeEventListener('mousemove', state.mouseMoveHandler);
  }
  if (state.docMoveHandler) {
    document.removeEventListener('mousemove', state.docMoveHandler);
    state.docMoveHandler = undefined;
  }
};

const init = function (el: HTMLElement & Cursor) {
  el.__bk_audit_cursor__.mouseMoveHandler = function (event: MouseEvent): void {
    const lock = el.__bk_audit_cursor__.element;
    if (!lock) {
      return;
    }
    lock.style.left = `${event.pageX + 12}px`;
    lock.style.top = `${event.pageY}px`;
  };
  el.__bk_audit_cursor__.mouseEnterHandler = function (event: MouseEvent) {
    removeLock(el);
    const element = document.createElement('div');
    element.style.position = 'absolute';
    element.style.zIndex = '999999';
    element.style.width = '18px';
    element.style.height = '18px';
    element.style.left = `${event.pageX + 12}px`;
    element.style.top = `${event.pageY}px`;
    element.classList.add('cursor-element');
    el.__bk_audit_cursor__.element = element;
    document.body.appendChild(element);
    el.addEventListener('mousemove', el.__bk_audit_cursor__.mouseMoveHandler);
    el.__bk_audit_cursor__.docMoveHandler = function () {
      if (!el.isConnected || !el.matches(':hover')) {
        removeLock(el);
      }
    };
    document.addEventListener('mousemove', el.__bk_audit_cursor__.docMoveHandler);
  };

  el.__bk_audit_cursor__.mouseLeaveHandler = function () {
    removeLock(el);
  };
  el.addEventListener('mouseenter', el.__bk_audit_cursor__.mouseEnterHandler);
  el.addEventListener('mouseleave', el.__bk_audit_cursor__.mouseLeaveHandler);
};

const destroy = function (el: HTMLElement & Cursor) {
  const state = el.__bk_audit_cursor__;
  if (!state) {
    return;
  }
  removeLock(el);
  el.removeEventListener('mouseenter', state.mouseEnterHandler);
  el.removeEventListener('mouseleave', state.mouseLeaveHandler);
  el.__bk_audit_cursor__ = {} as Cursor['__bk_audit_cursor__'];
};

export default {
  mounted(el: HTMLElement) {
    (el as TargetEl).__bk_audit_cursor__ = {} as Cursor['__bk_audit_cursor__'];
    init(el as TargetEl);
  },
  update(el: HTMLElement) {
    destroy(el as TargetEl);
    init(el as TargetEl);
  },
  unmounted(el: HTMLElement) {
    destroy(el as TargetEl);
  },
} as ObjectDirective;


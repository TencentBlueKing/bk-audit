import DOMPurify from 'dompurify';
import MarkdownIt from 'markdown-it';

const markdown = new MarkdownIt({ html: true, linkify: false });

const WECOM_COLORS = ['info', 'comment', 'warning'];
const LEVEL_CLASSES: Record<string, string> = {
  高: 'level-high',
  中: 'level-mid',
  低: 'level-low',
};
const MAIL_HTML_PATTERN = /<\/?(?:p|div|h[1-6]|ul|ol|li|br|hr|a|span|strong|b|em|i|u|s|table|tr|td|th|font|blockquote|pre|code|img)\b[^>]*>/i;

export interface PreviewPiece {
  type: 'title' | 'field' | 'text' | 'action';
  label: string;
  html: string;
}

const toContainer = (html: string) => {
  const template = document.createElement('template');
  template.innerHTML = DOMPurify.sanitize(html, {
    FORBID_TAGS: ['style', 'form', 'input', 'button', 'textarea', 'select'],
    FORBID_ATTR: ['style', 'id', 'class'],
  });
  const container = document.createElement('div');
  container.appendChild(template.content);
  return container;
};

const textNodes = (root: Node) => {
  const nodes: Text[] = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let node = walker.nextNode();
  while (node) {
    nodes.push(node as Text);
    node = walker.nextNode();
  }
  return nodes;
};

const wrapNodes = (className: string, content: Node) => {
  const span = document.createElement('span');
  span.className = className;
  span.appendChild(content);
  return span;
};

const applyWecomColors = (root: HTMLElement) => {
  Array.from(root.querySelectorAll('font')).forEach((font) => {
    const color = (font.getAttribute('color') || '').trim().toLowerCase();
    const span = document.createElement('span');
    if (WECOM_COLORS.includes(color)) {
      span.className = `wecom-${color}`;
    }
    span.append(...Array.from(font.childNodes));
    font.replaceWith(span);
  });
};

const applyLinks = (root: HTMLElement, href?: string) => {
  Array.from(root.querySelectorAll('a')).forEach((link) => {
    if (!href) {
      link.removeAttribute('href');
      return;
    }
    link.setAttribute('href', href);
    link.setAttribute('target', '_blank');
    link.setAttribute('rel', 'noopener noreferrer');
  });
};

const applyLevel = (value: HTMLElement, label: string) => {
  if (label.replace(/[:：\s]/g, '') !== '风险等级') {
    return;
  }
  const level = LEVEL_CLASSES[(value.textContent || '').trim()];
  if (level) {
    value.classList.add(level);
  }
};

const splitField = (root: HTMLElement) => {
  const node = textNodes(root).find(item => /[:：]/.test(item.data));
  if (!node) {
    return null;
  }
  const index = node.data.search(/[:：]/);
  const range = document.createRange();
  range.setStart(root, 0);
  range.setEnd(node, index + 1);
  const labelText = range.toString().trim();
  if (labelText.length < 2 || labelText.length > 20 || /https?[:：]$/i.test(labelText)) {
    return null;
  }
  const label = wrapNodes('field-label', range.extractContents());
  const rest = document.createDocumentFragment();
  rest.append(...Array.from(root.childNodes));
  const value = wrapNodes('field-value', rest);
  Array.from(value.querySelectorAll('span')).forEach((span) => {
    if (!span.textContent && !span.querySelector('img')) {
      span.remove();
    }
  });
  applyLevel(value, labelText);
  root.append(label, value);
  return labelText;
};

const renderInline = (source: string, href: string) => {
  const root = toContainer(markdown.renderInline(source));
  applyWecomColors(root);
  applyLinks(root, href);
  return root;
};

export function parsePreview(body: string, href: string): PreviewPiece[] {
  const pieces: PreviewPiece[] = [];
  body.split(/\r?\n/).forEach((raw) => {
    const line = raw.replace(/[\u200b\ufeff]/g, '').trim();
    if (!line) {
      return;
    }
    const title = line.match(/^\*\*((?:(?!\*\*).)+)\*\*$/) || line.match(/^#{1,6}\s+(.+)$/);
    if (title) {
      pieces.push({ type: 'title', label: '', html: renderInline(title[1], href).innerHTML });
      return;
    }
    const action = line.match(/^\[([^\]]+)\]\(([^)]*)\)$/);
    if (action) {
      const label = renderInline(action[1], href).textContent || action[1];
      pieces.push({ type: 'action', label, html: '' });
      return;
    }
    const quote = line.match(/^>\s*(.*)$/);
    if (quote) {
      const root = renderInline(quote[1], href);
      const label = splitField(root);
      pieces.push(label
        ? { type: 'field', label, html: root.innerHTML }
        : { type: 'text', label: '', html: root.innerHTML });
      return;
    }
    const bullet = line.match(/^[-*+]\s+(.+)$/);
    const source = bullet ? `• ${bullet[1]}` : line;
    pieces.push({ type: 'text', label: '', html: renderInline(source, href).innerHTML });
  });
  return pieces;
}

export const isMailHtml = (content: string) => MAIL_HTML_PATTERN.test(content);

const highlightVariables = (root: HTMLElement) => {
  textNodes(root).forEach((node) => {
    const text = node.data;
    const pattern = /\{\{[^}]+\}\}/g;
    let matched = pattern.exec(text);
    if (!matched) {
      return;
    }
    const fragment = document.createDocumentFragment();
    let last = 0;
    while (matched) {
      fragment.append(text.slice(last, matched.index));
      fragment.append(wrapNodes('variable', document.createTextNode(matched[0])));
      last = matched.index + matched[0].length;
      matched = pattern.exec(text);
    }
    fragment.append(text.slice(last));
    node.replaceWith(fragment);
  });
};

const colorMailLevels = (root: HTMLElement) => {
  textNodes(root).forEach((node) => {
    const matched = node.data.match(/^(\s*风险等级\s*[:：]\s*)([高中低])(\s*)$/);
    if (!matched) {
      return;
    }
    const fragment = document.createDocumentFragment();
    fragment.append(
      matched[1],
      wrapNodes(LEVEL_CLASSES[matched[2]], document.createTextNode(matched[2])),
      matched[3],
    );
    node.replaceWith(fragment);
  });
};

export function renderMailSourceHtml(content: string) {
  const root = toContainer(content);
  applyWecomColors(root);
  applyLinks(root);
  highlightVariables(root);
  return root.innerHTML;
}

export function renderMailPreviewHtml(content: string, href: string) {
  const root = toContainer(content);
  applyWecomColors(root);
  applyLinks(root, href);
  colorMailLevels(root);
  return root.innerHTML;
}

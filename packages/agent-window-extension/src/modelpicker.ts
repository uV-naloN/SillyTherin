// Copyright (c) Jupyter Development Team.
// Distributed under the terms of the Modified BSD License.

import type { TranslationBundle } from '@jupyterlab/translation';
import type { IPicker, IPickerOption } from './client';
import { setShown } from './motion';

const RECENT_KEY = 'sillytherin-agent-recent-models';
const RECENT_MAX = 4;

function make<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className = '',
  text = ''
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

function svg(path: string, size = 14): string {
  return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${path}"/></svg>`;
}

/** "Vendor: Model" names split in two; names without a vendor keep it empty. */
function split(name: string): { vendor: string; model: string } {
  const at = name.indexOf(': ');
  return at > 0
    ? { vendor: name.slice(0, at), model: name.slice(at + 2) }
    : { vendor: '', model: name };
}

/** Add `text` to `parent`, marking each part that matches a search word. */
function addMarked(parent: HTMLElement, text: string, words: string[]): void {
  const lower = text.toLowerCase();
  const hits: [number, number][] = [];
  for (const w of words) {
    const at = lower.indexOf(w);
    if (at >= 0) {
      hits.push([at, at + w.length]);
    }
  }
  hits.sort((a, b) => a[0] - b[0]);
  let pos = 0;
  for (const [start, end] of hits) {
    if (start < pos) {
      continue;
    }
    parent.append(document.createTextNode(text.slice(pos, start)));
    parent.append(make('mark', '', text.slice(start, end)));
    pos = end;
  }
  parent.append(document.createTextNode(text.slice(pos)));
}

/**
 * The model chooser in the composer: a button that opens a searchable list,
 * grouped by vendor, with recently used models first.
 */
export class ModelPicker {
  constructor(private _trans: TranslationBundle) {
    this.node = make('div', 'jp-AgentModel');
    this.node.hidden = true;

    this._button = make('button', 'jp-AgentModel-button');
    this._button.type = 'button';
    this._button.setAttribute('aria-haspopup', 'listbox');
    this._button.setAttribute('aria-expanded', 'false');
    this._label = make('span', 'jp-AgentModel-label');
    const chevron = make('span', 'jp-AgentModel-chevron');
    chevron.innerHTML = svg('M6 15l6-6 6 6', 12);
    this._button.append(this._label, chevron);
    this._button.addEventListener('click', () => this.open(!this._open));

    this._menu = make('div', 'jp-AgentModel-menu');
    this._menu.hidden = true;
    const search = make('label', 'jp-AgentModel-search');
    search.innerHTML = svg(
      'M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.3-4.3'
    );
    this._input = make('input');
    this._input.type = 'text';
    this._input.placeholder = _trans.__('Search models');
    this._input.setAttribute('aria-label', _trans.__('Search models'));
    this._input.setAttribute('role', 'combobox');
    this._input.setAttribute('aria-expanded', 'true');
    this._input.setAttribute('aria-controls', 'jp-AgentModel-list');
    this._input.addEventListener('input', () => {
      this._active = 0;
      this._render();
    });
    this._input.addEventListener('keydown', e => this._key(e));
    this._count = make('span', 'jp-AgentModel-count');
    search.append(this._input, this._count);
    this._list = make('div', 'jp-AgentModel-list');
    this._list.id = 'jp-AgentModel-list';
    this._list.setAttribute('role', 'listbox');
    this._list.setAttribute('aria-label', _trans.__('Models'));
    this._menu.append(search, this._list);
    this.node.append(this._button, this._menu);

    this._outside = (e: PointerEvent) => {
      if (!this.node.contains(e.target as Node)) {
        this.open(false);
      }
    };
  }

  readonly node: HTMLElement;

  get value(): string {
    return this._value;
  }

  setPicker(picker?: IPicker): void {
    this._options = picker?.options ?? [];
    this.node.hidden = this._options.length === 0;
    this._value =
      this._options.find(o => o.selected)?.id ?? this._options[0]?.id ?? '';
    this._renderButton();
    if (this._open) {
      this._render();
    }
  }

  open(open: boolean): void {
    if (open === this._open) {
      return;
    }
    this._open = open;
    this._button.setAttribute('aria-expanded', String(open));
    setShown(this._menu, open);
    if (open) {
      this._input.value = '';
      this._active = -1;
      this._render();
      document.addEventListener('pointerdown', this._outside, true);
      this._input.focus();
      this._list
        .querySelector<HTMLElement>('[aria-selected="true"]')
        ?.scrollIntoView({ block: 'center' });
    } else {
      document.removeEventListener('pointerdown', this._outside, true);
    }
  }

  dispose(): void {
    document.removeEventListener('pointerdown', this._outside, true);
  }

  private _renderButton(): void {
    const current = this._options.find(o => o.id === this._value);
    const { model } = split(current?.name ?? '');
    this._label.textContent = model || this._trans.__('Model');
    const full = current
      ? `${current.group ? `${current.group} · ` : ''}${current.name}`
      : '';
    this._button.title = full;
    this._button.setAttribute(
      'aria-label',
      `${this._trans.__('Model')}: ${full || this._trans.__('none')}`
    );
  }

  private _recent(): string[] {
    try {
      const saved = JSON.parse(localStorage.getItem(RECENT_KEY) ?? '[]');
      return Array.isArray(saved)
        ? saved.filter((x): x is string => typeof x === 'string')
        : [];
    } catch {
      return [];
    }
  }

  private _remember(id: string): void {
    const recent = [id, ...this._recent().filter(x => x !== id)].slice(
      0,
      RECENT_MAX
    );
    try {
      localStorage.setItem(RECENT_KEY, JSON.stringify(recent));
    } catch {
      // Storage may be blocked; the list then has no recent section.
    }
  }

  private _pick(id: string): void {
    this._value = id;
    this._remember(id);
    this._renderButton();
    this.open(false);
    this._button.focus();
    // a short flash on the button confirms the change
    this._button.dataset.changed = 'false';
    void this._button.offsetWidth;
    this._button.dataset.changed = 'true';
  }

  /** Every word of the query must appear in the model, its vendor, provider or id. */
  private _matches(words: string[]): IPickerOption[] {
    if (!words.length) {
      return this._options;
    }
    return this._options.filter(o => {
      const hay = `${o.group ?? ''} ${o.name} ${o.id}`.toLowerCase();
      return words.every(w => hay.includes(w));
    });
  }

  private _render(): void {
    const t = this._trans;
    const words = this._input.value.toLowerCase().split(/\s+/).filter(Boolean);
    const found = this._matches(words);
    this._rows = [];
    this._list.replaceChildren();
    this._count.textContent = words.length ? String(found.length) : '';

    if (!found.length) {
      const empty = make('div', 'jp-AgentModel-empty');
      empty.append(
        make('div', 'jp-AgentModel-emptyTitle', t.__('No models found')),
        make('div', '', t.__('Try a vendor, a model name or a size.'))
      );
      this._list.append(empty);
      return;
    }

    const sections: [string, IPickerOption[]][] = [];
    if (!words.length) {
      const recent = this._recent()
        .map(id => this._options.find(o => o.id === id))
        .filter((o): o is IPickerOption => !!o);
      if (recent.length) {
        sections.push([t.__('Recent'), recent]);
      }
    }
    const byVendor = new Map<string, IPickerOption[]>();
    for (const o of found) {
      const vendor = split(o.name).vendor || o.group || t.__('Other');
      const list = byVendor.get(vendor) ?? [];
      list.push(o);
      byVendor.set(vendor, list);
    }
    sections.push(...byVendor);

    for (const [title, options] of sections) {
      const group = make('div', 'jp-AgentModel-group');
      group.setAttribute('role', 'group');
      group.setAttribute('aria-label', title);
      group.append(make('div', 'jp-AgentModel-groupHead', title));
      for (const o of options) {
        group.append(this._row(o, words));
      }
      this._list.append(group);
    }
    if (this._active >= 0) {
      this._activate(Math.min(this._active, this._rows.length - 1), false);
    }
  }

  private _row(o: IPickerOption, words: string[]): HTMLElement {
    const row = make('div', 'jp-AgentModel-option');
    row.id = `jp-AgentModel-${this._rows.length}`;
    row.setAttribute('role', 'option');
    row.setAttribute('aria-selected', String(o.id === this._value));
    const text = make('span', 'jp-AgentModel-text');
    const name = make('span', 'jp-AgentModel-name');
    addMarked(name, split(o.name).model, words);
    const id = make('span', 'jp-AgentModel-id');
    addMarked(id, o.id, words);
    text.append(name, id);
    const check = make('span', 'jp-AgentModel-check');
    check.innerHTML = svg('M5 12l5 5L20 7');
    row.append(text);
    if (o.group) {
      row.append(make('span', 'jp-AgentModel-provider', o.group));
    }
    row.append(check);
    const index = this._rows.length;
    row.addEventListener('pointermove', () => {
      if (this._active !== index) {
        this._activate(index, false);
      }
    });
    row.addEventListener('click', () => this._pick(o.id));
    this._rows.push({ node: row, id: o.id });
    return row;
  }

  private _activate(index: number, scroll = true): void {
    this._rows[this._active]?.node.removeAttribute('data-active');
    this._active = index;
    const row = this._rows[index];
    if (!row) {
      this._input.removeAttribute('aria-activedescendant');
      return;
    }
    row.node.dataset.active = 'true';
    this._input.setAttribute('aria-activedescendant', row.node.id);
    if (scroll) {
      row.node.scrollIntoView({ block: 'nearest' });
    }
  }

  private _key(e: KeyboardEvent): void {
    const count = this._rows.length;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (!count) {
        return;
      }
      const step = e.key === 'ArrowDown' ? 1 : -1;
      this._activate((this._active + step + count) % count);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const row = this._rows[Math.max(this._active, 0)];
      if (row) {
        this._pick(row.id);
      }
    } else if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      this.open(false);
      this._button.focus();
    }
  }

  private _button: HTMLButtonElement;
  private _label: HTMLElement;
  private _menu: HTMLElement;
  private _input: HTMLInputElement;
  private _count: HTMLElement;
  private _list: HTMLElement;
  private _outside: (e: PointerEvent) => void;
  private _options: IPickerOption[] = [];
  private _rows: { node: HTMLElement; id: string }[] = [];
  private _value = '';
  private _active = -1;
  private _open = false;
}

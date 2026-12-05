// Copyright (c) Jupyter Development Team.
// Distributed under the terms of the Modified BSD License.

import type { TranslationBundle } from '@jupyterlab/translation';
import type { IChatGroup, ISettingSwitch } from './client';
import { isShown, setShown } from './motion';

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

/** A sheet laid over the chat below the window header. */
abstract class Sheet {
  constructor(
    protected _trans: TranslationBundle,
    title: string,
    onClose: () => void
  ) {
    this.node = make('div', 'jp-AgentWindow-sheet');
    this.node.hidden = true;
    const head = make('div', 'jp-AgentWindow-sheetHead');
    this._title = make('h2', 'jp-AgentWindow-sheetTitle', title);
    const close = make('button', 'jp-AgentWindow-sheetClose', '×');
    close.type = 'button';
    close.setAttribute('aria-label', _trans.__('Close'));
    close.addEventListener('click', onClose);
    head.append(this._title, close);
    this.body = make('div', 'jp-AgentWindow-sheetBody');
    this.node.append(head, this.body);
  }

  readonly node: HTMLElement;
  protected body: HTMLElement;
  protected _title: HTMLElement;

  get isOpen(): boolean {
    return isShown(this.node);
  }

  show(open: boolean): void {
    setShown(this.node, open);
    if (open) {
      this.render();
    }
  }

  protected abstract render(): void;
}

export interface IHistoryHandlers {
  onSelect: (chatId: string, workspaceId: string) => void;
  onDelete: (chatId: string, workspaceId: string) => void;
  onClose: () => void;
}

/** Saved chats, grouped by workspace, with a confirmed delete. */
export class HistorySheet extends Sheet {
  constructor(
    trans: TranslationBundle,
    private _h: IHistoryHandlers
  ) {
    super(trans, trans.__('Chat history'), _h.onClose);
  }

  setGroups(groups: IChatGroup[], currentChatId: string | null): void {
    this._groups = groups;
    this._current = currentChatId;
    if (this.isOpen) {
      this.render();
    }
  }

  protected render(): void {
    const t = this._trans;
    this.body.replaceChildren();
    if (this._groups.every(g => g.chats.length === 0)) {
      this.body.append(
        make('p', 'jp-AgentWindow-sheetEmpty', t.__('No chats yet'))
      );
      return;
    }
    for (const group of this._groups) {
      if (group.chats.length === 0) {
        continue;
      }
      const section = make('section', 'jp-AgentWindow-group');
      const open = this._closed.has(group.workspace_id) === false;
      const head = make('button', 'jp-AgentWindow-groupHead');
      head.type = 'button';
      head.setAttribute('aria-expanded', String(open));
      head.append(
        make('span', 'jp-AgentWindow-groupName', group.workspace_name),
        make('span', 'jp-AgentWindow-chevron')
      );
      head.addEventListener('click', () => {
        if (open) {
          this._closed.add(group.workspace_id);
        } else {
          this._closed.delete(group.workspace_id);
        }
        this.render();
      });
      section.append(head);
      if (open) {
        const list = make('ul', 'jp-AgentWindow-chatList');
        for (const chat of group.chats) {
          list.append(this._row(group, chat));
        }
        section.append(list);
      }
      this.body.append(section);
    }
  }

  private _row(
    group: IChatGroup,
    chat: IChatGroup['chats'][number]
  ): HTMLElement {
    const t = this._trans;
    const row = make('li', 'jp-AgentWindow-chatRow');
    const pick = make('button', 'jp-AgentWindow-chatPick');
    pick.type = 'button';
    pick.dataset.current = String(chat.id === this._current);
    if (chat.is_naming) {
      pick.append(make('span', 'jp-AgentWindow-naming'));
      pick.setAttribute('aria-label', t.__('Naming this chat'));
    } else {
      pick.append(make('span', 'jp-AgentWindow-chatTitle', chat.title));
    }
    if (chat.activity === 'replying' || chat.activity === 'waiting') {
      const mark = make('span', 'jp-AgentWindow-chatMark');
      mark.dataset.activity = chat.activity;
      mark.title =
        chat.activity === 'replying' ? t.__('Replying') : t.__('Needs you');
      pick.append(mark);
    }
    pick.addEventListener('click', () =>
      this._h.onSelect(chat.id, group.workspace_id)
    );
    row.append(pick);

    if (this._confirming === chat.id) {
      const confirm = make('span', 'jp-AgentWindow-confirm');
      const cancel = make('button', 'jp-AgentWindow-btn', t.__('Keep'));
      const del = make('button', 'jp-AgentWindow-btn', t.__('Delete'));
      del.dataset.danger = 'true';
      cancel.type = del.type = 'button';
      cancel.addEventListener('click', () => {
        this._confirming = null;
        this.render();
      });
      del.addEventListener('click', () => {
        this._confirming = null;
        this._h.onDelete(chat.id, group.workspace_id);
      });
      confirm.append(cancel, del);
      row.append(confirm);
    } else {
      const trash = make('button', 'jp-AgentWindow-chatDelete');
      trash.type = 'button';
      trash.innerHTML = svg(
        'M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6M10 11v6M14 11v6',
        14
      );
      trash.setAttribute('aria-label', t.__('Delete chat: %1', chat.title));
      trash.addEventListener('click', () => {
        this._confirming = chat.id;
        this.render();
      });
      row.append(trash);
    }
    return row;
  }

  private _groups: IChatGroup[] = [];
  private _current: string | null = null;
  private _closed = new Set<string>();
  private _confirming: string | null = null;
}

type SectionId =
  | 'general'
  | 'answers'
  | 'tools'
  | 'account'
  | 'providers'
  | 'about';

const MODEL_PROVIDERS: [string, string][] = [
  ['openrouter', 'OpenRouter'],
  ['openai', 'OpenAI'],
  ['groq', 'Groq']
];
const SEARCH_PROVIDERS: [string, string][] = [
  ['duckduckgo', 'DuckDuckGo'],
  ['exa', 'Exa'],
  ['serpapi', 'SerpApi']
];

const SECTION_ICONS: Record<SectionId, string> = {
  general:
    'M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6',
  answers:
    'M9 18h6M10 22h4M12 2a7 7 0 0 0-4 12.7c.6.5 1 1.3 1 2.3h6c0-1 .4-1.8 1-2.3A7 7 0 0 0 12 2z',
  tools:
    'M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18v3h3l6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.4-.6-.6-2.4z',
  account: 'M20 21a8 8 0 0 0-16 0M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z',
  providers: 'M4 4h16v6H4zM4 14h16v6H4zM8 7h.01M8 17h.01',
  about: 'M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20zM12 16v-4M12 8h.01'
};

function svg(path: string, size = 16): string {
  return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${path}"/></svg>`;
}

export interface ISettingsHandlers {
  onSwitch: (id: string, value: boolean) => void;
  action: (name: string, payload: Record<string, unknown>) => Promise<unknown>;
  onClose: () => void;
  /** The page theme; absent when the application has no theme manager. */
  theme?: { isDark: () => boolean; set: (dark: boolean) => void };
}

interface IKeyRow {
  provider: string;
  masked: string | null;
}

interface IKeyAnswer {
  state?: string;
  providers?: IKeyRow[];
  provider?: string;
  error?: { message?: string };
}

/**
 * Settings, laid out as in ResearchAgent: sections on the left, the rows of
 * the chosen section on the right. Changes apply right away.
 */
export class SettingsSheet {
  constructor(
    private _trans: TranslationBundle,
    private _h: ISettingsHandlers
  ) {
    this.node = make('div', 'jp-AgentWindow-sheet jp-AgentSettings');
    this.node.hidden = true;
    this._nav = make('nav', 'jp-AgentSettings-nav');
    this._nav.setAttribute('aria-label', _trans.__('Settings sections'));
    const pane = make('section', 'jp-AgentSettings-pane');
    const head = make('div', 'jp-AgentSettings-head');
    const titles = make('div', 'jp-AgentSettings-titles');
    this._heading = make('h3', 'jp-AgentSettings-heading');
    this._lead = make('p', 'jp-AgentSettings-lead');
    titles.append(this._heading, this._lead);
    const close = make('button', 'jp-AgentSettings-close');
    close.type = 'button';
    close.setAttribute('aria-label', _trans.__('Close settings'));
    close.innerHTML = svg('M18 6 6 18M6 6l12 12');
    close.addEventListener('click', _h.onClose);
    head.append(titles, close);
    this._rows = make('div', 'jp-AgentSettings-rows');
    pane.append(head, this._rows);
    this.node.append(this._nav, pane);
  }

  readonly node: HTMLElement;

  get isOpen(): boolean {
    return isShown(this.node);
  }

  show(open: boolean): void {
    setShown(this.node, open);
    if (open) {
      this.render();
    }
  }

  setSwitches(switches: ISettingSwitch[]): void {
    this._switches = switches;
    if (
      this.isOpen &&
      this._section !== 'providers' &&
      this._section !== 'tools'
    ) {
      this.render();
    } else if (this.isOpen && this._section === 'tools') {
      this._renderTools();
    }
  }

  private _sections(): [SectionId, string, string][] {
    const t = this._trans;
    return [
      ['general', t.__('General'), t.__('How SillyTherin looks on this PC.')],
      ['answers', t.__('Answers'), t.__('How replies are shown in this chat.')],
      [
        'tools',
        t.__('Tools'),
        t.__(
          "What the model may use in this chat. Greyed out when the picked model can't use tools."
        )
      ],
      ['account', t.__('Account'), t.__('Shared by every chat on this PC.')],
      [
        'providers',
        t.__('Providers'),
        t.__(
          'API keys for the model providers. Shared by every chat on this PC.'
        )
      ],
      ['about', t.__('About'), t.__('This copy of SillyTherin.')]
    ];
  }

  protected render(): void {
    const t = this._trans;
    const sections = this._sections();
    this._nav.replaceChildren(
      make('h2', 'jp-AgentSettings-title', t.__('Settings'))
    );
    for (const [id, label] of sections) {
      const item = make('button', 'jp-AgentSettings-navItem');
      item.type = 'button';
      item.innerHTML = svg(SECTION_ICONS[id]);
      item.append(label);
      if (id === this._section) {
        item.setAttribute('aria-current', 'page');
      }
      item.addEventListener('click', () => {
        this._section = id;
        this.render();
      });
      this._nav.append(item);
    }
    this._nav.append(
      make('span', 'jp-AgentWindow-spacer'),
      make('span', 'jp-AgentSettings-hint', t.__('Changes apply right away'))
    );
    const current = sections.find(s => s[0] === this._section) ?? sections[0];
    this._heading.textContent = current[1];
    this._lead.textContent = current[2];
    this._rows.replaceChildren();
    switch (this._section) {
      case 'general':
        this._themeRow();
        break;
      case 'answers':
        this._switchRows(['show_thinking']);
        break;
      case 'tools':
        this._renderTools();
        break;
      case 'account':
        this._switchRows(['kaggle_account'], true);
        break;
      case 'providers':
        void this._providers(this._rows, MODEL_PROVIDERS, 'main');
        break;
      case 'about':
        this._fact(
          t.__('Version'),
          t.__('The build you are running.'),
          t.__('Development build')
        );
        this._fact(
          t.__('Runs on'),
          t.__('Only this PC can open the app.'),
          '127.0.0.1'
        );
        this._fact(
          t.__('Models from'),
          t.__('Every model in the picker comes from here.'),
          'OpenRouter'
        );
    }
  }

  private _row(
    title: string,
    detail: string,
    nested = false
  ): [HTMLElement, HTMLElement] {
    const row = make('div', 'jp-AgentSettings-row');
    row.dataset.nested = String(nested);
    const text = make('div', 'jp-AgentSettings-rowText');
    text.append(
      make('span', 'jp-AgentSettings-rowTitle', title),
      make('span', 'jp-AgentSettings-rowDetail', detail)
    );
    const control = make('div', 'jp-AgentSettings-rowControl');
    row.append(text, control);
    this._rows.append(row);
    return [row, control];
  }

  private _fact(title: string, detail: string, value: string): void {
    const [, control] = this._row(title, detail);
    control.append(make('span', 'jp-AgentSettings-value', value));
  }

  private _themeRow(): void {
    const t = this._trans;
    const theme = this._h.theme;
    if (!theme) {
      return;
    }
    const [, control] = this._row(
      t.__('Theme'),
      t.__('Light or dark, for the chat and the notebook.')
    );
    const group = make('div', 'jp-AgentSettings-segment');
    group.setAttribute('role', 'radiogroup');
    for (const dark of [false, true]) {
      const b = make('button', '', dark ? t.__('Dark') : t.__('Light'));
      b.type = 'button';
      b.setAttribute('role', 'radio');
      b.setAttribute('aria-checked', String(theme.isDark() === dark));
      b.addEventListener('click', () => {
        theme.set(dark);
        group
          .querySelectorAll('button')
          .forEach(x => x.setAttribute('aria-checked', String(x === b)));
      });
      group.append(b);
    }
    control.append(group);
  }

  private _switchRows(ids: string[], button = false): void {
    for (const id of ids) {
      const item = this._switches.find(s => s.id === id);
      if (!item) {
        continue;
      }
      const [, control] = this._row(item.label, item.description);
      if (button) {
        const b = make(
          'button',
          'jp-AgentWindow-btn',
          item.initial
            ? this._trans.__('Disconnect')
            : this._trans.__('Connect')
        );
        b.type = 'button';
        b.addEventListener('click', () => this._h.onSwitch(id, !item.initial));
        control.append(b);
      } else {
        const sw = make('button', 'jp-AgentWindow-switch');
        sw.type = 'button';
        sw.setAttribute('role', 'switch');
        sw.setAttribute('aria-checked', String(item.initial));
        sw.setAttribute('aria-label', item.label);
        sw.disabled = item.disabled;
        sw.addEventListener('click', () => {
          // flip now so the thumb slides; the server's answer redraws the row
          sw.setAttribute('aria-checked', String(!item.initial));
          this._h.onSwitch(id, !item.initial);
        });
        control.append(sw);
      }
    }
  }

  private _renderTools(): void {
    const t = this._trans;
    this._rows.replaceChildren();
    this._switchRows(['web_search']);
    const search = make('div', 'jp-AgentSettings-nest');
    this._rows.append(search);
    void this._searchProvider(search);
    this._switchRows(['notebook']);
    this._fact(
      t.__('Risky code'),
      t.__('Code the app flags as risky asks Run or Skip before it runs.'),
      t.__('Always asks')
    );
  }

  private async _searchProvider(into: HTMLElement): Promise<void> {
    const t = this._trans;
    const got = (await this._h.action('ws_get', {})) as {
      provider?: string;
    } | null;
    const chosen = SEARCH_PROVIDERS.find(p => p[0] === got?.provider)?.[0];
    if (!into.isConnected) {
      return;
    }
    if (!chosen) {
      into.append(
        make(
          'p',
          'jp-AgentSettings-note',
          t.__("Couldn't load the search provider.")
        )
      );
      return;
    }
    const row = make('div', 'jp-AgentSettings-subrow');
    const label = make(
      'label',
      'jp-AgentSettings-subLabel',
      t.__('Search provider')
    );
    const select = make('select', 'jp-AgentSettings-select');
    select.id = 'jp-AgentSettings-search';
    label.htmlFor = select.id;
    for (const [id, name] of SEARCH_PROVIDERS) {
      const o = make('option', '', name);
      o.value = id;
      o.selected = id === chosen;
      select.append(o);
    }
    const note = make('p', 'jp-AgentSettings-note');
    select.addEventListener('change', async () => {
      const r = (await this._h.action('ws_set', {
        provider: select.value
      })) as IKeyAnswer | null;
      note.textContent =
        r?.state === 'saved'
          ? ''
          : (r?.error?.message ??
            t.__("Couldn't reach the app. Try again in a moment."));
      if (this._section === 'tools') {
        this._renderTools();
      }
    });
    row.append(label, select);
    into.append(row, note);
    if (chosen !== 'duckduckgo') {
      await this._providers(
        into,
        SEARCH_PROVIDERS.filter(p => p[0] === chosen),
        'nested'
      );
    } else {
      into.append(make('p', 'jp-AgentSettings-note', ''));
    }
  }

  private async _providers(
    into: HTMLElement,
    providers: [string, string][],
    variant: 'main' | 'nested'
  ): Promise<void> {
    const t = this._trans;
    const wait = make('p', 'jp-AgentSettings-note', t.__('Loading…'));
    into.append(wait);
    const answer = (await this._h.action('pk_list', {})) as IKeyAnswer | null;
    wait.remove();
    if (!into.isConnected) {
      return;
    }
    if (!answer || !Array.isArray(answer.providers)) {
      into.append(
        make('p', 'jp-AgentSettings-note', t.__("Couldn't load your keys."))
      );
      return;
    }
    const masks = new Map(answer.providers.map(r => [r.provider, r.masked]));
    const rows = make('div', 'jp-AgentSettings-keys');
    rows.dataset.variant = variant;
    for (const [id, label] of providers) {
      rows.append(
        this._keyRow(id, label, masks.get(id) ?? null, variant, () =>
          this._section === 'providers'
            ? this.render()
            : this._section === 'tools' && this._renderTools()
        )
      );
    }
    into.append(rows);
  }

  private _keyRow(
    id: string,
    label: string,
    masked: string | null,
    variant: 'main' | 'nested',
    refresh: () => void
  ): HTMLElement {
    const t = this._trans;
    const row = make('div', 'jp-AgentSettings-keyRow');
    const line = make('div', 'jp-AgentSettings-keyLine');
    line.append(
      make(
        'span',
        'jp-AgentSettings-rowTitle',
        variant === 'nested' ? t.__('%1 key', label) : label
      )
    );
    const status = make(
      'span',
      'jp-AgentSettings-keyStatus',
      masked ?? t.__('No key saved')
    );
    status.dataset.saved = String(!!masked);
    status.setAttribute('aria-live', 'polite');
    line.append(status);
    const actions = make('div', 'jp-AgentSettings-keyActions');
    const note = make('p', 'jp-AgentSettings-note');
    const fail = (r: IKeyAnswer | null) => {
      note.textContent =
        r?.error?.message ??
        t.__("Couldn't reach the app. Try again in a moment.");
    };
    const edit = make(
      'button',
      'jp-AgentWindow-btn',
      masked ? t.__('Replace') : t.__('Add key')
    );
    edit.type = 'button';
    edit.setAttribute(
      'aria-label',
      `${masked ? t.__('Replace key for %1', label) : t.__('Add key for %1', label)}`
    );
    actions.append(edit);
    if (masked) {
      const remove = make('button', 'jp-AgentWindow-btn', t.__('Remove'));
      remove.type = 'button';
      remove.addEventListener('click', async () => {
        const r = (await this._h.action('pk_remove', {
          provider: id
        })) as IKeyAnswer | null;
        if (r?.state === 'removed') {
          refresh();
        } else {
          fail(r);
        }
      });
      actions.append(remove);
    }
    line.append(actions);
    row.append(line, note);
    edit.addEventListener('click', () => {
      const form = make('div', 'jp-AgentSettings-keyForm');
      const input = make('input', 'jp-AgentSettings-input');
      input.type = 'password';
      input.autocomplete = 'off';
      input.placeholder = t.__('Paste key');
      input.setAttribute('aria-label', t.__('%1 API key', label));
      const save = make('button', 'jp-AgentWindow-btn', t.__('Save'));
      save.type = 'button';
      save.dataset.primary = 'true';
      const cancel = make('button', 'jp-AgentWindow-btn', t.__('Cancel'));
      cancel.type = 'button';
      cancel.addEventListener('click', () => form.remove());
      const submit = async () => {
        const key = input.value;
        input.value = '';
        if (!key.trim()) {
          note.textContent = t.__('Paste a key first');
          return;
        }
        const r = (await this._h.action('pk_save', {
          provider: id,
          key
        })) as IKeyAnswer | null;
        if (r?.state === 'saved') {
          refresh();
        } else {
          fail(r);
        }
      };
      save.addEventListener('click', () => void submit());
      input.addEventListener('keydown', e => {
        if (e.key === 'Enter') {
          void submit();
        }
      });
      form.append(input, save, cancel);
      row.append(form);
      input.focus();
    });
    return row;
  }

  private _nav: HTMLElement;
  private _heading: HTMLElement;
  private _lead: HTMLElement;
  private _rows: HTMLElement;
  private _switches: ISettingSwitch[] = [];
  private _section: SectionId = 'tools';
}

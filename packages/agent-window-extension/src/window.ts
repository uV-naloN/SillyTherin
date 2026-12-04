// Copyright (c) Jupyter Development Team.
// Distributed under the terms of the Modified BSD License.

import type { TranslationBundle } from '@jupyterlab/translation';
import { AgentClient } from './client';
import type { NotebookBridge } from './notebookbridge';
import type { ConnectionState, IPicker, IServerEvent } from './client';

const MARK = `<svg viewBox="0 0 220 220" width="__S__" height="__S__" aria-hidden="true"><defs><linearGradient id="st-mark-__S__" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#42A5F5"/><stop offset="1" stop-color="#1565C0"/></linearGradient></defs><g transform="translate(10 8)"><path d="M152 68 L156 86 M156 86 L149 97 M156 86 L165 95" stroke="#EF5350" stroke-width="5" stroke-linecap="round" fill="none"/><path d="M150 52 C150 30 124 22 100 22 C70 22 48 40 48 64 C48 92 76 98 100 104 C128 111 154 120 154 146 C154 172 128 182 100 182 C76 182 54 172 46 150" fill="none" stroke="url(#st-mark-__S__)" stroke-width="34" stroke-linecap="round"/><ellipse cx="146" cy="50" rx="23" ry="21" fill="url(#st-mark-__S__)"/><circle cx="141" cy="44" r="8" fill="#fff"/><circle cx="143" cy="45" r="4" fill="#0D1B2A"/></g></svg>`;

const ICONS = {
  plus: 'M12 5v14M5 12h14',
  max: 'M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7',
  min: 'M5 12h14',
  send: 'M12 19V5M5 12l7-7 7 7',
  stop: 'M7 7h10v10H7z'
};

function icon(path: string): string {
  return `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${path}"/></svg>`;
}

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className = '',
  text = ''
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) {
    node.className = className;
  }
  if (text) {
    node.textContent = text;
  }
  return node;
}

/** Add `text` to `parent` with `code`, **bold** and *italic* marked up; never as HTML. */
function addInline(parent: HTMLElement, text: string): void {
  const parts = text.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*|\*[^*\s][^*\n]*\*)/);
  for (const part of parts) {
    if (!part) {
      continue;
    }
    if (part.startsWith('`')) {
      parent.append(el('code', '', part.slice(1, -1)));
    } else if (part.startsWith('**')) {
      parent.append(el('strong', '', part.slice(2, -2)));
    } else if (part.startsWith('*')) {
      parent.append(el('em', '', part.slice(1, -1)));
    } else {
      parent.append(document.createTextNode(part));
    }
  }
}

/** A small, safe Markdown view: paragraphs, headings, lists and fenced code. */
function renderMarkdown(into: HTMLElement, text: string): void {
  into.replaceChildren();
  const lines = text.split('\n');
  let i = 0;
  const special = (l: string) =>
    /^```/.test(l) || /^\s*(?:[-*]|\d+\.) /.test(l) || /^#{1,4} /.test(l);
  while (i < lines.length) {
    const line = lines[i];
    if (/^```/.test(line)) {
      const code: string[] = [];
      i++;
      while (i < lines.length && !/^```/.test(lines[i])) {
        code.push(lines[i++]);
      }
      i++;
      into.append(el('pre', 'jp-AgentWindow-code', code.join('\n')));
    } else if (/^\s*(?:[-*]|\d+\.) /.test(line)) {
      const ordered = /^\s*\d+\./.test(line);
      const list = el(ordered ? 'ol' : 'ul');
      while (i < lines.length && /^\s*(?:[-*]|\d+\.) /.test(lines[i])) {
        const item = el('li');
        addInline(item, lines[i++].replace(/^\s*(?:[-*]|\d+\.) /, ''));
        list.append(item);
      }
      into.append(list);
    } else if (/^#{1,4} /.test(line)) {
      const heading = el('div', 'jp-AgentWindow-heading');
      addInline(heading, line.replace(/^#{1,4} /, ''));
      into.append(heading);
      i++;
    } else if (!line.trim()) {
      i++;
    } else {
      const para = el('p');
      const rows: string[] = [];
      while (i < lines.length && lines[i].trim() && !special(lines[i])) {
        rows.push(lines[i++]);
      }
      addInline(para, rows.join('\n'));
      into.append(para);
    }
  }
}

const STORAGE_KEY = 'sillytherin-agent-window';

/**
 * The floating agent window and its minimised launcher. All text from the
 * server is set with textContent, never as HTML.
 */
export class AgentWindow {
  constructor(
    private _trans: TranslationBundle,
    private _notebooks?: NotebookBridge
  ) {
    this._client = new AgentClient(
      e => this._handle(e),
      s => this._setState(s)
    );
    this._build();
    this._restore();
  }

  connect(url: string): void {
    this._client.connect(url);
  }

  get isMinimised(): boolean {
    return this._min;
  }

  /** Show the window if hidden, otherwise minimise it. */
  toggle(): void {
    this.setMinimised(!this._min);
  }

  setMinimised(min: boolean): void {
    this._min = min;
    this.node.hidden = min;
    this.launcher.hidden = !min;
    this._save();
    if (!min) {
      this._input.focus();
    }
  }

  /** Show the window once the application has loaded, not over its splash screen. */
  reveal(): void {
    this.node.style.visibility = '';
    this.launcher.style.visibility = '';
  }

  dispose(): void {
    this._client.dispose();
    this.node.remove();
    this.launcher.remove();
  }

  readonly node = el('section', 'jp-AgentWindow');
  readonly launcher = el('button', 'jp-AgentLauncher');

  private _build(): void {
    const node = this.node;
    node.setAttribute('role', 'dialog');
    node.setAttribute('aria-label', this._trans.__('Agent'));

    const header = el('div', 'jp-AgentWindow-header');
    const mark = el('span');
    mark.innerHTML = MARK.replace(/__S__/g, '22');
    header.append(
      mark,
      el('span', 'jp-AgentWindow-title', this._trans.__('Agent'))
    );
    this._state = el(
      'span',
      'jp-AgentWindow-state',
      this._trans.__('Connecting')
    );
    header.append(this._state, el('span', 'jp-AgentWindow-spacer'));
    header.append(
      this._iconButton(this._trans.__('New chat'), ICONS.plus, () =>
        this._newChat()
      ),
      this._iconButton(this._trans.__('Enlarge'), ICONS.max, () =>
        this._toggleSize()
      ),
      this._iconButton(this._trans.__('Minimise'), ICONS.min, () =>
        this.setMinimised(true)
      )
    );
    header.addEventListener('pointerdown', e => this._dragStart(e));

    this._messages = el('div', 'jp-AgentWindow-messages');
    this._empty = this._buildEmpty();
    this._messages.setAttribute('aria-live', 'polite');

    const composer = el('div', 'jp-AgentWindow-composer');
    this._input = el('textarea');
    this._input.placeholder = this._trans.__(
      'Ask the agent about this notebook'
    );
    this._input.setAttribute('aria-label', this._trans.__('Message'));
    this._input.addEventListener('keydown', e => {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        this._submit();
      }
    });
    const controls = el('div', 'jp-AgentWindow-controls');
    this._model = el('select');
    this._model.setAttribute('aria-label', this._trans.__('Model'));
    this._effort = el('select');
    this._effort.setAttribute('aria-label', this._trans.__('Effort'));
    this._sendButton = el('button', 'jp-AgentWindow-send');
    this._sendButton.setAttribute('aria-label', this._trans.__('Send'));
    this._sendButton.addEventListener('click', () => this._submit());
    controls.append(
      this._model,
      this._effort,
      el('span', 'jp-AgentWindow-spacer'),
      this._sendButton
    );
    composer.append(this._input, controls);
    node.append(header, this._messages, composer);

    this.launcher.setAttribute('aria-label', this._trans.__('Open agent'));
    this.launcher.innerHTML = MARK.replace(/__S__/g, '34').replace(
      /st-mark-34/g,
      'st-mark-launcher'
    );
    this.launcher.addEventListener('click', () => this.setMinimised(false));

    this._renderSend();
    node.style.visibility = 'hidden';
    this.launcher.style.visibility = 'hidden';
    document.body.append(node, this.launcher);
  }

  private _buildEmpty(): HTMLElement {
    const box = el('div', 'jp-AgentWindow-empty');
    const mark = el('span');
    mark.innerHTML = MARK.replace(/__S__/g, '44').replace(
      /st-mark-44/g,
      'st-mark-empty'
    );
    box.append(
      mark,
      el(
        'div',
        'jp-AgentWindow-empty-title',
        this._trans.__('What are we working on?')
      )
    );
    box.append(
      el(
        'div',
        'jp-AgentWindow-empty-text',
        this._trans.__(
          'I can read this notebook, add cells and run them. You approve every run.'
        )
      )
    );
    for (const text of [
      this._trans.__('Summarise this notebook'),
      this._trans.__('Explain the last error'),
      this._trans.__('Add a cell that plots the data')
    ]) {
      const chip = el('button', 'jp-AgentWindow-chip', text);
      chip.addEventListener('click', () => {
        this._input.value = text;
        this._input.focus();
      });
      box.append(chip);
    }
    return box;
  }

  private _showEmpty(): void {
    if (!this._messages.children.length) {
      this._messages.append(this._empty);
    }
  }

  private _iconButton(
    label: string,
    path: string,
    onClick: () => void
  ): HTMLButtonElement {
    const b = el('button', 'jp-AgentWindow-icon');
    b.setAttribute('aria-label', label);
    b.title = label;
    b.innerHTML = icon(path);
    b.addEventListener('click', onClick);
    return b;
  }

  // ---- placement

  private _restore(): void {
    let saved: { x?: number; y?: number; big?: boolean; min?: boolean };
    try {
      saved = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? '{}');
    } catch {
      saved = {};
    }
    this._big = !!saved.big;
    const width = this._big ? 560 : 420;
    this._place(saved.x ?? window.innerWidth - width - 24, saved.y ?? 64, true);
    this.setMinimised(saved.min ?? false);
    window.addEventListener('resize', () =>
      this._place(this._x, this._y, true)
    );
  }

  private _save(): void {
    try {
      localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({
          x: this._x,
          y: this._y,
          big: this._big,
          min: this._min
        })
      );
    } catch {
      // Storage may be blocked; the window then starts at its default place.
    }
  }

  private _place(x: number, y: number, resize = false): void {
    if (resize) {
      const width = Math.min(this._big ? 560 : 420, window.innerWidth - 16);
      Object.assign(this.node.style, {
        width: `${width}px`,
        height: `${Math.min(this._big ? 780 : 640, window.innerHeight - 96)}px`
      });
    }
    const width = this.node.offsetWidth || 420;
    this._x = Math.max(8, Math.min(window.innerWidth - width - 8, x));
    this._y = Math.max(40, Math.min(window.innerHeight - 120, y));
    Object.assign(this.node.style, {
      left: `${this._x}px`,
      top: `${this._y}px`
    });
  }

  private _toggleSize(): void {
    this._big = !this._big;
    this._place(this._x, this._y, true);
    this._save();
  }

  private _dragStart(event: PointerEvent): void {
    if ((event.target as HTMLElement).closest('button')) {
      return;
    }
    const dx = event.clientX - this._x;
    const dy = event.clientY - this._y;
    const move = (e: PointerEvent) =>
      this._place(e.clientX - dx, e.clientY - dy);
    const up = () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
      this._save();
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
    event.preventDefault();
  }

  // ---- connection and events

  private _setState(state: ConnectionState): void {
    this._connected = state === 'open';
    this._state.dataset.state = state;
    this._state.textContent =
      state === 'open'
        ? this._trans.__('Connected')
        : state === 'connecting'
          ? this._trans.__('Connecting')
          : this._trans.__('Offline');
    if (state === 'closed') {
      this._replying = false;
    }
    this._renderSend();
  }

  private _handle(event: IServerEvent): void {
    switch (event.type) {
      case 'session.ready':
        this._messages.replaceChildren();
        this._replyBox = null;
        this._replying = !!event.running_reply;
        for (const m of event.messages ?? []) {
          this._addLine(m.role, m.text);
        }
        this._setPickers(event.pickers ?? []);
        this._showEmpty();
        this._renderSend();
        break;
      case 'reply.started':
        this._replying = true;
        this._startReply();
        this._renderSend();
        break;
      case 'reply.delta':
        this._append(event.text ?? '');
        this._scroll();
        break;
      case 'reply.ended':
        if (event.text) {
          this._replyRaw = event.text;
          renderMarkdown(this._reply().text, this._replyRaw);
        }
        this._replyBox = null;
        this._replying = false;
        this._renderSend();
        this._scroll();
        break;
      case 'group.label':
      case 'group.done':
        this._reply().summary.textContent = event.label ?? '';
        break;
      case 'step.done':
        this._addStep(event.title ?? '', event.output ?? '');
        break;
      case 'notebook.request':
        void this._answerNotebook(event);
        break;
      case 'ask.opened':
        this._addAsk(event);
        break;
      case 'ask.closed':
        this._messages
          .querySelector(`[data-ask="${CSS.escape(String(event.ask_id))}"]`)
          ?.remove();
        break;
      case 'pickers.changed':
        this._setPickers(event.pickers ?? []);
        break;
      case 'chat.message':
      case 'model.switched':
        this._addLine('notice', event.text ?? '');
        break;
      case 'toast':
        this._addLine('notice', event.text ?? '', event.kind);
        break;
      case 'error':
        this._replying = false;
        this._addLine(
          'notice',
          event.message ?? this._trans.__('Error'),
          'error'
        );
        this._renderSend();
        break;
      default:
        break;
    }
  }

  private async _answerNotebook(event: IServerEvent): Promise<void> {
    const answer = this._notebooks
      ? await this._notebooks.handle({
          op: event.op ?? '',
          args: event.args ?? {}
        })
      : {
          ok: false,
          error: this._trans.__(
            'This JupyterLab cannot open notebooks for the agent.'
          )
        };
    this._client.send({
      type: 'notebook.result',
      requestId: event.request_id,
      ok: answer.ok,
      result: answer.result ?? {},
      error: answer.error ?? ''
    });
  }

  // ---- messages

  private _addLine(role: string, text: string, kind = ''): void {
    const line = el(
      'div',
      role === 'user'
        ? 'jp-AgentWindow-user'
        : role === 'assistant'
          ? 'jp-AgentWindow-assistant'
          : 'jp-AgentWindow-notice',
      text
    );
    if (kind) {
      line.dataset.kind = kind;
    }
    if (role === 'assistant') {
      renderMarkdown(line, text);
    }
    this._messages.append(line);
    this._scroll();
  }

  private _append(delta: string): void {
    this._replyRaw += delta;
    renderMarkdown(this._reply().text, this._replyRaw);
    this._scroll();
  }

  private _startReply(): void {
    this._replyRaw = '';
    const steps = el('details', 'jp-AgentWindow-steps');
    const summary = el('summary', '', this._trans.__('Working'));
    steps.append(summary);
    steps.hidden = true;
    const text = el('div', 'jp-AgentWindow-assistant');
    this._messages.append(steps, text);
    this._replyBox = { steps, summary, text };
  }

  private _reply(): {
    steps: HTMLElement;
    summary: HTMLElement;
    text: HTMLElement;
  } {
    if (!this._replyBox) {
      this._startReply();
    }
    return this._replyBox!;
  }

  private _addStep(title: string, output: string): void {
    const box = this._reply();
    box.steps.hidden = false;
    const step = el('div', 'jp-AgentWindow-step');
    step.append(el('div', '', title));
    if (output) {
      step.append(el('pre', '', output));
    }
    box.steps.append(step);
    this._scroll();
  }

  private _addAsk(event: IServerEvent): void {
    const card = el('div', 'jp-AgentWindow-ask');
    card.dataset.ask = String(event.ask_id);
    String(event.markdown ?? '')
      .split(/```[a-z]*\n?/)
      .forEach((part, i) => {
        if (part.trim()) {
          card.append(
            i % 2
              ? el('pre', 'jp-AgentWindow-code', part.replace(/\s+$/, ''))
              : el('p', '', part.trim())
          );
        }
      });
    const row = el('div', 'jp-AgentWindow-choices');
    (event.choices ?? []).forEach((c, i) => {
      const b = el('button', 'jp-AgentWindow-btn', c.label);
      b.dataset.primary = String(i === 0);
      b.addEventListener('click', () => {
        this._client.send({
          type: 'ask.answer',
          askId: event.ask_id,
          choice: c.id
        });
        card.remove();
      });
      row.append(b);
    });
    card.append(row);
    this._messages.append(card);
    this._scroll();
  }

  private _scroll(): void {
    this._empty.remove();
    this._messages.scrollTop = this._messages.scrollHeight;
  }

  // ---- composer

  private _setPickers(pickers: IPicker[]): void {
    this._fill(
      this._model,
      pickers.find(p => p.id === 'model')
    );
    this._fill(
      this._effort,
      pickers.find(p => p.id === 'effort')
    );
  }

  private _fill(select: HTMLSelectElement, picker?: IPicker): void {
    select.replaceChildren();
    select.hidden = !picker || picker.options.length === 0;
    for (const o of picker?.options ?? []) {
      const option = el(
        'option',
        '',
        o.group ? `${o.group} · ${o.name}` : o.name
      );
      option.value = o.id;
      option.selected = o.selected;
      select.append(option);
    }
  }

  private _renderSend(): void {
    this._sendButton.innerHTML = icon(this._replying ? ICONS.stop : ICONS.send);
    this._sendButton.setAttribute(
      'aria-label',
      this._replying ? this._trans.__('Stop') : this._trans.__('Send')
    );
    this._sendButton.disabled = !this._connected;
  }

  private _submit(): void {
    if (this._replying) {
      this._client.send({ type: 'chat.stop' });
      return;
    }
    const text = this._input.value.trim();
    if (!text || !this._connected) {
      return;
    }
    const sent = this._client.send({
      type: 'chat.send',
      text,
      model: this._model.value,
      effort: this._effort.value
    });
    if (sent) {
      this._addLine('user', text);
      this._input.value = '';
      this._replying = true;
      this._renderSend();
    }
  }

  private _newChat(): void {
    this._messages.replaceChildren();
    this._replyBox = null;
    this._replying = false;
    this._client.send({ type: 'chat.stop' });
    this._showEmpty();
    this._renderSend();
  }

  private _client: AgentClient;
  private _state!: HTMLElement;
  private _messages!: HTMLElement;
  private _input!: HTMLTextAreaElement;
  private _model!: HTMLSelectElement;
  private _effort!: HTMLSelectElement;
  private _sendButton!: HTMLButtonElement;
  private _replyBox: {
    steps: HTMLElement;
    summary: HTMLElement;
    text: HTMLElement;
  } | null = null;
  private _empty!: HTMLElement;
  private _replyRaw = '';
  private _connected = false;
  private _replying = false;
  private _min = false;
  private _big = false;
  private _x = 0;
  private _y = 0;
}

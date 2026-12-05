// Copyright (c) Jupyter Development Team.
// Distributed under the terms of the Modified BSD License.

import type { TranslationBundle } from '@jupyterlab/translation';
import type { IWorkGroupLine } from './client';

export type WorkStatus = 'running' | 'waiting' | 'finished' | 'interrupted';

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

function stepStatus(output: string): 'failed' | 'skipped' | 'finished' {
  if (output.startsWith('Failed: ')) {
    return 'failed';
  }
  if (output.startsWith('Skipped: ') || output.endsWith('\n\nSkipped.')) {
    return 'skipped';
  }
  return 'finished';
}

/**
 * The agent's work behind one reply: a headline that shimmers while it works,
 * and a timeline of its thinking and tool steps.
 */
export class ActivityGroup {
  constructor(private _trans: TranslationBundle) {
    this.node = make('section', 'jp-AgentWindow-activity');
    this.node.setAttribute('aria-label', _trans.__('Agent activity'));
    this._toggle = make('button', 'jp-AgentWindow-activityRow');
    this._toggle.type = 'button';
    this._toggle.addEventListener('click', () => {
      this._expanded = !this._expanded;
      this._render();
    });
    this._timeline = make('ol', 'jp-AgentWindow-timeline');
    this._chevron = make('span', 'jp-AgentWindow-chevron');
    this._headlineEl = make('span', 'jp-AgentWindow-headline');
    this._flagEl = make('span', 'jp-AgentWindow-activityFlag');
    this._overviewEl = make('span', 'jp-AgentWindow-overview');
    this._toggle.append(
      this._chevron,
      this._headlineEl,
      this._flagEl,
      this._overviewEl
    );
    this.node.append(this._toggle, this._timeline);
    this._render();
  }

  readonly node: HTMLElement;

  /** Fill from a saved reply's group; finished and collapsed. */
  static fromLine(
    trans: TranslationBundle,
    line: IWorkGroupLine
  ): ActivityGroup {
    const group = new ActivityGroup(trans);
    group._thinking = line.thinking;
    for (const step of line.steps) {
      group._steps.push(step);
    }
    group._label = line.label ?? '';
    group._done = true;
    group.setStatus('finished');
    group._expanded = false;
    group._render();
    return group;
  }

  get isEmpty(): boolean {
    return !this._thinking && this._steps.length === 0 && !this._label;
  }

  setStatus(status: WorkStatus): void {
    this._status = status;
    this._render();
  }

  setLabel(label: string, done = false): void {
    this._label = label;
    this._done = this._done || done;
    this._render();
  }

  addThinking(text: string): void {
    this._thinking += text;
    this._render();
  }

  addStep(title: string, output: string): void {
    this._steps.push({ title, output });
    this._render();
  }

  private _headline(): string {
    const t = this._trans;
    const active = this._status === 'running' || this._status === 'waiting';
    if (this._status === 'waiting') {
      return t.__('Waiting for your decision');
    }
    if (active) {
      const last = this._steps[this._steps.length - 1];
      return last && last.title === this._label
        ? t.__('Working on the reply')
        : this._label || t.__('Preparing reply');
    }
    return this._thinking && this._steps.length === 0
      ? t.__('Thinking')
      : t.__('Activity');
  }

  /** Update in place: rebuilding on every streamed token made the headline and open steps flicker. */
  private _render(): void {
    const t = this._trans;
    const count = this._steps.length;
    const hasTimeline = !!this._thinking || count > 0;
    const open = hasTimeline && this._expanded;
    const steps =
      count > 0
        ? count === 1
          ? t.__('1 tool step')
          : t.__('%1 tool steps', count)
        : '';
    const overview = this._done ? this._label || steps : steps;
    const flag =
      this._status === 'waiting'
        ? t.__('Needs you')
        : this._status === 'interrupted'
          ? t.__('Interrupted')
          : '';

    this.node.dataset.status = this._status;
    this._toggle.disabled = !hasTimeline;
    this._toggle.setAttribute('aria-expanded', String(open));
    this._chevron.hidden = !hasTimeline;

    const text = this._headline();
    if (this._headlineEl.textContent !== text) {
      // a new headline fades up in place of the old one
      const fresh = make('span', 'jp-AgentWindow-headline', text);
      this._headlineEl.replaceWith(fresh);
      this._headlineEl = fresh;
    }
    this._headlineEl.dataset.shimmer = String(this._status === 'running');
    this._flagEl.textContent = flag;
    this._flagEl.hidden = !flag;
    this._overviewEl.textContent = overview;
    this._overviewEl.hidden = !overview;

    this._timeline.hidden = !open;
    if (!open) {
      return;
    }
    if (this._thinking) {
      const title =
        this._steps.length === 0 ? t.__('Summary') : t.__('Thinking');
      if (!this._thinkingItem) {
        this._thinkingItem = this._step(
          title,
          'finished',
          this._thinking,
          true
        );
        this._timeline.prepend(this._thinkingItem.item);
      }
      this._thinkingItem.title.textContent = title;
      if (this._thinkingItem.body.textContent !== this._thinking) {
        this._thinkingItem.body.textContent = this._thinking;
      }
    }
    for (let i = this._stepItems.length; i < count; i++) {
      const step = this._steps[i];
      const made = this._step(
        step.title,
        stepStatus(step.output),
        step.output || t.__('No output.'),
        false
      );
      this._stepItems.push(made);
      this._timeline.append(made.item);
    }
  }

  private _step(
    title: string,
    status: string,
    body: string,
    prose: boolean
  ): { item: HTMLElement; title: HTMLElement; body: HTMLElement } {
    const t = this._trans;
    const item = make('li', 'jp-AgentWindow-timelineStep');
    item.dataset.status = status;
    const details = make('details');
    const summary = make('summary', 'jp-AgentWindow-activityRow');
    const titleEl = make('span', 'jp-AgentWindow-stepTitle', title);
    summary.append(titleEl);
    if (status === 'failed' || status === 'skipped') {
      summary.append(
        make(
          'span',
          'jp-AgentWindow-stepStatus',
          status === 'failed' ? t.__('Failed') : t.__('Skipped')
        )
      );
    }
    summary.append(make('span', 'jp-AgentWindow-chevron'));
    const bodyEl = make(prose ? 'p' : 'pre', 'jp-AgentWindow-stepBody', body);
    details.append(summary, bodyEl);
    item.append(details);
    return { item, title: titleEl, body: bodyEl };
  }

  private _toggle: HTMLButtonElement;
  private _chevron: HTMLElement;
  private _headlineEl: HTMLElement;
  private _flagEl: HTMLElement;
  private _overviewEl: HTMLElement;
  private _thinkingItem: {
    item: HTMLElement;
    title: HTMLElement;
    body: HTMLElement;
  } | null = null;
  private _stepItems: {
    item: HTMLElement;
    title: HTMLElement;
    body: HTMLElement;
  }[] = [];
  private _timeline: HTMLElement;
  private _status: WorkStatus = 'running';
  private _expanded = true;
  private _done = false;
  private _label = '';
  private _thinking = '';
  private _steps: { title: string; output: string }[] = [];
}

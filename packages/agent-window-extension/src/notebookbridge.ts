// Copyright (c) Jupyter Development Team.
// Distributed under the terms of the Modified BSD License.

import type { ICodeCellModel } from '@jupyterlab/cells';
import { NotebookActions } from '@jupyterlab/notebook';
import type {
  INotebookModel,
  INotebookTracker,
  NotebookPanel
} from '@jupyterlab/notebook';
import type { IOutput } from '@jupyterlab/nbformat';

/**
 * What the agent asked for: read the open notebook, add and run a cell, or
 * correct and rerun one. Only the notebook the user is looking at is touched.
 */
export interface INotebookRequest {
  op: string;
  args: Record<string, unknown>;
}

export interface INotebookAnswer {
  ok: boolean;
  result?: Record<string, unknown>;
  error?: string;
}

const OUTPUT_MAX_CHARS = 4000;
const ANSI_COLOR = new RegExp(`${String.fromCharCode(27)}\\[[0-9;]*m`, 'g');

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

class RequestError extends Error {}

interface IOutputLine {
  kind: 'stdout' | 'stderr' | 'result' | 'error' | 'image';
  text: string;
}

function cap(text: string): string {
  return text.length > OUTPUT_MAX_CHARS
    ? text.slice(0, OUTPUT_MAX_CHARS) + '\n[cut off]'
    : text;
}

function textOf(value: unknown): string {
  return Array.isArray(value) ? value.join('') : String(value ?? '');
}

/** One nbformat output as a line of text for the model; images are named, never sent. */
function outputLine(output: IOutput): IOutputLine {
  switch (output.output_type) {
    case 'stream':
      return {
        kind: output.name === 'stderr' ? 'stderr' : 'stdout',
        text: cap(textOf(output.text))
      };
    case 'error':
      return {
        kind: 'error',
        text: cap(
          `${output.ename}: ${output.evalue}\n` +
            (output.traceback as string[]).join('\n').replace(ANSI_COLOR, '')
        )
      };
    default: {
      const data = 'data' in output && isRecord(output.data) ? output.data : {};
      if (data['text/plain'] !== undefined) {
        return { kind: 'result', text: cap(textOf(data['text/plain'])) };
      }
      return { kind: 'image', text: '' };
    }
  }
}

export class NotebookBridge {
  constructor(private _tracker: INotebookTracker) {}

  /** Run one request; never throws: a refusal is an answer with `ok: false`. */
  async handle(request: INotebookRequest): Promise<INotebookAnswer> {
    try {
      const panel = this._tracker.currentWidget;
      if (!panel || !panel.content.model) {
        throw new RequestError('Open a notebook in JupyterLab first.');
      }
      await panel.context.ready;
      this._watch(panel.content.model);
      switch (request.op) {
        case 'read':
          return { ok: true, result: this._read(panel) };
        case 'run':
          return { ok: true, result: await this._run(panel, request.args) };
        case 'edit':
          return { ok: true, result: await this._edit(panel, request.args) };
        default:
          throw new RequestError('Unknown request.');
      }
    } catch (error) {
      return {
        ok: false,
        error:
          error instanceof RequestError
            ? error.message
            : `JupyterLab could not do that: ${String(error)}`
      };
    }
  }

  /** The version moves on every change, so a correction of a stale cell is refused. */
  private _watch(model: INotebookModel): void {
    if (!this._versions.has(model)) {
      this._versions.set(model, 1);
      model.contentChanged.connect(() => {
        this._versions.set(model, (this._versions.get(model) ?? 1) + 1);
      });
    }
  }

  private _version(panel: NotebookPanel): number {
    return this._versions.get(panel.content.model!) ?? 1;
  }

  private _cells(panel: NotebookPanel) {
    return Array.from(panel.content.model!.cells);
  }

  private _read(panel: NotebookPanel): Record<string, unknown> {
    const cells = this._cells(panel).map(model => {
      const isCode = model.type === 'code';
      const code = model as ICodeCellModel;
      return {
        id: model.id,
        type: isCode ? 'code' : 'markdown',
        source: model.sharedModel.getSource(),
        execution_count: isCode ? code.executionCount : null,
        status: isCode
          ? (code.executionCount ?? 0) > 0
            ? 'done'
            : 'idle'
          : 'idle',
        outputs: isCode
          ? (code.outputs.toJSON() as IOutput[]).map(outputLine)
          : []
      };
    });
    const status = panel.sessionContext.session?.kernel?.status ?? 'off';
    return {
      path: panel.context.path,
      version: this._version(panel),
      kernel: status,
      cells
    };
  }

  private async _execute(
    panel: NotebookPanel,
    index: number
  ): Promise<Record<string, unknown>> {
    const notebook = panel.content;
    await panel.sessionContext.ready;
    notebook.activeCellIndex = index;
    notebook.deselectAll();
    await NotebookActions.run(notebook, panel.sessionContext);
    const model = this._cells(panel)[index] as ICodeCellModel;
    const outputs = (model.outputs.toJSON() as IOutput[]).map(outputLine);
    const failed = outputs.some(o => o.kind === 'error');
    return {
      status: failed ? 'error' : 'done',
      execution_count: model.executionCount,
      cellId: model.id,
      version: this._version(panel),
      outputs
    };
  }

  private async _run(
    panel: NotebookPanel,
    args: Record<string, unknown>
  ): Promise<Record<string, unknown>> {
    const code = String(args.code ?? '');
    if (!code.trim()) {
      throw new RequestError('There is no code to run.');
    }
    const notebook = panel.content;
    notebook.activeCellIndex = this._cells(panel).length - 1;
    NotebookActions.insertBelow(notebook);
    const index = notebook.activeCellIndex;
    const cell = this._cells(panel)[index];
    cell.sharedModel.setSource(code);
    cell.sharedModel.setMetadata('sillytherin_agent', true);
    return this._execute(panel, index);
  }

  private async _edit(
    panel: NotebookPanel,
    args: Record<string, unknown>
  ): Promise<Record<string, unknown>> {
    if (args.version !== this._version(panel)) {
      throw new RequestError(
        'Notebook changed, read it again before correcting.'
      );
    }
    const index = this._cells(panel).findIndex(c => c.id === args.cell_id);
    if (index < 0) {
      throw new RequestError('That cell is not in the notebook.');
    }
    const cell = this._cells(panel)[index];
    if (cell.type !== 'code') {
      throw new RequestError('Notes do not run.');
    }
    cell.sharedModel.setSource(String(args.source ?? ''));
    return this._execute(panel, index);
  }

  private _versions = new WeakMap<INotebookModel, number>();
}

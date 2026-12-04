// Copyright (c) Jupyter Development Team.
// Distributed under the terms of the Modified BSD License.

/**
 * One message from the agent server. The server checks page events strictly,
 * so the field names follow ResearchAgent's frontend/src/chat/events.ts.
 */
export interface IServerEvent {
  type: string;
  text?: string;
  message?: string;
  label?: string;
  title?: string;
  output?: string;
  kind?: string;
  markdown?: string;
  op?: 'read' | 'run' | 'edit';
  args?: Record<string, unknown>;
  running_reply?: boolean;
  request_id?: string;
  ask_id?: string;
  messages?: { role: string; text: string }[];
  pickers?: IPicker[];
  choices?: { id: string; label: string }[];
}

export interface IPickerOption {
  id: string;
  name: string;
  selected: boolean;
  group?: string;
}

export interface IPicker {
  id: string;
  name: string;
  options: IPickerOption[];
}

/** The server names fields in snake_case; the page builds them in camelCase. */
function toSnake(value: unknown): unknown {
  if (Array.isArray(value)) {
    return value.map(toSnake);
  }
  if (value && typeof value === 'object') {
    const out: Record<string, unknown> = {};
    for (const [key, item] of Object.entries(value)) {
      out[key.replace(/[A-Z]/g, c => `_${c.toLowerCase()}`)] = toSnake(item);
    }
    return out;
  }
  return value;
}

export type ConnectionState = 'connecting' | 'open' | 'closed';

/**
 * A WebSocket to the agent server that reconnects with a growing pause.
 */
export class AgentClient {
  constructor(
    private _onEvent: (event: IServerEvent) => void,
    private _onState: (state: ConnectionState) => void
  ) {}

  /** Connect to `url`, closing any earlier socket first. */
  connect(url: string): void {
    this._url = url;
    this._attempt = 0;
    this._open();
  }

  /** Send a page event; false when the socket is not open. */
  send(event: Record<string, unknown>): boolean {
    if (this._socket?.readyState !== WebSocket.OPEN) {
      return false;
    }
    this._socket.send(JSON.stringify(toSnake(event)));
    return true;
  }

  dispose(): void {
    this._disposed = true;
    window.clearTimeout(this._timer);
    this._socket?.close();
  }

  private _open(): void {
    window.clearTimeout(this._timer);
    const old = this._socket;
    this._socket = null;
    old?.close();
    this._onState('connecting');
    let socket: WebSocket;
    try {
      socket = new WebSocket(this._url);
    } catch {
      this._onState('closed');
      return;
    }
    this._socket = socket;
    socket.onopen = () => {
      this._attempt = 0;
      this._onState('open');
    };
    socket.onmessage = message => {
      try {
        this._onEvent(JSON.parse(String(message.data)));
      } catch {
        // A frame that is not JSON is ignored.
      }
    };
    socket.onclose = () => {
      if (this._socket !== socket || this._disposed) {
        return;
      }
      this._socket = null;
      this._onState('closed');
      const pause = Math.min(10000, 500 * 2 ** this._attempt++);
      this._timer = window.setTimeout(() => this._open(), pause);
    };
  }

  private _url = '';
  private _socket: WebSocket | null = null;
  private _attempt = 0;
  private _timer = 0;
  private _disposed = false;
}

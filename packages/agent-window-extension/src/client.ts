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
  messages?: IChatLine[];
  pickers?: IPicker[];
  chat_id?: string;
  chat_groups?: IChatGroup[];
  settings?: ISettingSwitch[];
  switches?: ISettingSwitch[];
  by_you?: boolean;
  result?: unknown;
  choices?: { id: string; label: string }[];
  choice?: string | null;
}

export interface IStepLine {
  title: string;
  output: string;
}

export interface IWorkGroupLine {
  label?: string | null;
  thinking: string;
  steps: IStepLine[];
}

export interface IChatLine {
  role: string;
  text: string;
  group?: IWorkGroupLine;
}

export interface IChatSummary {
  id: string;
  title: string;
  is_naming: boolean;
  activity?: 'idle' | 'replying' | 'waiting';
}

export interface IChatGroup {
  workspace_id: string;
  workspace_name: string;
  chats: IChatSummary[];
}

export interface ISettingSwitch {
  id: string;
  label: string;
  initial: boolean;
  disabled: boolean;
  description: string;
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
    this._chatId = null;
    this._opening = null;
    this._attempt = 0;
    this._open();
  }

  /** Reconnect to a fresh chat. */
  newChat(): void {
    this._chatId = null;
    this._opening = null;
    this._attempt = 0;
    this._open();
  }

  /** Reopen a saved chat from the group `workspaceId`. */
  openChat(chatId: string, workspaceId: string): void {
    this._chatId = chatId;
    this._opening = workspaceId;
    this._attempt = 0;
    this._open();
  }

  /** Ask the server to run a panel action; resolves null when it cannot be answered. */
  panelAction(
    name: string,
    payload: Record<string, unknown>
  ): Promise<unknown> {
    return new Promise(resolve => {
      const requestId = `w${++this._requests}`;
      if (!this.send({ type: 'panel.action', requestId, name, payload })) {
        resolve(null);
        return;
      }
      const timer = window.setTimeout(() => {
        this._waiting.delete(requestId);
        resolve(null);
      }, 15000);
      this._waiting.set(requestId, result => {
        window.clearTimeout(timer);
        resolve(result);
      });
    });
  }

  private _socketUrl(): string {
    if (!this._chatId) {
      return this._url;
    }
    const url = new URL(this._url);
    url.searchParams.set('chat_id', this._chatId);
    if (this._opening) {
      url.searchParams.set('open', '1');
      url.searchParams.set('project_id', this._opening);
    }
    return url.toString();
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
      socket = new WebSocket(this._socketUrl());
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
      let event: IServerEvent;
      try {
        event = JSON.parse(String(message.data));
      } catch {
        return; // A frame that is not JSON is ignored.
      }
      if (event.type === 'session.ready') {
        this._chatId = event.chat_id ?? this._chatId;
        this._opening = null;
      } else if (event.type === 'panel.result') {
        const done = this._waiting.get(String(event.request_id));
        this._waiting.delete(String(event.request_id));
        done?.(event.result);
        return;
      }
      this._onEvent(event);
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
  private _chatId: string | null = null;
  private _opening: string | null = null;
  private _requests = 0;
  private _waiting = new Map<string, (result: unknown) => void>();
  private _socket: WebSocket | null = null;
  private _attempt = 0;
  private _timer = 0;
  private _disposed = false;
}

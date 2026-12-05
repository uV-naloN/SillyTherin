// Copyright (c) Jupyter Development Team.
// Distributed under the terms of the Modified BSD License.
/**
 * @packageDocumentation
 */

import type {
  JupyterFrontEnd,
  JupyterFrontEndPlugin
} from '@jupyterlab/application';
import { ICommandPalette, IThemeManager } from '@jupyterlab/apputils';
import { INotebookTracker } from '@jupyterlab/notebook';
import { ISettingRegistry } from '@jupyterlab/settingregistry';
import { ITranslator } from '@jupyterlab/translation';
import { ThemeButton } from './themebutton';
import type { AgentWindow } from './window';

const COMMAND = 'agent-window:toggle';

/**
 * The floating SillyTherin agent window.
 */
const plugin: JupyterFrontEndPlugin<void> = {
  id: '@jupyterlab/agent-window-extension:plugin',
  description: 'Adds a floating window that talks to the SillyTherin agent.',
  requires: [ISettingRegistry, ITranslator],
  optional: [ICommandPalette, INotebookTracker, IThemeManager],
  autoStart: true,
  activate: (
    app: JupyterFrontEnd,
    settings: ISettingRegistry,
    translator: ITranslator,
    palette: ICommandPalette | null,
    notebooks: INotebookTracker | null,
    themes: IThemeManager | null
  ) => {
    const trans = translator.load('jupyterlab');
    if (themes) {
      // top bar, to the right of the menus, outside the agent window
      app.shell.add(new ThemeButton(themes, trans), 'top', { rank: 1000 });
    }

    // The window loads once its settings are known, so it stays out of the start-up path.
    const ready: Promise<AgentWindow> = settings
      .load(plugin.id)
      .then(async setting => {
        const { AgentWindow } = await import('./window');
        const { NotebookBridge } = await import('./notebookbridge');
        const agent = new AgentWindow(
          trans,
          notebooks ? new NotebookBridge(notebooks) : undefined,
          themes
            ? {
                isDark: () => !!themes.theme && !themes.isLight(themes.theme),
                set: dark =>
                  void themes.setTheme(
                    dark ? 'SillyTherin Dark' : 'SillyTherin Light'
                  )
              }
            : undefined
        );
        const apply = () => {
          const url = new URL(setting.get('serverUrl').composite as string);
          url.searchParams.set('notebook', 'page'); // the agent works on the notebook open here
          agent.connect(url.toString());
        };
        apply();
        let lastUrl = setting.get('serverUrl').composite;
        setting.changed.connect(() => {
          const url = setting.get('serverUrl').composite;
          if (url !== lastUrl) {
            lastUrl = url;
            apply();
          }
        });
        if (!setting.get('openAtStart').composite) {
          agent.setMinimised(true);
        }
        return agent;
      });

    app.commands.addCommand(COMMAND, {
      label: trans.__('Show or Hide Agent Window'),
      describedBy: {
        args: {
          type: 'object',
          properties: {}
        }
      },
      execute: async () => (await ready).toggle()
    });
    palette?.addItem({ command: COMMAND, category: trans.__('Agent') });

    void Promise.all([ready, app.restored]).then(([agent]) => agent.reveal());
  }
};

export default plugin;

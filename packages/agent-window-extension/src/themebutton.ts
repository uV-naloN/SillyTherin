// Copyright (c) Jupyter Development Team.
// Distributed under the terms of the Modified BSD License.

import type { IThemeManager } from '@jupyterlab/apputils';
import type { TranslationBundle } from '@jupyterlab/translation';
import { Widget } from '@lumino/widgets';

const SUN =
  'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4';
const MOON = 'M12 3a9 9 0 1 0 9 9 7 7 0 0 1-9-9z';
const LIGHT = 'SillyTherin Light';
const DARK = 'SillyTherin Dark';

/**
 * A button in the top bar that switches between the SillyTherin light and
 * dark themes. It shows what a click switches to.
 */
export class ThemeButton extends Widget {
  constructor(
    private _themes: IThemeManager,
    private _trans: TranslationBundle
  ) {
    super();
    this.id = 'sillytherin-theme-button';
    this.addClass('jp-ThemeButton');
    this._button = document.createElement('button');
    this._button.type = 'button';
    this._button.className = 'jp-ThemeButton-button';
    this._button.addEventListener('click', () => {
      void this._themes.setTheme(this._isDark() ? LIGHT : DARK);
    });
    this.node.append(this._button);
    this._themes.themeChanged.connect(this._draw, this);
    this._draw();
  }

  dispose(): void {
    this._themes.themeChanged.disconnect(this._draw, this);
    super.dispose();
  }

  private _isDark(): boolean {
    const name = this._themes.theme;
    return !!name && !this._themes.isLight(name);
  }

  private _draw(): void {
    const dark = this._isDark();
    const label = dark
      ? this._trans.__('Switch to light theme')
      : this._trans.__('Switch to dark theme');
    this._button.innerHTML = `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${dark ? SUN : MOON}"/></svg>`;
    this._button.setAttribute('aria-label', label);
    this._button.title = label;
  }

  private _button: HTMLButtonElement;
}

// Copyright (c) Jupyter Development Team.
// Distributed under the terms of the Modified BSD License.

/** How long a leave animation may run before the node is hidden; CSS keeps under it. */
export const LEAVE_MS = 200;

const pending = new WeakMap<HTMLElement, number>();

/** Whether the user asked the system for less motion. */
export function reducedMotion(): boolean {
  return (
    window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false
  );
}

/** Whether `node` is shown and not on its way out. */
export function isShown(node: HTMLElement): boolean {
  return !node.hidden && node.dataset.leaving !== 'true';
}

/**
 * Show or hide `node`, letting `[data-leaving]` CSS play before it hides.
 * A timer, not `animationend`, does the hiding: the event never fires when
 * animations are off or the tab is in the background.
 */
export function setShown(
  node: HTMLElement,
  show: boolean,
  animate = true
): void {
  const timer = pending.get(node);
  if (timer !== undefined) {
    window.clearTimeout(timer);
    pending.delete(node);
  }
  if (show) {
    delete node.dataset.leaving;
    node.hidden = false;
    return;
  }
  if (node.hidden) {
    return;
  }
  if (!animate || reducedMotion()) {
    delete node.dataset.leaving;
    node.hidden = true;
    return;
  }
  node.dataset.leaving = 'true';
  pending.set(
    node,
    window.setTimeout(() => {
      pending.delete(node);
      delete node.dataset.leaving;
      node.hidden = true;
    }, LEAVE_MS)
  );
}

/** Replay the CSS entrance animation of a node that is already shown. */
export function replay(node: HTMLElement): void {
  node.style.animation = 'none';
  void node.offsetWidth;
  node.style.animation = '';
}

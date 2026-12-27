/**
 * @fileoverview Right-click menus for the grid's cells and headers.
 * AG Grid's own context and column menus are Enterprise
 * features; this draws a small menu at the pointer instead (on a phone,
 * a sheet along the bottom: app.css). Escape, a press elsewhere or
 * scrolling the page closes it; arrow keys move between items.
 */

import {keys} from '../keys.js';

/** @type {?HTMLElement} */
let open = null;
/** @type {number} When the menu opened (ms). */
let openedAt = 0;
// The grid scrolls the clicked cell into view just after a right-click;
// scrolls this soon after opening don't close the menu.
const SETTLE_MS = 300;

/** Closes the open menu, if any. */
export function closeMenu() {
  open?.remove();
  open = null;
}

/**
 * Shows a menu where an event happened.
 * @param {!MouseEvent|!TouchEvent|{clientX: number, clientY: number}} event
 *     A right-click or a point; on an iPhone or iPad, the touch that began
 *     a long press (AG Grid passes that on).
 * @param {!Array<?Object>} items {label, shortcut?, action, disabled?};
 *     null draws a rule.
 * @param {string=} title What the menu acts on; shown on the phone's
 *     sheet, which opens away from it.
 */
export function showMenu(event, items, title = '') {
  // A touch event has no position of its own, only its fingers do.
  const finger = event.touches?.[0] ?? event.changedTouches?.[0];
  const {clientX: x, clientY: y} = finger ?? event;
  closeMenu();
  // Escape puts focus back where the menu was opened from.
  const opener = document.activeElement;
  const menu = document.createElement('div');
  menu.className = 'context-menu';
  menu.setAttribute('role', 'menu');
  if (title) {
    menu.setAttribute('aria-label', title);
    const heading = document.createElement('p');
    heading.className = 'context-menu__title';
    heading.setAttribute('aria-hidden', 'true');
    heading.textContent = title;
    menu.append(heading);
  }
  for (const item of items) {
    if (item === null) {
      const rule = document.createElement('hr');
      rule.className = 'context-menu__rule';
      menu.append(rule);
      continue;
    }
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'menu__item';
    button.setAttribute('role', 'menuitem');
    button.disabled = Boolean(item.disabled);
    button.append(item.label);
    if (item.shortcut) {
      const kbd = document.createElement('kbd');
      kbd.textContent = keys(item.shortcut);
      button.append(kbd);
    }
    button.addEventListener('click', () => {
      closeMenu();
      item.action();
    });
    menu.append(button);
  }
  menu.addEventListener('keydown', (event) => {
    const buttons = [...menu.querySelectorAll('button:not([disabled])')];
    const at = buttons.indexOf(document.activeElement);
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const step = event.key === 'ArrowDown' ? 1 : -1;
      buttons[(at + step + buttons.length) % buttons.length].focus();
    } else if (event.key === 'Escape') {
      event.stopPropagation();
      closeMenu();
      if (opener instanceof HTMLElement && opener.isConnected) {
        opener.focus();
      }
    }
  });
  document.body.append(menu);
  // Keep it on screen.
  const box = menu.getBoundingClientRect();
  const left = Math.max(8, Math.min(x, window.innerWidth - box.width - 8));
  const top = Math.max(8, Math.min(y, window.innerHeight - box.height - 8));
  menu.style.setProperty('--menu-left', `${left}px`);
  menu.style.setProperty('--menu-top', `${top}px`);
  open = menu;
  openedAt = performance.now();
  // A finger needs no item picked out for it, only somewhere for Escape.
  menu.tabIndex = -1;
  (finger ? menu : menu.querySelector('button:not([disabled])'))?.focus();
}

// Not mousedown: iOS sends none for a tap on plain text or space.
document.addEventListener('pointerdown', (event) => {
  if (open && !open.contains(event.target)) {
    closeMenu();
  }
});
document.addEventListener(
  'scroll',
  (event) => {
    // The sheet itself may scroll.
    if (event.target === open) {
      return;
    }
    if (performance.now() - openedAt > SETTLE_MS) {
      closeMenu();
    }
  },
  true,
);

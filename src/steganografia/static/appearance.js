/* Apply the saved appearance before styles paint; never store form data. */
(() => {
  'use strict';
  const root = document.documentElement;
  const storageKey = 'steganography-theme';
  let theme = 'dark';
  try {
    if (localStorage.getItem(storageKey) === 'light') theme = 'light';
  } catch (_) { /* Private/storage-restricted browsers still support toggling. */ }
  root.dataset.theme = theme;

  document.addEventListener('DOMContentLoaded', () => {
    const button = document.getElementById('themeToggle');
    if (!button) return;
    function update() {
      const light = root.dataset.theme === 'light';
      const label = light ? 'Switch to dark theme' : 'Switch to light theme';
      button.setAttribute('aria-label', label);
      button.setAttribute('title', label);
    }
    update();
    button.addEventListener('click', () => {
      root.dataset.theme = root.dataset.theme === 'light' ? 'dark' : 'light';
      try { localStorage.setItem(storageKey, root.dataset.theme); } catch (_) {}
      update();
    });
  }, { once: true });
})();

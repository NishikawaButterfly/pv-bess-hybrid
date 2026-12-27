"use strict";

// The theme of the page: that of the system, or the one that the reader chose. This script runs
// before the page is painted, so that a dark page does not begin with a flash of white.
(() => {
  const KEY = "theme";
  const root = document.documentElement;

  // A browser can refuse storage, and then the choice lasts as long as the page.
  function remembered() {
    try {
      return window.localStorage.getItem(KEY);
    } catch {
      return null;
    }
  }

  function remember(theme) {
    try {
      window.localStorage.setItem(KEY, theme);
    } catch {
      // Nothing to do: the page has the theme already.
    }
  }

  function apply(theme) {
    if (theme === "light" || theme === "dark") {
      root.dataset.theme = theme;
    } else {
      delete root.dataset.theme;
    }
  }

  apply(remembered());
  document.addEventListener("DOMContentLoaded", () => {
    for (const choice of document.querySelectorAll("input[name='theme']")) {
      choice.checked = choice.value === (root.dataset.theme ?? "system");
      choice.addEventListener("change", () => {
        apply(choice.value);
        remember(choice.value);
      });
    }
  });
})();

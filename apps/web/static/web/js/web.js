/*
 * The website's few scripts (apps/web, issue #450). A classic script, loaded before Alpine so that
 * the components are registered when `alpine:init` fires. Every page works without it: the mobile
 * menu stays closed, a screenshot opens in a new tab and an FAQ answer opens by its summary.
 */

document.addEventListener('alpine:init', () => {
  /**
   * A picture that opens in a lightbox (partials/lightbox_image.html). The link to the full-size
   * file works without scripts; a plain click opens the native <dialog> instead, a modified click
   * (Ctrl/Cmd, Shift, Alt, the middle button) keeps the link.
   */
  Alpine.data('webLightbox', () => ({
    opened: false,

    open(event) {
      if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      this.opened = true;
      this.$refs.dialog.showModal();
    },

    close() {
      this.$refs.dialog.close();
    },

    // The dialog has no padding, so a click that lands on the dialog itself is a click on the backdrop.
    backdrop(event) {
      if (event.target === this.$refs.dialog) this.close();
    },
  }));
});

/**
 * A link to an FAQ item (`/faq#phone-app`) opens it, on arrival and when the address changes.
 * Without scripts the browser still scrolls to the question, which is then closed.
 */
function openFaqTarget() {
  let id = '';
  try {
    id = decodeURIComponent(location.hash.slice(1));
  } catch (_) {
    return;
  }
  const target = id ? document.getElementById(id) : null;
  if (target instanceof HTMLDetailsElement && target.closest('#faq')) target.open = true;
}

document.addEventListener('DOMContentLoaded', openFaqTarget);
window.addEventListener('hashchange', openFaqTarget);

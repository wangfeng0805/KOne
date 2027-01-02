'use strict';

// Install in the exact document where the tester confirmed the save, just before
// the intercepted response reaches the application. Keep only a tri-state result,
// even if the tester spends longer than the lifetime of a toast at the console.
function watchNotice(review, config) {
  const selector = config.selectors.notice;
  const expected = config.successNotices[Object.keys(config.languages).at(-1)].trim();
  const timeout = config.noticeTimeoutMs ?? 2000;
  return review.evaluateHandle((_, { selector, expected, timeout }) => {
    function current() {
      const nodes = document.querySelectorAll(selector);
      if (nodes.length > 1) throw new Error('ambiguous notice');
      const node = nodes[0];
      if (!node?.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) return null;
      const box = node.getBoundingClientRect();
      if (!box.width || !box.height || box.bottom <= 0 || box.top >= innerHeight ||
          box.right <= 0 || box.left >= innerWidth) return null;
      return node.innerText.trim() === expected ? node : null;
    }

    // An unchanged success from an earlier operation is never new evidence.
    let previous = current();
    const result = new Promise(resolve => {
      let frame, samples = 0;
      function finish(value) {
        cancelAnimationFrame(frame);
        clearTimeout(timer);
        document.removeEventListener('visibilitychange', interrupted);
        resolve(value);
      }
      const interrupted = () => finish(null);
      const timer = setTimeout(() => finish(samples > 1 ? false : null), timeout);
      document.addEventListener('visibilitychange', interrupted);
      function sample() {
        if (document.hidden) return interrupted();
        try {
          const notice = current();
          if (notice && notice !== previous) return finish(true);
          previous = notice;
          samples++;
          frame = requestAnimationFrame(sample);
        } catch {
          interrupted();
        }
      }
      frame = requestAnimationFrame(sample);
    });
    return { result };
  }, { selector, expected, timeout });
}

module.exports = { watchNotice };

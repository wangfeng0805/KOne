// Short, personal browser hints. Never store request payloads, attachments, answers or credentials.
window.AssistMemory = (() => {
  const prefix = 'kasi.assist.v1:';
  const enabled = Vue.ref(false), revision = Vue.ref(0);
  let key = '', state = {};
  const month = 30 * 86400000;

  function load() {
    state = {};
    if (key) {
      try {
        const data = JSON.parse(localStorage.getItem(key));
        if (data && typeof data === 'object' && !Array.isArray(data)) state = data;
      } catch {} // Private browsing may not provide persistent storage.
    }
    enabled.value = !!key && state.disabled !== true;
    // Prune expired and malformed history on account/library entry.
    let pruned = false;
    for (const name of Object.keys(state).filter(n=>n.startsWith('v:history:'))) {
      const clean = history(name.slice('v:history:'.length));
      if (!Array.isArray(state[name]) || clean.length !== state[name].length) {
        if (clean.length) state[name]=clean;
        else delete state[name];
        pruned = true;
      }
    }
    if (pruned) save();
    else revision.value++;
  }
  function save() {
    if (!key) return;
    try {
      if (Object.keys(state).length) localStorage.setItem(key, JSON.stringify(state));
      else localStorage.removeItem(key);
    } catch {} // Continue in memory for this page only.
    revision.value++;
  }
  function scope(user, libraryId) {
    const id = user?.id ?? user?.username;
    const next = id && libraryId ? prefix + JSON.stringify([id, libraryId]) : '';
    if (key !== next) { key = next; load(); }
  }
  function clear() {
    state = enabled.value ? {} : {disabled:true};
    save();
  }
  function toggle(on) {
    if (!key || !!on === enabled.value) return;
    enabled.value = !!on;
    clear();
  }
  function get(name, fallback = null) {
    void revision.value; // Invalidate computed preferences after a clear, account switch or another tab's write.
    if (!enabled.value || !Object.hasOwn(state, 'v:' + name)) return fallback;
    return JSON.parse(JSON.stringify(state['v:' + name]));
  }
  function set(name, value) {
    if (!enabled.value) return;
    if (value == null) delete state['v:' + name];
    else {
      try { state['v:' + name] = JSON.parse(JSON.stringify(value)); }
      catch { return; }
    }
    save();
  }
  window.addEventListener('storage', e => {
    if (key && (e.key === key || e.key === null)) load();
  });

  const safe = text => typeof text === 'string' && text.length >= 2 && text.length <= 120 &&
    !/[\x00-\x1f@]|:\/\/|www\.|密码|口令|验证码|密钥|手机号|身份证|银行卡|令牌|token|password|passwd|secret|cookie|bearer|api[-_ ]?key|authorization|\d{10,}|[\w-]{36,}/i.test(text);
  function history(channel) {
    const rows = get('history:' + channel);
    const now = Date.now();
    return Array.isArray(rows) ? rows.filter(r => safe(r?.text) && r.time > now-month && r.time <= now
      && Number.isSafeInteger(r.count) && r.count > 0).slice(0,30) : [];
  }
  function remember(channel, value) {
    const text = typeof value === 'string' ? value.trim() : '';
    if (!enabled.value || !channel || !safe(text)) return;
    const rows = history(channel), old = rows.find(r => r.text === text);
    set('history:' + channel, [{text, time:Date.now(), count:(old?.count || 0) + 1},
      ...rows.filter(r => r !== old)].slice(0,30));
  }
  function suggest({channel, hint, context, disabled}, typed) {
    if (!enabled.value || !channel || disabled || /[\r\n]/.test(typed)) return '';
    if (typeof hint !== 'string' || !safe(hint)) hint = '';
    if (!typed) return hint || (!context && history(channel)[0]?.text) || '';
    if (Array.from(typed).length < 2) return '';
    const matches = s => s && s.length > typed.length && s.toLowerCase().startsWith(typed.toLowerCase());
    const best = matches(hint) ? hint : history(channel).filter(r => matches(r.text))
      .sort((a,b) => b.count-a.count || b.time-a.time)[0]?.text;
    return best ? typed + best.slice(typed.length) : '';
  }

  // A mirror uses the actual field font, padding and scroll position, so the typed
  // prefix stays native (including the caret) and only the untyped suffix is clickable.
  function bind(field, initial) {
    let options = initial, composing = false, dismissed = false, visible = '', dead = false;
    const overlay = document.createElement('span'), spacer = document.createElement('span');
    const accept = document.createElement('button'), suffix = document.createElement('span');
    const badge = document.createElement('kbd'), origin = document.createElement('small');
    origin.textContent = '上次';
    overlay.className = 'assist-overlay';
    spacer.className = 'assist-prefix';
    spacer.setAttribute('aria-hidden','true');
    accept.className = 'assist-ghost';
    accept.type = 'button';
    accept.tabIndex = -1;
    badge.textContent = 'Tab';
    accept.append(suffix, origin, badge);
    overlay.append(spacer, accept);
    function hide() {
      visible = '';
      field.removeAttribute('data-assist');
      overlay.remove();
    }
    function candidate() {
      if (dead || !options || dismissed || composing || field.disabled || field.readOnly ||
          document.activeElement !== field || field.selectionStart !== field.value.length ||
          field.selectionEnd !== field.value.length || field.scrollTop) return '';
      const text = suggest(options, field.value);
      return field.maxLength > -1 && text.length > field.maxLength ? '' : text;
    }
    function render() {
      const text = candidate();
      if (!text) return hide();
      const css = getComputedStyle(field);
      const px = value => parseFloat(value) || 0;
      const left = px(css.paddingLeft), top = px(css.paddingTop);
      const width = field.clientWidth - left - px(css.paddingRight);
      const height = field.clientHeight - top - px(css.paddingBottom);
      if (width < 48 || height <= 0) return hide();
      if (!overlay.isConnected) field.parentElement.append(overlay);
      const parent = overlay.offsetParent;
      if (!parent) return hide();
      const base = parent.getBoundingClientRect(), box = field.getBoundingClientRect();
      const line = field.tagName === 'TEXTAREA' ? Math.min(height, px(css.lineHeight) || height) : height;
      Object.assign(overlay.style, {
        left: (box.left-base.left+field.clientLeft+left-parent.clientLeft+parent.scrollLeft)+'px',
        top: (box.top-base.top+field.clientTop+top-parent.clientTop+parent.scrollTop)+'px',
        width:width+'px', height:line+'px', font:css.font, letterSpacing:css.letterSpacing
      });
      spacer.style.marginLeft = -field.scrollLeft + 'px';
      spacer.textContent = field.value;
      suffix.textContent = text.slice(field.value.length);
      const room = width - spacer.getBoundingClientRect().width + field.scrollLeft;
      if (room < 42) return hide();
      badge.hidden = room < 92;
      origin.hidden = !!field.value || !!options.hint || room < 150;
      accept.title = (field.value ? '补全' : options.hint ? '推荐追问' : '上次输入') + ' · ' + text;
      accept.setAttribute('aria-label','补全为 '+text+'，按 Tab 接受，Esc 忽略');
      field.dataset.assist = '';
      visible = text;
    }
    function apply() {
      if (!visible || candidate() !== visible || !accept.getClientRects().length) return false;
      // Modal and clipped suggestions do not own Tab, even if the field retains focus.
      const rect = suffix.getBoundingClientRect();
      if (!rect.width || !accept.contains(document.elementFromPoint(rect.left+rect.width/2, rect.top+rect.height/2))) return false;
      const value = visible;
      hide();
      field.setRangeText(value.slice(field.value.length), field.value.length, field.value.length, 'end');
      field.dispatchEvent(new Event('input', {bubbles:true}));
      return true;
    }
    const events = {
      focus() { dismissed = false; render(); },
      blur:hide,
      input(e) { dismissed = false; if (e.isComposing) composing = true; render(); },
      compositionstart() { composing = true; hide(); },
      compositionend() { composing = false; render(); },
      scroll:render, select:render,
      keydown(e) {
        if (!visible || e.defaultPrevented || e.isComposing || e.keyCode===229 ||
            e.ctrlKey || e.altKey || e.metaKey || e.shiftKey) return;
        if (e.key === 'Escape') { dismissed = true; hide(); e.preventDefault(); e.stopPropagation(); }
        if (e.key === 'Tab' && apply()) { e.preventDefault(); e.stopPropagation(); }
      }
    };
    accept.addEventListener('mousedown',e=>e.preventDefault());
    accept.addEventListener('click',apply);
    for (const [type, fn] of Object.entries(events)) field.addEventListener(type, fn);
    document.addEventListener('selectionchange',render);
    const observer = new ResizeObserver(render);
    observer.observe(field);
    const stop = Vue.watch(revision,render);
    render();
    return {
      update(value) { options=value; Vue.nextTick(render); },
      dispose() {
        dead=true;
        stop();
        observer.disconnect();
        document.removeEventListener('selectionchange',render);
        for (const [type, fn] of Object.entries(events)) field.removeEventListener(type,fn);
        hide();
      }
    };
  }
  function attach(el, {value}) {
    const field = el.matches('input,textarea') ? el : el.querySelector('textarea,input');
    if (field !== el.__assistField) {
      el.__assist?.dispose();
      el.__assistField = field;
      el.__assist = field ? bind(field, value) : null;
    } else el.__assist?.update(value);
  }
  const ghost = {mounted:attach, updated:attach, beforeUnmount(el){el.__assist?.dispose();}};
  return {scope, get, set, enabled, toggle, clear, remember, ghost};
})();

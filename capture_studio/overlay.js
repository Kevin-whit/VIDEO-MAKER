(() => {
  const INIT = __CS_INIT_JSON__;
  if (window.__CS_INSTALLED__) {
    if (window.__CS_API__) {
      window.__CS_API__.setHoverEnabled(INIT.hoverEnabled);
      window.__CS_API__.setClickToCapture(INIT.clickToCapture);
      window.__CS_API__.setBlurMode(INIT.blurMode);
      window.__CS_API__.setRecordingState(INIT.recordingState);
    }
    return;
  }
  window.__CS_INSTALLED__ = true;

  const state = {
    hoverEnabled: !!INIT.hoverEnabled,
    clickToCapture: !!INIT.clickToCapture,
    blurMode: !!INIT.blurMode,
    recordingState: INIT.recordingState || 'idle',
    overlayVisible: true,
    lastHover: null,
    lastHoverEl: null,
    lastCaptureAt: 0,
    blurredElements: new Map(), // Element -> { origFilter, origOutline, origOutlineOffset, selector, label }
  };
  window.__CS_STATE__ = state;

  function ensureUI() {
    if (!document.documentElement) return null;
    let box = document.getElementById('__cs_hover_box__');
    if (!box) {
      box = document.createElement('div');
      box.id = '__cs_hover_box__';
      Object.assign(box.style, {
        position: 'fixed',
        zIndex: '2147483645',
        pointerEvents: 'none',
        border: '2.5px solid #EA580C',
        borderRadius: '6px',
        background: 'rgba(234, 88, 12, 0.10)',
        boxShadow: '0 0 0 2px rgba(255,255,255,0.85), 0 4px 16px rgba(234,88,12,0.35)',
        transition: 'all 60ms ease-out',
        display: 'none',
      });
      document.documentElement.appendChild(box);
    }

    let tip = document.getElementById('__cs_hover_tip__');
    if (!tip) {
      tip = document.createElement('div');
      tip.id = '__cs_hover_tip__';
      Object.assign(tip.style, {
        position: 'fixed',
        zIndex: '2147483646',
        pointerEvents: 'none',
        background: '#0F172A',
        color: '#F8FAFC',
        border: '1px solid #EA580C',
        borderRadius: '6px',
        padding: '3px 8px',
        fontFamily: 'Segoe UI, system-ui, sans-serif',
        fontSize: '12px',
        fontWeight: '600',
        lineHeight: '1.3',
        maxWidth: '380px',
        whiteSpace: 'nowrap',
        overflow: 'hidden',
        textOverflow: 'ellipsis',
        boxShadow: '0 4px 14px rgba(0,0,0,0.45)',
        display: 'none',
      });
      document.documentElement.appendChild(tip);
    }

    let rec = document.getElementById('__cs_rec_pill__');
    if (!rec) {
      rec = document.createElement('div');
      rec.id = '__cs_rec_pill__';
      Object.assign(rec.style, {
        position: 'fixed',
        top: '10px',
        right: '12px',
        zIndex: '2147483647',
        pointerEvents: 'none',
        background: 'rgba(15, 23, 42, 0.92)',
        color: '#F8FAFC',
        border: '1px solid rgba(234, 88, 12, 0.8)',
        borderRadius: '999px',
        padding: '4px 11px',
        fontFamily: 'Segoe UI, system-ui, sans-serif',
        fontSize: '11px',
        fontWeight: '700',
        letterSpacing: '0.03em',
        display: 'none',
        boxShadow: '0 4px 14px rgba(0,0,0,0.4)',
      });
      document.documentElement.appendChild(rec);
    }

    let toastEl = document.getElementById('__cs_toast_pill__');
    if (!toastEl) {
      toastEl = document.createElement('div');
      toastEl.id = '__cs_toast_pill__';
      Object.assign(toastEl.style, {
        position: 'fixed',
        bottom: '16px',
        right: '16px',
        zIndex: '2147483647',
        pointerEvents: 'none',
        background: 'rgba(6, 78, 59, 0.95)',
        color: '#ECFDF5',
        border: '1px solid #10B981',
        borderRadius: '10px',
        padding: '7px 14px',
        fontFamily: 'Segoe UI, system-ui, sans-serif',
        fontSize: '12px',
        fontWeight: '700',
        display: 'none',
        boxShadow: '0 6px 20px rgba(0,0,0,0.45)',
      });
      document.documentElement.appendChild(toastEl);
    }
    return { box, tip, rec, toastEl };
  }

  function isOverlayEl(el) {
    if (!el || !el.id) return false;
    return el.id.startsWith('__cs_');
  }

  function elementLabel(el) {
    if (!el) return '';
    const aria = (el.getAttribute && el.getAttribute('aria-label')) || '';
    const title = (el.getAttribute && el.getAttribute('title')) || '';
    const placeholder = (el.getAttribute && el.getAttribute('placeholder')) || '';
    const alt = (el.getAttribute && el.getAttribute('alt')) || '';
    const text = (el.innerText || el.value || '').replace(/\s+/g, ' ').trim();
    const raw = aria || title || placeholder || alt || text || el.id || el.name || el.tagName.toLowerCase();
    return String(raw).slice(0, 70);
  }

  function buildSelector(el) {
    if (!el || el.nodeType !== 1) return '';
    if (el.id) return '#' + CSS.escape(el.id);
    const parts = [];
    let cur = el;
    let depth = 0;
    while (cur && cur.nodeType === 1 && depth < 4) {
      let seg = cur.tagName.toLowerCase();
      if (cur.id) {
        parts.unshift('#' + CSS.escape(cur.id));
        break;
      }
      if (cur.classList && cur.classList.length) {
        const cls = Array.from(cur.classList).slice(0, 2).map(c => '.' + CSS.escape(c)).join('');
        seg += cls;
      }
      parts.unshift(seg);
      cur = cur.parentElement;
      depth++;
    }
    return parts.join(' > ');
  }

  function applyBlurEditIndicators(showIndicator) {
    for (const [el, meta] of state.blurredElements.entries()) {
      if (!document.contains(el)) {
        state.blurredElements.delete(el);
        continue;
      }
      el.style.filter = 'blur(8px)';
      if (showIndicator) {
        el.style.outline = '2px dashed rgba(139, 92, 246, 0.85)';
        el.style.outlineOffset = '2px';
      } else {
        el.style.outline = meta.origOutline || '';
        el.style.outlineOffset = meta.origOutlineOffset || '';
      }
    }
  }

  function toggleBlurElement(el) {
    if (!el || isOverlayEl(el) || el === document.documentElement || el === document.body) {
      return null;
    }
    if (state.blurredElements.has(el)) {
      const meta = state.blurredElements.get(el);
      el.style.filter = meta.origFilter || '';
      el.style.outline = meta.origOutline || '';
      el.style.outlineOffset = meta.origOutlineOffset || '';
      el.removeAttribute('data-cs-blurred');
      state.blurredElements.delete(el);
      window.__CS_API__.showCaptureToast('🛡️ Unblurred element');
      return { action: 'unblurred', count: state.blurredElements.size };
    }
    const meta = {
      origFilter: el.style.filter || '',
      origOutline: el.style.outline || '',
      origOutlineOffset: el.style.outlineOffset || '',
      selector: buildSelector(el),
      label: elementLabel(el),
    };
    state.blurredElements.set(el, meta);
    el.setAttribute('data-cs-blurred', '1');
    el.style.filter = 'blur(8px)';
    if (state.overlayVisible) {
      el.style.outline = '2px dashed rgba(139, 92, 246, 0.85)';
      el.style.outlineOffset = '2px';
    }
    window.__CS_API__.showCaptureToast(`🛡️ Privacy Blur applied (${state.blurredElements.size})`);
    return { action: 'blurred', selector: meta.selector, label: meta.label, count: state.blurredElements.size };
  }

  function clearAllBlurs() {
    for (const [el, meta] of state.blurredElements.entries()) {
      if (document.contains(el)) {
        el.style.filter = meta.origFilter || '';
        el.style.outline = meta.origOutline || '';
        el.style.outlineOffset = meta.origOutlineOffset || '';
        el.removeAttribute('data-cs-blurred');
      }
    }
    state.blurredElements.clear();
    return 0;
  }

  function getBlurredRegions() {
    const scrollX = window.scrollX || document.documentElement.scrollLeft || 0;
    const scrollY = window.scrollY || document.documentElement.scrollTop || 0;
    const dpr = window.devicePixelRatio || 1;
    const vp = { width: window.innerWidth, height: window.innerHeight };
    const out = [];
    for (const [el, meta] of state.blurredElements.entries()) {
      if (!document.contains(el)) {
        state.blurredElements.delete(el);
        continue;
      }
      const r = el.getBoundingClientRect();
      if (r.width < 2 || r.height < 2) continue;
      out.push({
        selector: meta.selector,
        label: meta.label,
        rect: { x: r.left, y: r.top, width: r.width, height: r.height },
        pageRect: { x: r.left + scrollX, y: r.top + scrollY, width: r.width, height: r.height },
        dpr,
        viewport: vp,
      });
    }
    return out;
  }

  function highlightElement(el) {
    const ui = ensureUI();
    if (!ui) return null;
    if (!el || isOverlayEl(el) || el === document.documentElement || el === document.body) {
      ui.box.style.display = 'none';
      ui.tip.style.display = 'none';
      return null;
    }
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return null;

    const label = elementLabel(el);
    const scrollX = window.scrollX || document.documentElement.scrollLeft || 0;
    const scrollY = window.scrollY || document.documentElement.scrollTop || 0;
    const info = {
      label,
      tag: el.tagName.toLowerCase(),
      selector: buildSelector(el),
      rect: { x: r.left, y: r.top, width: r.width, height: r.height },
      pageRect: { x: r.left + scrollX, y: r.top + scrollY, width: r.width, height: r.height },
      scroll: { x: scrollX, y: scrollY },
      dpr: window.devicePixelRatio || 1,
      viewport: { width: window.innerWidth, height: window.innerHeight },
    };
    state.lastHover = info;
    state.lastHoverEl = el;

    if ((state.hoverEnabled || state.blurMode) && state.overlayVisible) {
      const isBlur = !!state.blurMode;
      ui.box.style.border = isBlur ? '2.5px dashed #8B5CF6' : '2.5px solid #EA580C';
      ui.box.style.background = isBlur ? 'rgba(139, 92, 246, 0.14)' : 'rgba(234, 88, 12, 0.10)';
      ui.box.style.boxShadow = isBlur
        ? '0 0 0 2px rgba(255,255,255,0.85), 0 4px 16px rgba(139,92,246,0.35)'
        : '0 0 0 2px rgba(255,255,255,0.85), 0 4px 16px rgba(234,88,12,0.35)';
      ui.tip.style.borderColor = isBlur ? '#8B5CF6' : '#EA580C';

      ui.box.style.left = Math.max(0, r.left - 2) + 'px';
      ui.box.style.top = Math.max(0, r.top - 2) + 'px';
      ui.box.style.width = (r.width + 4) + 'px';
      ui.box.style.height = (r.height + 4) + 'px';
      ui.box.style.display = 'block';

      const alreadyBlurred = state.blurredElements.has(el);
      const hint = isBlur
        ? (alreadyBlurred ? '[Click/F9 Unblur]' : '[Click/F9 Blur]')
        : (state.clickToCapture ? '[Click/F8 · F9 Blur]' : '[F8 Capture · F9 Blur]');
      ui.tip.textContent = `${info.tag.toUpperCase()} · ${label}  ${hint}`;
      const tipTop = r.top > 34 ? (r.top - 30) : (r.bottom + 6);
      const tipLeft = Math.min(Math.max(6, r.left), Math.max(6, window.innerWidth - 390));
      ui.tip.style.left = tipLeft + 'px';
      ui.tip.style.top = tipTop + 'px';
      ui.tip.style.display = 'block';
    } else {
      ui.box.style.display = 'none';
      ui.tip.style.display = 'none';
    }
    return info;
  }

  function refreshRecPill() {
    const ui = ensureUI();
    if (!ui) return;
    if (!state.overlayVisible) {
      ui.rec.style.display = 'none';
      return;
    }
    if (state.recordingState === 'recording') {
      ui.rec.textContent = '● REC · Capture Studio';
      ui.rec.style.borderColor = '#EF4444';
      ui.rec.style.color = '#FCA5A5';
      ui.rec.style.display = 'block';
    } else if (state.recordingState === 'paused') {
      ui.rec.textContent = '❚❚ PAUSED · Capture Studio';
      ui.rec.style.borderColor = '#F59E0B';
      ui.rec.style.color = '#FCD34D';
      ui.rec.style.display = 'block';
    } else if (state.blurMode) {
      ui.rec.textContent = `🛡️ BLUR MODE (${state.blurredElements.size}) · F9`;
      ui.rec.style.borderColor = '#8B5CF6';
      ui.rec.style.color = '#DDD6FE';
      ui.rec.style.display = 'block';
    } else {
      ui.rec.style.display = 'none';
    }
  }

  function triggerCapture(triggerName, hoverInfo) {
    const now = Date.now();
    if (now - state.lastCaptureAt < 280) return;
    state.lastCaptureAt = now;
    if (typeof window.__csCaptureTrigger === 'function') {
      window.__csCaptureTrigger(JSON.stringify({ trigger: triggerName, hover: hoverInfo || state.lastHover }));
    }
  }

  document.addEventListener('mousemove', (ev) => {
    if (!state.hoverEnabled && !state.blurMode) return;
    const target = document.elementFromPoint(ev.clientX, ev.clientY);
    if (target) highlightElement(target);
  }, true);

  document.addEventListener('keydown', (ev) => {
    if (ev.key === 'F8') {
      ev.preventDefault();
      ev.stopPropagation();
      triggerCapture('f8', state.lastHover);
    } else if (ev.key === 'F9') {
      ev.preventDefault();
      ev.stopPropagation();
      if (state.lastHoverEl && document.contains(state.lastHoverEl)) {
        toggleBlurElement(state.lastHoverEl);
        refreshRecPill();
      } else {
        state.blurMode = !state.blurMode;
        refreshRecPill();
        window.__CS_API__.showCaptureToast(state.blurMode ? '🛡️ Privacy Blur Mode ON (F9)' : '🛡️ Privacy Blur Mode OFF');
      }
    }
  }, true);

  document.addEventListener('mousedown', (ev) => {
    if (ev.button !== 0) return;
    const target = document.elementFromPoint(ev.clientX, ev.clientY);
    if (!target || isOverlayEl(target)) return;
    if (state.blurMode) {
      ev.preventDefault();
      ev.stopPropagation();
      toggleBlurElement(target);
      refreshRecPill();
      return;
    }
    if (state.clickToCapture) {
      const info = highlightElement(target);
      triggerCapture('click', info || state.lastHover);
    }
  }, true);

  let toastTimer = null;

  window.__CS_API__ = {
    setHoverEnabled(enabled) {
      state.hoverEnabled = !!enabled;
      const ui = ensureUI();
      if (ui && !state.hoverEnabled && !state.blurMode) {
        ui.box.style.display = 'none';
        ui.tip.style.display = 'none';
      }
      return state.hoverEnabled;
    },
    setClickToCapture(enabled) {
      state.clickToCapture = !!enabled;
      return state.clickToCapture;
    },
    setBlurMode(enabled) {
      state.blurMode = !!enabled;
      refreshRecPill();
      return state.blurMode;
    },
    setOverlayVisible(visible) {
      state.overlayVisible = !!visible;
      const ui = ensureUI();
      if (ui && !state.overlayVisible) {
        ui.box.style.display = 'none';
        ui.tip.style.display = 'none';
        ui.rec.style.display = 'none';
        ui.toastEl.style.display = 'none';
        applyBlurEditIndicators(false);
      } else {
        applyBlurEditIndicators(true);
        refreshRecPill();
      }
      return state.overlayVisible;
    },
    setRecordingState(recState) {
      state.recordingState = recState || 'idle';
      refreshRecPill();
      return state.recordingState;
    },
    showCaptureToast(msg) {
      const ui = ensureUI();
      if (!ui || !state.overlayVisible) return;
      ui.toastEl.textContent = msg || '✓ Captured';
      ui.toastEl.style.display = 'block';
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => { ui.toastEl.style.display = 'none'; }, 1400);
    },
    getLastHover() {
      return state.lastHover;
    },
    hoverSelector(selector) {
      const el = document.querySelector(selector);
      if (!el) return null;
      el.scrollIntoView({ block: 'center', inline: 'center' });
      return highlightElement(el);
    },
    blurSelector(selector) {
      const el = document.querySelector(selector);
      if (!el) return null;
      el.scrollIntoView({ block: 'center', inline: 'center' });
      const res = toggleBlurElement(el);
      refreshRecPill();
      return res;
    },
    clearBlurs() {
      const count = clearAllBlurs();
      refreshRecPill();
      return count;
    },
    getBlurredRegions() {
      return getBlurredRegions();
    },
  };

  refreshRecPill();
})();

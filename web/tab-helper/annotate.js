'use strict';

// Injected into the top frame of one user-selected tab, in an isolated world.
// No page content, keystrokes or URLs are sent to the recorder.
(() => {
  const port = chrome.runtime.connect({name: 'tab'});
  let configured, drawingSize;
  const viewport = () => [innerWidth, innerHeight];
  const controller = new AbortController();
  const on = (name, fn) => window.addEventListener(name, fn, {capture: true, signal: controller.signal});
  const history = [];
  let started = false, ink, layer, clear, sendTimer, pending, justEnded = false;
  function show(text) {
    if (!layer) {
      layer = document.createElement('div');
      layer.popover = 'manual';
      layer.style.cssText = 'all: initial !important; position: fixed !important; inset: 0 !important;' +
        'display: block !important; pointer-events: none !important; z-index: 2147483647 !important;';
      layer.attachShadow({mode: 'open'});
      document.documentElement.append(layer);
      layer.showPopover();
    }
    const label = document.createElement('span');
    label.style.cssText = 'position:absolute;bottom:12px;left:50%;transform:translateX(-50%);' +
      'width:max-content;max-width:90vw;font:600 14px/1.5 system-ui;background:#102b30;' +
      'color:white;padding:8px 14px;border-radius:12px;text-align:center;';
    label.textContent = text;
    layer.shadowRoot.replaceChildren(label);
    clearTimeout(clear);
    if (!ink) clear = setTimeout(hide, 900);
  }
  function hide() {
    layer?.remove();
    layer = null;
    clearTimeout(clear);
  }
  function sendPointer() {
    clearTimeout(sendTimer);
    sendTimer = null;
    if (pending) port.postMessage(pending);
    pending = null;
  }
  function pointer(event) {
    if (!started || (event && !event.isTrusted)) return;
    const point = event ? [event.clientX / innerWidth, event.clientY / innerHeight] : null;
    const at = event ? inputTime(event) : Date.now();
    pending = {at, pointer: point?.every(p => p >= 0 && p <= 1) ? point : null, viewport: viewport()};
    // Sample the replay trail lightly, but keep the precise pointer motion
    // here briefly so a shortcut can use the position at the actual press.
    history.push(pending);
    while (history.length > 1 && history[1].at < at - 2000) history.shift();
    if (!sendTimer) sendTimer = setTimeout(sendPointer, 40);
    if (!pending.pointer) sendPointer();
  }
  function cancel() {
    if (ink) port.postMessage({draft: null});
    ink?.close();
    ink = null;
    hide();
  }
  function submit(mark) {
    // A click is dispatched after pointerup, even if its target disappeared.
    if (ink) {
      justEnded = true;
      setTimeout(() => { justEnded = false; }, 350);
    }
    mark.viewport = ink ? drawingSize : viewport();
    ink = null;
    hide();
    port.postMessage({mark});
  }
  function arm() {
    if (document.hidden) return;
    if (ink) return cancel();
    show('Click to mark or drag to draw · Esc cancels');
    clearTimeout(clear);
    const hint = layer.shadowRoot.querySelector('span');
    clear = setTimeout(() => hint.remove(), 1600);
    const canvas = document.createElement('canvas');
    canvas.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;pointer-events:auto;' +
      'cursor:crosshair;touch-action:none;box-shadow:inset 0 0 0 2px #ffca28;';
    for (const type of ['pointerdown', 'pointerup', 'pointermove', 'contextmenu']) {
      canvas.addEventListener(type, event => event.stopPropagation());
    }
    // Let the target stay visible and stationary underneath the entire stroke.
    canvas.addEventListener('pointermove', () => hint.remove(), {once: true});
    canvas.addEventListener('pointerdown', () => hint.remove(), {once: true});
    canvas.addEventListener('wheel', event => event.preventDefault(), {passive: false});
    layer.shadowRoot.prepend(canvas);
    drawingSize = viewport();
    canvas.width = innerWidth * devicePixelRatio;
    canvas.height = innerHeight * devicePixelRatio;
    ink = collectInk(canvas, () => ({w: innerWidth, h: innerHeight, left: 0, top: 0}),
      submit, cancel, draft => port.postMessage({draft: {...draft, viewport: drawingSize}}));
  }
  port.onMessage.addListener(msg => {
    if (msg.handle) {
      try {
        navigator.mediaDevices.setCaptureHandleConfig({handle: msg.handle, permittedOrigins: [msg.origin]});
        configured = globalThis.pointtakeHandle = msg.handle;
      } catch {
        port.disconnect();
      }
    } else if (msg.action === 'start') {
      started = true;
      for (const type of ['click', 'dblclick', 'auxclick', 'mousedown', 'mouseup']) {
        on(type, event => {
          if (ink || justEnded) {
            event.preventDefault();
            event.stopImmediatePropagation();
          }
        });
      }
      on('pointermove', pointer);
      on('pointerdown', pointer);
      on('pointerover', e => { if (e.target instanceof HTMLIFrameElement && e.isTrusted) pointer(null); });
      on('pointerout', e => { if (!e.relatedTarget && e.isTrusted) pointer(null); });
      on('blur', () => pointer(null));
      on('pagehide', () => { ink?.finish(); pointer(null); });
      on('resize', () => { ink?.finish(); cancel(); pointer(null); });
      on('keydown', e => {
        if (ink && e.key === 'Escape') {
          e.preventDefault();
          e.stopImmediatePropagation();
          cancel();
        }
      });
      arm();
    } else if (msg.action === 'flush') {
      ink?.finish();
      sendPointer();
      port.postMessage({flushed: true});
    } else if (msg.action === 'arm') arm();
    else if (msg.action === 'point') {
      const sample = history.findLast(p => p.at <= msg.at);
      if (ink || document.hidden) return;
      if (!sample?.pointer) return show('Move the pointer into the shared page');
      const [x, y] = sample.pointer;
      sendPointer();
      port.postMessage({hover: {at: msg.at, x, y, viewport: sample.viewport}});
    } else if (!ink) show(msg.action === 'saved' ? 'Mark saved' : 'Mark unavailable');
  });
  port.onDisconnect.addListener(() => {
    controller.abort();
    clearTimeout(sendTimer);
    ink?.close();
    hide();
    if (configured && globalThis.pointtakeHandle === configured) {
      navigator.mediaDevices.setCaptureHandleConfig({});
      delete globalThis.pointtakeHandle;
    }
  });
})();

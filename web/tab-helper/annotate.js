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
  let started = false, ink, layer, clear, sendTimer, pending, release;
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
    label.style.cssText = 'position:absolute;top:12px;left:50%;transform:translateX(-50%);' +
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
    if (ink && event) layer?.shadowRoot.querySelector('span')?.remove();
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
    canvas.addEventListener('wheel', event => event.preventDefault(), {passive: false});
    layer.shadowRoot.prepend(canvas);
    drawingSize = viewport();
    canvas.width = innerWidth * devicePixelRatio;
    canvas.height = innerHeight * devicePixelRatio;
    ink = collectInk(canvas, () => ({w: innerWidth, h: innerHeight, left: 0, top: 0}),
      submit, cancel, draft => port.postMessage({draft: {...draft, viewport: drawingSize}}), true);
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
      // A click can follow pointerup after its canvas is gone. Absorb it
      // and a double-click in place, without swallowing the next real action
      // elsewhere in the page or after a drawing's grouping delay.
      for (const type of ['click', 'dblclick', 'auxclick', 'mousedown', 'mouseup', 'pointerdown', 'pointerup']) {
        on(type, event => {
          if (!event.isTrusted) return;
          if (ink && type === 'pointerup') release = {x: event.clientX, y: event.clientY, at: event.timeStamp};
          if (ink && type.startsWith('pointer')) return;
          if (ink || (release && event.timeStamp - release.at < 350 &&
              Math.hypot(event.clientX - release.x, event.clientY - release.y) < 5)) {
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
      on('visibilitychange', () => port.postMessage({hidden: document.hidden}));
      on('pagehide', () => { ink?.finish(); pointer(null); });
      on('resize', () => { ink?.finish(); cancel(); pointer(null); });
      on('keydown', e => {
        if (ink && e.isTrusted && e.key === 'Escape') {
          e.preventDefault();
          e.stopImmediatePropagation();
          cancel();
        }
      });
      if (document.hidden) port.postMessage({hidden: true});
      else if (msg.arm) arm();
    } else if (msg.action === 'suspend') {
      // Completed strokes keep their original time even if the user
      // switches tabs during the grouping delay. Never leave a hidden
      // tab armed to intercept the first click when they return.
      ink?.finish();
      cancel();
      pointer(null);
    } else if (msg.action === 'flush') {
      ink?.finish();
      sendPointer();
      port.postMessage({flushed: true});
    } else if (msg.action === 'arm') arm();
    else if (msg.action === 'point') {
      const sample = history.findLast(p => p.at <= msg.at);
      if (document.hidden || ink?.drawing) return;
      if (!sample?.pointer) {
        if (!ink) show('Move over the page, or choose Mark to point inside embedded content');
        return;
      }
      const [x, y] = sample.pointer;
      if (ink) cancel();
      sendPointer();
      port.postMessage({hover: {at: msg.at, x, y, viewport: sample.viewport}});
    } else if (msg.action === 'failed' && !ink) show('Mark unavailable');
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

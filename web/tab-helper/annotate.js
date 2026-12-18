'use strict';

// Injected into the top frame of one user-selected tab, in an isolated world.
// No page content, keystrokes or URLs are sent to the recorder.
(() => {
  const port = chrome.runtime.connect({name: 'tab'});
  const controller = new AbortController();
  const on = (name, fn) => window.addEventListener(name, fn, {capture: true, signal: controller.signal});
  let started = false, last, ink, layer, clear, sendTimer, pending, justEnded = false;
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
    if (event && !event.isTrusted) return;
    last = event ? [event.clientX / innerWidth, event.clientY / innerHeight] : null;
    if (!started) return;
    pending = {at: Date.now(), pointer: last};
    if (!sendTimer) sendTimer = setTimeout(sendPointer, 40);
    if (!last) sendPointer();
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
    ink = null;
    hide();
    port.postMessage({mark});
  }
  function arm() {
    if (document.hidden) return;
    if (ink) return cancel();
    show('Click to mark or drag to draw · Esc cancels');
    clearTimeout(clear);
    const canvas = document.createElement('canvas');
    canvas.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;pointer-events:auto;' +
      'cursor:crosshair;touch-action:none;box-shadow:inset 0 0 0 2px #ffca28;';
    for (const type of ['pointerdown', 'pointerup', 'pointermove', 'contextmenu']) {
      canvas.addEventListener(type, event => event.stopPropagation());
    }
    layer.shadowRoot.prepend(canvas);
    canvas.width = innerWidth * devicePixelRatio;
    canvas.height = innerHeight * devicePixelRatio;
    ink = collectInk(canvas, () => ({w: innerWidth, h: innerHeight, left: 0, top: 0}),
      submit, cancel, draft => port.postMessage({draft}));
  }
  port.onMessage.addListener(msg => {
    if (msg.handle) {
      try {
        navigator.mediaDevices.setCaptureHandleConfig({handle: msg.handle, permittedOrigins: [msg.origin]});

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
    } else if (msg.action === 'arm') arm();
    else if (msg.action === 'point' && !ink) {
      if (last && !document.hidden) submit({at: Date.now(), x: last[0], y: last[1]});
      else show('Move the pointer into the shared page');
    } else if (!ink) show(msg.action === 'saved' ? 'Mark saved' : 'Mark unavailable');
  });
  port.onDisconnect.addListener(() => {
    controller.abort();
    clearTimeout(sendTimer);
    ink?.close();
    hide();
    navigator.mediaDevices.setCaptureHandleConfig({});
  });
})();

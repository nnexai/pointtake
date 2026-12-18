'use strict';

function inputTime(event) {
  const at = Math.round(performance.timeOrigin + event.timeStamp);
  const now = Date.now();
  return Math.abs(now - at) < 1500 ? at : now;
}

// Coordinates stay in the picture's space. A circle can end exactly at its
// starting point, so classify by the entire path, never by the release alone.
function drawStrokes(canvas, strokes, {w, h, left, top}, elapsed = Infinity) {
  const ctx = canvas.getContext('2d');
  ctx.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.lineJoin = ctx.lineCap = 'round';
  for (const [width, color] of [[7, '#10191c'], [4, '#ffca28']]) {
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    for (const line of strokes) {
      ctx.beginPath();
      if (line.length === 1 && line[0][2] <= elapsed) {
        ctx.arc(left + line[0][0] * w, top + line[0][1] * h, width / 2, 0, 2 * Math.PI);
        ctx.fillStyle = color;
        ctx.fill();
        continue;
      }
      for (const [x, y, ms] of line) {
        if (ms > elapsed) break;
        ctx.lineTo(left + x * w, top + y * h);
      }
      ctx.stroke();
    }
  }
}

function collectInk(canvas, box, submit, cancel, draft, coverPage = false) {
  const strokes = [];
  let start = 0, pointer = null, timer, rect, total = 0;
  const controller = new AbortController();
  const surface = coverPage ? window : canvas;
  const on = (name, fn) => surface.addEventListener(name, event => {
    if (!event.isTrusted) return;
    // In a shared tab, consume the gesture before document-level handlers
    // (for example, a menu's outside-click listener) can dismiss the target.
    if (coverPage) event.stopImmediatePropagation();
    fn(event);
  }, {capture: coverPage, signal: controller.signal});
  const xy = event => {
    const bounds = canvas.getBoundingClientRect();
    const x = (event.clientX - bounds.left - rect.left) / rect.w;
    const y = (event.clientY - bounds.top - rect.top) / rect.h;
    return [x, y];
  };
  const display = () => drawStrokes(canvas, strokes, rect);
  const close = () => {
    clearTimeout(timer);
    controller.abort();
  };
  const finish = () => {
    if (!strokes.length || controller.signal.aborted) return;
    close();
    const [x, y] = strokes[0][0];
    const drawing = strokes.length > 1 || strokes[0].length > 1;
    submit({at: start, x, y, ...(drawing ? {strokes} : {})});
  };
  const abort = () => { close(); cancel(); };
  const move = event => {
    if (pointer !== event.pointerId) return;
    const [x, y] = xy(event);
    const line = strokes.at(-1), [u, v] = line.at(-1);
    if (Math.max(Math.abs(x - u) * rect.w, Math.abs(y - v) * rect.h) < (line.length === 1 ? 4 : 1)) return;
    if (total >= 4096) return;
    const clamp = value => Math.max(0, Math.min(1, value));
    line.push([clamp(x), clamp(y), Math.min(120000, Math.max(line.at(-1)[2], inputTime(event) - start))]);
    total++;
  };
  on('pointerdown', event => {
    if (event.button !== 0 || pointer !== null) return;
    if (total >= 4096) return finish();
    rect = box();
    const [x, y] = xy(event);
    if (!(x >= 0 && x <= 1 && y >= 0 && y <= 1)) return;
    clearTimeout(timer);
    if (!strokes.length) start = inputTime(event);
    pointer = event.pointerId;
    canvas.setPointerCapture(pointer);
    const elapsed = strokes.length ? Math.max(strokes.at(-1).at(-1)[2], inputTime(event) - start) : 0;
    strokes.push([[x, y, Math.min(120000, elapsed)]]);
    total++;
  });
  on('pointermove', event => {
    if (event.pointerId !== pointer) return;
    const previous = total;
    for (const sample of event.getCoalescedEvents?.() || []) move(sample);
    move(event);
    if (total !== previous) display();
  });
  on('pointerup', event => {
    if (event.pointerId !== pointer) return;
    move(event);
    pointer = null;
    if (total >= 4096 || strokes.length >= 64 || (strokes.length === 1 && strokes[0].length === 1)) finish();
    else {
      display();
      const [x, y] = strokes[0][0];
      draft?.({at: start, x, y, strokes});
      timer = setTimeout(finish, 650);
    }
  });
  on('contextmenu', event => { event.preventDefault(); abort(); });
  on('pointercancel', abort);
  return {close, finish, get drawing() { return strokes.length > 0; }};
}

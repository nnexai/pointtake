'use strict';

// Coordinates stay in the picture's space. A circle can end exactly at its
// starting point, so classify by the entire path, never by the release alone.
function drawStrokes(canvas, strokes, {w, h, left, top}) {
  const ctx = canvas.getContext('2d');
  ctx.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.lineJoin = ctx.lineCap = 'round';
  for (const [width, color] of [[7, '#10191c'], [4, '#ffca28']]) {
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    for (const line of strokes) {
      ctx.beginPath();
      for (const [x, y] of line) ctx.lineTo(left + x * w, top + y * h);
      ctx.stroke();
    }
  }
}

function collectInk(canvas, box, submit, cancel, draft) {
  let strokes = [], start = 0, pointer = null, timer, rect;
  const controller = new AbortController();
  const on = (name, fn) => canvas.addEventListener(name, fn, {signal: controller.signal});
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
    if (strokes.reduce((n, p) => n + p.length, 0) >= 4096) return;
    const clamp = value => Math.max(0, Math.min(1, value));
    line.push([clamp(x), clamp(y), Math.min(120000, Math.max(line.at(-1)[2], Date.now() - start))]);
    display();
  };
  on('pointerdown', event => {
    if (!event.isTrusted || event.button !== 0 || pointer !== null) return;
    if (strokes.reduce((n, p) => n + p.length, 0) >= 4096) return finish();
    rect = box();
    const [x, y] = xy(event);
    if (!(x >= 0 && x <= 1 && y >= 0 && y <= 1)) return;
    clearTimeout(timer);
    if (!strokes.length) start = Date.now();
    pointer = event.pointerId;
    canvas.setPointerCapture(pointer);
    const elapsed = strokes.length ? Math.max(strokes.at(-1).at(-1)[2], Date.now() - start) : 0;
    strokes.push([[x, y, Math.min(120000, elapsed)]]);
  });
  on('pointermove', move);
  on('pointerup', event => {
    if (event.pointerId !== pointer) return;
    move(event);
    pointer = null;
    if (strokes.length >= 64 || (strokes.length === 1 && strokes[0].length === 1)) finish();
    else {
      const [x, y] = strokes[0][0];
      draft?.({at: start, x, y, strokes});
      timer = setTimeout(finish, 650);
    }
  });
  on('contextmenu', event => { event.preventDefault(); abort(); });
  on('pointercancel', abort);
  return {close, finish};
}

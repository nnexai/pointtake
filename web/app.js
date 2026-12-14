'use strict';

const $ = id => document.getElementById(id);
const video = $('video');
const library = $('library');
if (location.hash) {
  sessionStorage.token = location.hash.slice(1);
  history.replaceState(null, '', '/');
}
const base = '/' + sessionStorage.token + '/';
let takes = [], current, capture, saved, processing = false, busy = false;

async function api(path, body) {
  const res = await fetch(base + path, body === undefined ? {} : {method: 'POST', body});
  if (!res.ok) throw Object.assign(new Error('Local request failed'), {status: res.status});
  return res.json();
}

function error(text = '') {
  $('error').textContent = text;
  $('error').hidden = !text;
}

function lock(value) {
  busy = value;
  for (const id of ['record', 'library', 'recover', 'transcribe', 'export', 'engine', 'folder', 'original', 'openExport', 'trash', 'remove', 'undo', 'copyPath']) $(id).disabled = busy;
  library.disabled = busy || !takes.length;
}

function time(ms) {
  const seconds = Math.floor(ms / 1000);
  return [Math.floor(seconds / 60), seconds % 60].map(n => String(n).padStart(2, '0')).join(':')
    + '.' + String(Math.floor(ms / 100) % 10);
}

function jump(ms) {
  if (capture) return;
  video.pause();
  video.currentTime = ms / 1000;
}

function row(parent, ms, label) {
  const button = document.createElement('button');
  const stamp = document.createElement('span');
  stamp.className = 'time';
  stamp.textContent = time(ms);
  button.append(stamp, label);
  button.disabled = !current.ready;
  button.onclick = () => { if (!busy || processing) { cancelPlace(); jump(ms); } };
  parent.append(button);
  return button;
}

function listMarks() {
  $('marks').replaceChildren();
  $('heading').textContent = 'Marks' + (current ? ' · ' + current.marks.length : '');
  if (!current?.marks.length) {
    $('marks').textContent = current?.ready ? 'No marks in this recording.' :
      'Click a target in the live preview to mark it for export.';
    return;
  }
  current.marks.forEach((m, i) => {
    const pending = m.x === undefined;
    const button = row($('marks'), m.ms, (pending ? current.ready ? 'Place ' : 'Time ' : 'Mark ') + (i + 1));
    if (pending) button.onclick = () => place(i);
  });
}

// Object-fit contains the picture inside the video element, possibly with bars.
function picture() {
  const scale = Math.min(video.clientWidth / video.videoWidth, video.clientHeight / video.videoHeight);
  const w = video.videoWidth * scale, h = video.videoHeight * scale;
  return {w, h, left: (video.clientWidth - w) / 2, top: (video.clientHeight - h) / 2};
}

let lastPins;
function paint(ms) {
  $('clock').textContent = time(ms);
  const active = [];
  current.marks.forEach((m, i) => {
    if (ms + 1 >= m.ms && ms < m.ms + 1800) active.push(i);
  });
  const {w, h, left, top} = picture();
  const key = [w, h, left, top, ...active].join('/');
  if (lastPins === key) return;
  lastPins = key;
  $('overlay').replaceChildren();
  Array.from($('marks').children).forEach((el, i) => el.classList.toggle('active', active.includes(i)));
  for (const i of active) {
    const m = current.marks[i];
    if (m.x === undefined) continue;
    const pin = document.createElement('div');
    pin.className = 'pin';
    pin.style.left = (left + m.x * w) + 'px';
    pin.style.top = (top + m.y * h) + 'px';
    const label = document.createElement('b');
    label.textContent = i + 1;
    pin.append(label);
    $('overlay').append(pin);
  }
}

function tick() {
  if (capture?.recorder?.state === 'recording') {
    paint(performance.now() - capture.start);
    capture.analyser.getFloatTimeDomainData(capture.samples);
    $('meter').value = Math.max(...capture.samples) * 3;
  } else if (current?.ready && !video.hidden) {
    paint(video.currentTime * 1000);
  }
  if (capture?.recorder?.state === 'recording' || (!capture && !video.paused)) {
    requestAnimationFrame(tick);
  }
}

function refresh() {
  if (!capture && current?.ready && !video.hidden) paint(video.currentTime * 1000);
}
video.onplay = () => { if (!capture) tick(); };
video.onseeked = video.ontimeupdate = video.onresize = refresh;
new ResizeObserver(refresh).observe(video);

function reset(take) {
  cancelPlace();
  current = take;
  saved = null;
  video.pause();
  video.srcObject = null;
  video.removeAttribute('src');
  video.load();
  video.hidden = true;
  $('welcome').hidden = Boolean(take);
  $('overlay').replaceChildren();
  lastPins = undefined;
  $('clock').textContent = $('size').textContent = '';
  $('copyPath').textContent = 'Copy path';
  $('model').hidden = $('export').hidden = $('openExport').hidden = $('files').hidden = $('unfinished').hidden = true;
  $('recover').hidden = $('transcript').hidden = true;
  listMarks();
}

function title(t) {
  const state = t.active ? 'Recording' : !t.ready ? 'Interrupted' : t.exported ? 'Exported' : t.transcribed ? 'Transcribed' : '';
  const date = new Date(t.created).toLocaleString(undefined, {dateStyle: 'medium', timeStyle: 'medium'});
  return [date, t.marks.length + (t.marks.length === 1 ? ' mark' : ' marks'),
    (t.size / 1e6).toFixed(2) + ' MB', state, t.id.slice(0, 6)].filter(Boolean).join(' · ');
}

async function libraryView(id) {
  lock(true);
  try {
    takes = await api('takes');
    library.replaceChildren(new Option('Saved recordings · ' + takes.length, ''));
    library.firstChild.disabled = true;
    for (const t of takes) library.add(new Option(title(t), t.id));
    const take = takes.find(t => t.id === id) || takes[0];
    reset(take);
    library.title = take ? title(take) : 'Saved recordings';
    if (!take) {
      $('status').textContent = 'Ready';
      $('hint').textContent = 'Share only the window or tab you want to record.';
      return;
    }
    library.value = take.id;
    $('files').hidden = take.active;
    $('location').textContent = take.location + (take.ready ? '/take.webm' : '');
    $('original').hidden = !take.ready;
    $('size').textContent = (take.size / 1e6).toFixed(2) + ' MB';
    if (!take.ready) {
      $('status').textContent = take.active ? 'In use' : 'Interrupted';
      $('unfinished').hidden = false;
      $('unfinishedTitle').textContent = take.active ? 'Recording in another tab' : 'Recording interrupted';
      $('unfinishedHelp').textContent = take.active
        ? 'Stop and save there, then reload here. If the tab crashed, restart the local server after all recordings stop.'
        : 'Try recovering saved chunks, or move this recording to Trash.';
      $('recover').hidden = take.active;
      $('hint').textContent = take.active ? 'Recording protected' : 'The last few seconds may be missing.';
      return;
    }
    $('status').textContent = 'Replay';
    video.muted = false;
    video.controls = true;
    video.src = base + take.id + '/take.webm';
    video.hidden = false;
    const models = await api('engines');
    const select = $('engine');
    const previous = select.value;
    select.replaceChildren(...Object.entries(models.choices).map(([key, label]) => new Option(label, key)));
    select.value = models.choices[previous] ? previous : models.default;
    await loadSpeech(true);
  } catch {
    error('Cannot load the local library. Relaunch Pointtake.');
  } finally { lock(false); }
}

function enqueue(c, action, data) {
  c.pending = c.pending.then(async () => {
    if (!c.failed) await api(c.take.id + '/' + action, data);
  }).catch(() => {
    c.failed = true;
    stop(c);
  });
}

function addMark(c, ms, x, y, token) {
  const mark = {ms: Math.round(ms), x, y};
  c.take.marks.push(mark);
  enqueue(c, 'mark', JSON.stringify({...mark, token}));
  listMarks();
}

const shortcut = document.createElement('p');
shortcut.hidden = true;
$('marks').before(shortcut);
async function showBinding() {
  try {
    const keys = await api('binding');
    shortcut.hidden = !keys;
    shortcut.textContent = 'Optional shortcut · ' + keys;
    return Boolean(keys);
  } catch {
    shortcut.hidden = false;
    shortcut.textContent = 'Shortcut unavailable. Restart the Pointtake server after updates.';
    return false;
  }
}
window.addEventListener('focus', showBinding);
showBinding();

function markHint(c) {
  const advice = c.panel === false ? 'Floating Mark unavailable. Check your desktop setup.' :
    c.panel && c.mode === 'screen' ? 'Click Mark on the shared display, then click your target. Wait for Mark saved.' :
    c.panel ? 'Click Mark over the shared app. If asked, drag around ' +
      (c.tab ? 'the page without browser controls' : 'the entire shared picture') +
      ' so marks land accurately. Check the border, then click your target. Wait for Mark saved.' :
      'Starting floating Mark…';
  $('hint').textContent = advice + (c.monitor ? ' Display capture includes feedback.' : '') +
    (c.panel && !c.monitor && c.resized ? ' If the border is wrong, choose Redraw area.' : '') + ' Or click the preview.';
}

async function listen(c, idle) {
  const track = c.screen.getVideoTracks()[0];
  const scope = track.getSettings().displaySurface;
  c.tab = scope === 'browser';
  c.monitor = scope === 'monitor';
  const locate = ['window', 'monitor'].includes(scope) && await idle;
  if (!await showBinding() || c.stopping) return;
  const controller = c.pointer = new AbortController();
  const width = video.videoWidth, height = video.videoHeight;
  let size = [width, height];
  let bounds = Promise.resolve();
  const updateBounds = () => {
    bounds = bounds.then(() => {
      if (!c.stopping) return api(c.take.id + '/bounds', JSON.stringify(size));
    }).catch(() => {});
  };
  const resized = () => {
    if (video.videoWidth && video.videoHeight &&
        (video.videoWidth !== size[0] || video.videoHeight !== size[1])) {
      size = [video.videoWidth, video.videoHeight];
      if (c.panel) updateBounds();
      c.resized = true;
      if (c.mode) markHint(c);
    }
  };
  video.addEventListener('resize', resized);
  try {
    const response = await fetch(base + c.take.id + '/points', {
      method: 'POST', body: JSON.stringify({frame: [width, height], locate, tab: c.tab, monitor: c.monitor}),
      signal: controller.signal
    });
    if (!response.ok) return;
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = '';
    while (true) {
      const {value, done} = await reader.read();
      if (done || controller.signal.aborted) break;
      const lines = (buffer + value).split('\n');
      buffer = lines.pop();
      for (const line of lines) {
        const {ready, at, x, y, token, panel, aligned, stop: stopRequested} = JSON.parse(line);
        if (stopRequested) return stop(c);
        if (panel !== undefined) {
          c.panel = panel;
          if (panel && c.resized) updateBounds();
          if (panel) syncPanelTheme();
          markHint(c);
          continue;
        }
        if (ready) {
          c.mode = ready;
          markHint(c);
          continue;
        }
        const ms = at - c.epoch;
        if (track.readyState !== 'live' || c.stopping) continue;
        if (track.muted || ms < 0 || Math.abs(ms - (performance.now() - c.start)) > 1500) {
          error(track.muted ? 'Mark not saved. The shared picture is paused.' :
            'Mark not saved. The click arrived too late. Try again.');
          continue;
        }
        resized();
        const stale = aligned ? aligned[0] !== size[0] || aligned[1] !== size[1] : c.resized;
        if (stale || x === undefined) addMark(c, ms, undefined, undefined, token);
        else if (x >= 0 && x < 1 && y >= 0 && y < 1) addMark(c, ms, x, y, token);
      }
    }
  } catch {
    // The desktop control is optional. Losing it must never interrupt the recording.
  } finally {
    controller.abort();
    c.mode = null;
    video.removeEventListener('resize', resized);
    if (capture === c && !c.stopping) {
      $('hint').textContent = 'Desktop marking disconnected. Check for another recording or restart the server after saving. Click the preview.';
    }
  }
}

const engineName = {small: 'Whisper small', turbo: 'Whisper Turbo', parakeet: 'Parakeet v3'};

async function loadSpeech(opening = false) {
  saved = await api(current.id + '/transcript');
  const {speech, latest, unreadable} = saved;
  current.exported = Boolean(latest);
  current.transcribed = Boolean(speech);
  library.selectedOptions[0].text = library.title = title(current);
  $('model').hidden = false;
  $('openExport').hidden = !latest;
  $('exportLabel').textContent = latest && latest !== 'export' ? 'Open latest · ' + latest : 'Open export folder';
  $('transcribe').textContent = speech || unreadable ? 'Retranscribe' : 'Transcribe';
  $('viewText').hidden = $('transcript').hidden = !speech;
  $('speech').replaceChildren();
  $('saved').textContent = unreadable ? 'Cannot read saved speech. Retranscribe to save a new copy.' : '';
  if (speech) {
    const {segments, engine, requested_engine: requested} = speech;
    if (opening && Array.from($('engine').options).some(o => o.value === engine)) {
      $('engine').value = engine;
    }
    const fallback = requested && engine && requested !== engine;
    $('saved').textContent = (fallback ? engineName[requested] + ' failed. Fallback saved' : 'Saved') +
      (engineName[engine] ? ' · ' + engineName[engine] : ' · model unknown');
    for (const s of segments) row($('speech'), s.start_ms, s.text);
    if (!segments.length) $('speech').textContent = 'No speech detected.';
    $('copyText').hidden = !segments.length;
    $('copyText').textContent = 'Copy text';
  }
  reviewHint();
}

$('viewText').onclick = () => {
  $('textTitle').focus();
  $('transcript').scrollIntoView({block: 'nearest'});
};

$('copyText').onclick = async () => {
  const speech = saved.speech;
  try {
    await navigator.clipboard.writeText(speech.segments.map(s =>
      time(s.start_ms) + '  ' + s.text).join('\n'));
    if (speech === saved?.speech) $('copyText').textContent = 'Copied';
  } catch {
    error('Could not copy the transcript. Allow clipboard access and try again.');
  }
};

$('engine').onchange = () => {
  if (!placing) reviewHint();
};

function reviewHint() {
  const pending = current.marks.some(m => m.x === undefined);
  const model = engineName[saved?.speech?.engine];
  const selected = engineName[$('engine').value];
  $('export').hidden = Boolean(saved?.unreadable && !pending);
  $('export').textContent = pending ? 'Resolve saved times' : current.exported ? 'Export again' : 'Export locally';
  $('hint').textContent = pending ? 'Choose Place and click the paused picture, or skip a stray time before export.' :
    saved?.unreadable ? 'Retranscribe before exporting.' :
    model && selected !== model ? 'Export uses ' + model + ' text. Retranscribe to use ' + selected + '.' :
    current.exported && saved?.export_current === false ? 'New transcript saved. Export again to include it in a new folder.' :
    current.exported ? 'The latest export includes this transcript. Export again creates a new folder.' :
    saved?.speech ? 'Export uses saved text and fresh frames.' :
    'Export includes local transcription and frames.';
}

let placing = null;
const skip = document.createElement('button');
skip.hidden = true;
skip.textContent = 'Skip this time';
$('export').before(skip);
skip.onclick = () => savePosition();

async function savePosition(x, y) {
  if (busy || !placing || placing.take !== current || capture) return;
  const {take, index} = placing;
  const ms = take.marks[index].ms;
  lock(true);
  error();
  try {
    const updated = await api(take.id + (x === undefined ? '/skip' : '/place'),
      JSON.stringify({index, ms, x, y}));
    if (current !== take) return;
    current = updated;
    library.selectedOptions[0].text = library.title = title(updated);
    if (placing) cancelPlace();
    else reviewHint();
    listMarks();
    lastPins = undefined;
    refresh();
  } catch {
    error('Mark not updated. Reload the recording and try again.');
  } finally { lock(false); }
}

function cancelPlace() {
  if (placing === null) return;
  placing = null;
  skip.hidden = true;
  video.controls = true;
  $('stage').classList.remove('live');
  reviewHint();
}

function place(index) {
  if (busy || capture) return;
  const cancel = placing?.index === index;
  cancelPlace();
  if (cancel) return;
  placing = {take: current, index};
  skip.hidden = false;
  video.controls = false;
  jump(current.marks[index].ms);
  $('stage').classList.add('live');
  $('hint').textContent = 'Click the picture to place mark ' + (index + 1) + '. Press Escape to cancel.';
}

window.addEventListener('keydown', e => { if (e.key === 'Escape') cancelPlace(); });
video.onclick = async event => {
  const c = capture;
  const {w, h, left, top} = picture();
  const x = (event.offsetX - left) / w, y = (event.offsetY - top) / h;
  if (!(x >= 0 && x <= 1 && y >= 0 && y <= 1)) return;
  if (c?.recorder?.state === 'recording') {
    addMark(c, performance.now() - c.start, x, y);
  } else if (placing !== null && !busy && video.paused && !video.seeking && video.readyState >= 2) {
    const ms = current.marks[placing.index].ms;
    if (Math.abs(video.currentTime - Math.min(ms / 1000, video.duration)) > .005) {
      error('Frame changed. Cancel and select Place again.');
      return;
    }
    await savePosition(x, y);
  }
};

async function offerMove(c) {
  if (!matchMedia('(display-mode: standalone)').matches ||
      !await api('workspace').catch(() => false) || c.stopping) return;
  const button = $('aside'), help = $('asideHelp');
  button.hidden = help.hidden = false;
  button.disabled = false;
  help.textContent = 'Return via niri overview → Pointtake → Stop & save.';
  button.onclick = async () => {
    if (c.stopping) return;
    button.disabled = true;
    const title = document.title;
    const marker = crypto.randomUUID().replaceAll('-', '');
    document.title = 'Pointtake ' + marker;
    try {
      const message = await api(c.take.id + '/aside', c.take.owner + '/' + marker);
      if (!c.stopping) {
        help.textContent = message || 'Recorder moved. Stop & save here when done.';
        button.hidden = !message;
      }
    } catch {
      if (!c.stopping) help.textContent = 'Move unavailable. Keep recording here.';
    } finally {
      document.title = title;
      button.disabled = false;
    }
  };
}

function release(c) {
  $('aside').hidden = $('asideHelp').hidden = true;
  $('aside').onclick = null;
  c.pointer?.abort();
  for (const stream of [c.screen, c.mic]) stream?.getTracks().forEach(t => t.stop());
  c.context?.close();
  $('stage').classList.remove('live');
  $('meter').hidden = $('stop').hidden = true;
  $('record').hidden = false;
}

function stop(c) {
  if (c !== capture || c.stopping) return;
  c.stopping = true;
  $('status').textContent = 'Saving…';
  if (c.recorder?.state === 'recording') c.recorder.stop();
  release(c);
}

async function finish(c) {
  stop(c);
  await c.pending;
  try {
    await api(c.take.id + (c.failed ? '/release' : '/finish'), c.take.owner);
    if (c.failed) throw new Error();
  } catch {
    error('Save interrupted. Check free space and try recovering the saved chunks.');
  }
  capture = null;
  await libraryView(c.take.id);
}

async function record() {
  lock(true);
  error();
  $('notice').hidden = true;
  cancelPlace();
  video.pause();
  const c = capture = {pending: Promise.resolve()};
  const previous = current?.id;
  try {
    $('status').textContent = 'Choose a window or tab…';
    const idle = api('shortcut').catch(() => false);
    c.screen = await navigator.mediaDevices.getDisplayMedia({
      video: {frameRate: {ideal: 15, max: 15}, width: {max: 1920}, height: {max: 1080}},
      audio: false, selfBrowserSurface: 'exclude', surfaceSwitching: 'exclude'
    });
    const [screen] = c.screen.getVideoTracks();
    screen.onended = () => stop(c);
    c.mic = await navigator.mediaDevices.getUserMedia({audio: {
      channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true
    }});
    const [mic] = c.mic.getAudioTracks();
    mic.onended = () => stop(c);
    if (c.stopping) throw new Error();
    c.context = new AudioContext();
    c.analyser = c.context.createAnalyser();
    c.samples = new Float32Array(c.analyser.fftSize);
    c.context.createMediaStreamSource(c.mic).connect(c.analyser);
    reset(null);
    $('welcome').hidden = true;
    video.muted = true;
    video.controls = false;
    video.hidden = false;
    video.srcObject = c.screen;
    await video.play();
    const mimeType = ['vp9', 'vp8'].map(v => 'video/webm;codecs=' + v + ',opus')
      .find(type => MediaRecorder.isTypeSupported(type));
    if (!mimeType || c.stopping) throw new Error();
    const recorder = c.recorder = new MediaRecorder(new MediaStream([screen, mic]), {
      mimeType, videoBitsPerSecond: 1100000, audioBitsPerSecond: 48000
    });
    c.take = await api('new', 'record');
    if (c.stopping) throw new Error();
    current = c.take;
    listMarks();
    recorder.ondataavailable = e => { if (e.data.size) enqueue(c, 'chunk', e.data); };
    recorder.onstop = () => finish(c);
    recorder.onerror = () => { error('Capture ended unexpectedly. Check the saved recording.'); stop(c); };
    c.epoch = Date.now();
    c.start = performance.now();
    recorder.start(1000);
    tick();
    $('stage').classList.add('live');
    $('record').hidden = true;
    $('stop').hidden = $('meter').hidden = false;
    $('status').textContent = 'Recording · Mic';
    offerMove(c);
    $('hint').textContent = 'Click the picture to mark what you mean.';
    listen(c, idle);
  } catch {
    release(c);
    if (c.take) await api(c.take.id + '/release', c.take.owner).catch(() => {});
    capture = null;
    await libraryView(previous);
    error('Recording did not start. Use Chrome, choose a source and allow microphone access.');
  }
}

$('record').onclick = record;
$('stop').onclick = () => stop(capture);
library.onchange = () => { error(); libraryView(library.value); };
for (const [id, action] of [['folder', 'folder'], ['original', 'original'], ['openExport', 'open-export']]) {
  $(id).onclick = async () => {
    error();
    lock(true);
    try {
      await api(current.id + '/' + action, '');
    } catch {
      error('Could not open ' + (id === 'original' ? 'take.webm' : id === 'folder' ? 'the recording folder' : 'the export folder') +
        '. Check the location below and your default apps.');
    } finally { lock(false); }
  };
}

$('copyPath').onclick = async () => {
  const take = current;
  try {
    await navigator.clipboard.writeText($('location').textContent);
    if (current === take) $('copyPath').textContent = 'Copied';
  } catch {
    error('Could not copy automatically. Select the location to copy it manually.');
  }
};

$('remove').onclick = () => {
  video.pause();
  $('selection').textContent = title(current);
  $('confirm').showModal();
};
$('cancel').onclick = () => $('confirm').close();
$('move').onclick = () => {
  $('confirm').close();
  move(current.id, 'trash');
};

async function move(id, action) {
  if (busy) return;
  lock(true);
  error();
  $('notice').hidden = true;
  try {
    await api(id + '/' + action, '');
    const removed = action === 'trash';
    $('message').textContent = removed ? 'Recording moved to Trash.' : 'Recording restored.';
    $('undo').hidden = !removed;
    $('undo').onclick = () => move(id, 'restore');
    $('notice').hidden = false;
    await libraryView(removed ? null : id);
    $(removed ? 'undo' : 'library').focus();
  } catch (e) {
    error(e.status === 409 ? 'Recording in use or destination already exists. Check both folders before retrying.' :
      e.status === 404 ? 'Recording no longer there. Check the library and Trash.' :
      'Could not move the recording. Check folder permissions and available space.');
    await libraryView(current?.id);
  }
}

$('trash').onclick = async () => {
  video.pause();
  const select = $('removed');
  $('binLabel').hidden = $('restore').hidden = true;
  $('binStatus').textContent = 'Loading…';
  $('bin').showModal();
  lock(true);
  try {
    const rows = await api('trash');
    select.replaceChildren(...rows.map(t => new Option(title(t), t.id)));
    $('binLabel').hidden = $('restore').hidden = !rows.length;
    $('binStatus').textContent = rows.length ? '' : 'Trash is empty.';
    if (rows.length && $('bin').open) select.focus();
  } catch {
    $('binStatus').textContent = 'Cannot read Trash. Check that the Trash folder is private and accessible.';
  } finally { lock(false); }
};
$('closeBin').onclick = () => $('bin').close();
$('restore').onclick = () => {
  $('bin').close();
  move($('removed').value, 'restore');
};

$('recover').onclick = async () => {
  error();
  lock(true);
  $('status').textContent = 'Recovering…';
  try {
    await api(current.id + '/finish', '');
  } catch {
    error('Cannot recover this recording. It may be too short or missing media.');
  }
  await libraryView(current.id);
};

async function processMedia(action) {
  if (busy || !saved) return;
  cancelPlace();
  const exporting = action === 'export';
  const first = current.marks.findIndex(m => m.x === undefined);
  if (exporting && first >= 0) return place(first);
  error();
  processing = true;
  lock(true);
  const started = performance.now();
  const label = exporting ? saved.speech ? 'Exporting' : 'Transcribing and exporting' : 'Transcribing locally';
  const progress = () => {
    $('status').textContent = label + ' · ' + Math.floor((performance.now() - started) / 1000) + ' s';
  };
  progress();
  const timer = setInterval(progress, 1000);
  let failure;
  try {
    current = await api(current.id + '/' + action, JSON.stringify({
      engine: $('engine').value, revision: saved.revision
    }));
    listMarks();
    lastPins = undefined;
    refresh();
  } catch (e) {
    failure = e;
  }
  // An export can fail after recognition succeeded. Refresh without resetting playback.
  try {
    await loadSpeech();
    if (!failure && exporting) {
      $('hint').textContent = 'Saved in ' + saved.latest + '/. Find all exports in the recording folder.';
    } else if (failure) {
      error(failure.status === 409 ? 'Another job is running. Wait for it to finish, then reload.' :
        failure.status === 412 ? 'Another tab saved changes. Review the updated result before trying again.' :
        exporting ? 'Export failed. Check FFmpeg, models and free space, then retry export.' :
        'Transcription failed or returned no usable speech. Check FFmpeg and free space, or try another model.');
    }
  } catch {
    error('Cannot refresh saved speech. Reload the recording before trying again.');
  } finally {
    clearInterval(timer);
    processing = false;
    $('status').textContent = 'Replay';
    lock(false);
  }
}
$('transcribe').onclick = () => processMedia('transcribe');
$('export').onclick = () => processMedia('export');
window.onbeforeunload = e => { if (capture) e.preventDefault(); };
window.addEventListener('pagehide', () => { if (capture) stop(capture); });
libraryView();

// On Linux the portal can change independently of Chrome's media query.
const darkMode = matchMedia('(prefers-color-scheme: dark)');
function syncPanelTheme() {
  const c = capture;
  if (!c?.panel || c.stopping) return;
  const theme = document.documentElement.style.colorScheme || (darkMode.matches ? 'dark' : 'light');
  if (theme === c.panelTheme) return;
  c.panelTheme = theme;
  api(c.take.id + '/panel-theme', theme).catch(() => { c.panelTheme = null; });
}
darkMode.addEventListener('change', syncPanelTheme);
async function syncTheme() {
  const theme = await api('theme').catch(() => null);
  document.documentElement.style.colorScheme = theme || '';
  syncPanelTheme();
  setTimeout(syncTheme, 5000);
}
syncTheme();

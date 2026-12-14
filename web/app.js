'use strict';

const $ = id => document.getElementById(id);
const video = $('video');
const library = $('library');
const sourceButtons = document.querySelectorAll('#sources button');
const surfaceNames = {browser: 'Web page', window: 'App window', monitor: 'Entire screen'};
const standalone = matchMedia('(display-mode: standalone)').matches;
const appLaunch = Boolean(location.hash) && standalone;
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
  for (const button of sourceButtons) button.disabled = busy;
  for (const id of ['newTake', 'park', 'whole', 'skip', 'recover', 'transcribe', 'export', 'engine', 'folder',
    'original', 'openExport', 'trash', 'remove', 'undo', 'copyPath']) $(id).disabled = busy;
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

function countMarks(take) {
  return take.marks.length + (take.marks.length === 1 ? ' mark' : ' marks');
}

function needsPlacement(mark) {
  return mark.x === undefined && mark.kind !== 'frame';
}

function listMarks() {
  $('marks').replaceChildren();
  $('heading').textContent = 'Marks' + (current ? ' · ' + current.marks.length : '');
  if (!current?.marks.length) {
    $('marks').textContent = capture ? 'Use Save time to flag a moment and place its mark in replay.' :
      'No marks in this recording.';
    return;
  }
  current.marks.forEach((m, i) => {
    const pending = needsPlacement(m);
    const label = pending ? (current.ready ? 'Place' : 'Time') : m.kind === 'frame' ? 'Frame' : 'Mark';
    const button = row($('marks'), m.ms, label + ' ' + (i + 1));
    if (pending) button.onclick = () => place(i);
  });
}

// Object-fit contains the picture inside the video element, possibly with bars.
function picture(player) {
  const scale = Math.min(player.clientWidth / player.videoWidth, player.clientHeight / player.videoHeight);
  const w = player.videoWidth * scale, h = player.videoHeight * scale;
  return {w, h, left: (player.clientWidth - w) / 2, top: (player.clientHeight - h) / 2};
}

let lastPins;
function paint(ms) {
  $('clock').textContent = time(ms);
  lastPins = paintPins(video, $('overlay'), ms, lastPins);
}

function paintPins(player, overlay, ms, previous) {
  const active = [];
  current.marks.forEach((m, i) => {
    if (ms + 1 >= m.ms && ms < m.ms + 1800) active.push(i);
  });
  const {w, h, left, top} = picture(player);
  const key = [w, h, left, top, ...active].join('/');
  if (previous === key) return key;
  overlay.replaceChildren();
  if (player === video) {
    Array.from($('marks').children).forEach((el, i) => el.classList.toggle('active', active.includes(i)));
  }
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
    overlay.append(pin);
  }
  return key;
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

function showTake(take, live = false) {
  current = take;
  $('welcome').hidden = Boolean(take);
  $('workspace').hidden = $('session').hidden = !take;
  $('newTake').hidden = !take || live;
  $('surface').textContent = surfaceNames[take?.surface] || '';
  library.hidden = $('trash').hidden = live;
  $('liveTools').hidden = $('togglePreview').hidden = $('meter').hidden = !live;
  $('aside').hidden = !live || $('parkOption').hidden;
  $('asideHelp').hidden = $('shortcut').hidden = true;
  listMarks();
}

function reset(take) {
  cancelPlace();
  saved = null;
  video.pause();
  video.srcObject = null;
  video.removeAttribute('src');
  video.load();
  video.hidden = true;
  showTake(take);
  $('files').open = false;
  $('hint').textContent = '';
  $('overlay').replaceChildren();
  lastPins = undefined;
  $('clock').textContent = $('size').textContent = '';
  $('copyPath').textContent = 'Copy path';
  $('model').hidden = $('export').hidden = $('openExport').hidden = $('files').hidden = $('unfinished').hidden = true;
  $('recover').hidden = $('transcript').hidden = true;
}

function title(t) {
  const state = t.active ? 'Recording' : !t.ready ? 'Interrupted' : t.exported ? 'Exported' : t.transcribed ? 'Transcribed' : '';
  const date = new Date(t.created).toLocaleString(undefined, {dateStyle: 'medium', timeStyle: 'medium'});
  return [date, surfaceNames[t.surface], countMarks(t),
    (t.size / 1e6).toFixed(2) + ' MB', state, t.id.slice(0, 6)].filter(Boolean).join(' · ');
}

// Chrome app windows can resize without changing the user's normal browser.
// Leave niri in charge of tile sizes and respect manual resizing before replay.
const compact = {width: 600, height: Math.min(screen.availHeight, 535)};
const expanded = {width: Math.min(screen.availWidth, 1140), height: Math.min(screen.availHeight, 820)};
let autoExpanded = false;
async function setupWindow() {
  if (!standalone) return;
  if (await api('workspace')) {
    $('parkOption').hidden = false;
  } else if (appLaunch && outerWidth > compact.width) {
    // Wayland can restore Chrome's initial bounds during startup. Retry only
    // at those exact bounds, leaving manual resizes and open takes alone.
    const width = outerWidth, height = outerHeight;
    const shrink = () => {
      if (!capture && !current && outerWidth === width && outerHeight === height) {
        window.resizeTo(compact.width, compact.height);
      }
    };
    shrink();
    setTimeout(shrink, 250);
  }
}

function fitWindow(replay) {
  if (!appLaunch || !$('parkOption').hidden || screen.availWidth < 960) return;
  if (replay && outerWidth === compact.width && outerHeight === compact.height) {
    window.resizeTo(expanded.width, expanded.height);
    autoExpanded = true;
  } else if (!replay && autoExpanded) {
    if (outerWidth === expanded.width && outerHeight === expanded.height) {
      window.resizeTo(compact.width, compact.height);
    }
    autoExpanded = false;
  }
}

async function libraryView(id) {
  lock(true);
  try {
    takes = await api('takes');
    library.replaceChildren(new Option('Saved recordings · ' + takes.length, ''));
    library.firstChild.disabled = true;
    for (const t of takes) library.add(new Option(title(t), t.id));
    // Opening the app should never show the previous recording unprompted.
    const take = takes.find(t => t.id === id);
    reset(take);
    library.title = take ? title(take) : 'Saved recordings';
    library.value = take?.id || '';
    if (!take) {
      fitWindow(false);
      $('status').textContent = 'Ready';
      $('prepare').textContent = 'Choose what to share, then allow your microphone.';
      return;
    }
    $('files').hidden = take.active;
    $('location').textContent = take.location + (take.ready ? '/take.webm' : '');
    $('original').hidden = !take.ready;
    $('size').textContent = (take.size / 1e6).toFixed(2) + ' MB';
    if (!take.ready) {
      $('status').textContent = take.active ? 'In use' : 'Interrupted';
      $('unfinished').hidden = false;
      $('unfinishedTitle').textContent = take.active ? 'Recording in another window' : 'Recording interrupted';
      $('unfinishedHelp').textContent = take.active
        ? 'Stop and save there, then reload here. If the window crashed, restart the local server after all recordings stop.'
        : 'Try recovering saved chunks, or move this recording to Trash.';
      $('recover').hidden = take.active;
      $('hint').textContent = take.active ? 'Recording protected' : 'The last few seconds may be missing.';
      return;
    }
    fitWindow(true);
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
  const pending = current.marks.some(needsPlacement);
  const model = engineName[saved?.speech?.engine];
  const selected = engineName[$('engine').value];
  $('export').hidden = Boolean(saved?.unreadable && !pending);
  $('export').textContent = pending ? 'Resolve saved times' : current.exported ? 'Export again' : 'Export locally';
  $('hint').textContent = pending ? 'Resolve saved times by marking a target, keeping the whole frame or skipping the time.' :
    saved?.unreadable ? 'Retranscribe before exporting.' :
    model && selected !== model ? 'Export uses ' + model + ' text. Retranscribe to use ' + selected + '.' :
    current.exported && saved?.export_current === false ? 'New transcript saved. Export again to include it in a new folder.' :
    current.exported ? 'The latest export includes this transcript. Export again creates a new folder.' :
    saved?.speech ? 'Export uses saved text and fresh frames.' :
    'Export includes local transcription and frames.';
}

let placing = null;
$('skip').onclick = () => resolveTime('skip');
$('whole').onclick = () => resolveTime('frame');

async function resolveTime(action, x, y) {
  if (busy || !placing || placing.take !== current || capture) return;
  const {take, index, sequential} = placing;
  const ms = take.marks[index].ms;
  let next = -1;
  lock(true);
  error();
  try {
    const updated = await api(take.id + '/' + action, JSON.stringify({index, ms, x, y}));
    if (current !== take) return;
    current = updated;
    library.selectedOptions[0].text = library.title = title(updated);
    if (placing && sequential) next = updated.marks.findIndex(needsPlacement);
    if (placing) cancelPlace();
    else reviewHint();
    listMarks();
    lastPins = undefined;
    refresh();
  } catch {
    error('Mark not updated. Reload the recording and try again.');
  } finally { lock(false); }
  if (next >= 0) place(next, true);
}

function cancelPlace() {
  if (placing === null) return;
  placing = null;
  $('whole').hidden = $('skip').hidden = true;
  video.controls = true;
  $('stage').classList.remove('live');
  reviewHint();
}

function place(index, sequential = false) {
  if (busy || capture) return;
  const cancel = placing?.index === index;
  cancelPlace();
  if (cancel) return;
  placing = {take: current, index, sequential};
  $('whole').hidden = $('skip').hidden = false;
  $('export').hidden = true;
  video.controls = false;
  jump(current.marks[index].ms);
  $('stage').classList.add('live');
  $('hint').textContent = 'Click the picture to place mark ' + (index + 1) + '. Press Escape to cancel.';
}

window.addEventListener('keydown', e => { if (e.key === 'Escape') cancelPlace(); });
video.onclick = async event => {
  const c = capture;
  const {w, h, left, top} = picture(event.currentTarget);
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
    await resolveTime('place', x, y);
  }
};

$('newTake').onclick = async () => {
  error();
  await libraryView();
  $('record').focus();
};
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
  const first = current.marks.findIndex(needsPlacement);
  if (exporting && first >= 0) return place(first, true);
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
        failure.status === 412 ? 'Another window saved changes. Review the updated result before trying again.' :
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

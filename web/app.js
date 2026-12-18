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
let takes = [], current, capture, saved, selectedMark, processing = false, busy = false;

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
  for (const id of ['newTake', 'desktop', 'park', 'addMark', 'recover', 'transcribe', 'export', 'engine', 'folder',
    'original', 'openExport', 'trash', 'remove', 'undo', 'copyPath', 'agent', 'copyMoment']) $(id).disabled = busy;
  for (const row of document.querySelectorAll('#marks button, #speech button')) {
    row.disabled = !current?.ready || (busy && !processing);
  }
  library.disabled = busy || !takes.length;
}

function time(ms, precision = 1) {
  const seconds = Math.floor(ms / 1000);
  return [Math.floor(seconds / 60), seconds % 60].map(n => String(n).padStart(2, '0')).join(':')
    + '.' + String(Math.floor(ms) % 1000).padStart(3, '0').slice(0, precision);
}

function jump(ms, mark) {
  if (capture) return;
  endInk();
  video.pause();
  selectedMark = mark;
  if (mark?.x !== undefined) showAnnotations();
  video.currentTime = seekTime(ms) / 1000;
}

function row(parent, ms, label) {
  const button = document.createElement('button');
  const stamp = document.createElement('span');
  stamp.className = 'time';
  stamp.textContent = time(ms);
  button.append(stamp, label);
  button.disabled = !current.ready || (busy && !processing);
  button.onclick = () => jump(ms);
  parent.append(button);
  return button;
}

function countMarks(take) {
  const count = take.mark_count ?? take.marks.length;
  return count + (count === 1 ? ' mark' : ' marks');
}

function listMarks() {
  $('marks').replaceChildren();
  if ($('changes').hidden) marksHeading();
  if (!current?.marks.length) {
    $('marks').textContent = capture ? 'Your marks will appear here.' :
      'No marks. Explore the full video using the timeline.';
    return;
  }
  current.marks.forEach((m, i) => {
    const label = m.x === undefined ? 'Frame' : m.strokes ? 'Drawing' : 'Mark';
    const button = row($('marks'), m.ms, label + ' ' + (i + 1));
    button.onclick = () => {
      jump(m.ms, m);
      reveal($('speech').children[button.dataset.segment], true);
    };
  });
}

function marksHeading() {
  $('heading').textContent = 'Marks' + (current ? ' · ' + current.marks.length : '');
}

// Keep playback in view while following a long take. Scrolling either list
// directly should never move the other list or the surrounding page.
function reveal(button, force = false) {
  if (!button || button.hidden) return;
  const list = button.parentElement;
  if (!force && (list.matches(':hover') || list.matches(':focus-within'))) return;
  const rect = button.getBoundingClientRect(), box = list.getBoundingClientRect();
  if (rect.top < box.top || rect.bottom > box.bottom) {
    list.scrollTop += rect.top - box.top - Math.max(0, (box.height - rect.height) / 2);
  }
}

function speechRows(segments) {
  const marks = $('marks').children;
  for (const mark of marks) {
    mark.querySelector('.excerpt')?.remove();
    delete mark.dataset.segment;
    mark.removeAttribute('title');
  }
  segments.forEach((segment, i) => {
    const button = row($('speech'), segment.start_ms, segment.text);
    if (!segment.marks.length) return;
    button.firstChild.textContent += ' · ' + segment.marks.map(id => '#' + id).join(' ');
    for (const id of segment.marks) {
      const mark = marks[id - 1];
      if (!mark) continue;
      if (mark.dataset.segment !== undefined) {
        // Keep the jump at the first phrase of a multi-sentence drawing.
        mark.title += ' ' + segment.text;
        mark.querySelector('.excerpt').textContent = mark.title;
        continue;
      }
      const excerpt = document.createElement('span');
      excerpt.className = 'excerpt';
      excerpt.textContent = mark.title = segment.text;
      mark.dataset.segment = i;
      mark.append(excerpt);
    }
  });
}

// Object-fit contains the picture inside the video element, possibly with bars.
function picture(player) {
  const still = $('still');
  const width = still.hidden ? player.videoWidth : still.naturalWidth;
  const height = still.hidden ? player.videoHeight : still.naturalHeight;
  const scale = Math.min(player.clientWidth / width, player.clientHeight / height);
  const w = width * scale, h = height * scale;
  return {w, h, left: (player.clientWidth - w) / 2, top: (player.clientHeight - h) / 2};
}

let lastPins;
function paint(ms) {
  $('clock').textContent = time(ms);
  lastPins = paintPins(video, $('overlay'), ms, lastPins);
  if (!capture && current?.ready) updateReview(ms);
}

function paintPins(player, overlay, ms, previous) {
  const active = [];
  current.marks.forEach((m, i) => {
    if (selectedMark && selectedMark !== m) return;
    if (ms + 1 >= m.ms && ms < (m.until_ms ?? Infinity) &&
        ms < m.ms + 1800 + (m.strokes?.at(-1).at(-1)[2] || 0)) active.push(i);
  });
  const {w, h, left, top} = picture(player);
  const key = [w, h, left, top, devicePixelRatio, ...active].join('/');
  for (const canvas of overlay.querySelectorAll('.drawing')) {
    const m = current.marks[canvas.dataset.index];
    if (m?.strokes) paintDrawing(canvas, m, ms, {w, h, left, top});
  }
  if (previous === key) return key;
  overlay.replaceChildren();
  if (player === video) {
    Array.from($('marks').children).forEach((el, i) => el.classList.toggle('active', active.includes(i)));
    if (active.length) reveal($('marks').children[active.at(-1)]);
  }
  for (const i of active) {
    const m = current.marks[i];
    if (m.x === undefined) continue;
    if (m.strokes) {
      const canvas = document.createElement('canvas');
      canvas.className = 'drawing';
      canvas.dataset.index = i;
      canvas.width = player.clientWidth * devicePixelRatio;
      canvas.height = player.clientHeight * devicePixelRatio;
      overlay.append(canvas);
      paintDrawing(canvas, m, ms, {w, h, left, top});
      continue;
    }
    const pin = document.createElement('div');
    pin.className = 'pin';
    pin.style.left = (left + m.x * w) + 'px';
    pin.style.top = (top + m.y * h) + 'px';
    const label = document.createElement('b');
    label.textContent = i + 1;
    // Keep the number visible at the edges without moving the target.
    if (left + (1 - m.x) * w < 62) label.classList.add('insetLeft');
    if (top + m.y * h < 36) label.classList.add('below');
    pin.append(label);
    overlay.append(pin);
  }
  return key;
}

function paintDrawing(canvas, mark, ms, box) {
  const duration = mark.strokes.at(-1).at(-1)[2];
  const elapsed = video.paused ? duration : Math.min(duration, Math.round(ms - mark.ms));
  if (canvas.dataset.elapsed === String(elapsed)) return;
  canvas.dataset.elapsed = elapsed;
  drawStrokes(canvas, mark.strokes, box, elapsed);
}

function tick() {
  if (capture?.recorder?.state === 'recording') {
    $('clock').textContent = time(performance.now() - capture.start);
    capture.analyser.getFloatTimeDomainData(capture.samples);
    const level = Math.max(Math.max(...capture.samples), -Math.min(...capture.samples)) * 3;
    $('meter').value = level;
    if (level >= .005) capture.lastSound = performance.now();
    $('quiet').hidden = performance.now() - (capture.lastSound || capture.start) < 8000;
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
  $('liveTools').hidden = $('meter').hidden = !live;
  $('aside').hidden = !live || $('parkOption').hidden;
  $('asideHelp').hidden = $('shortcut').hidden = true;
  listMarks();
}

function reset(take) {
  endInk();
  resetReview();
  saved = selectedMark = null;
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
  $('agent').hidden = $('handoff').hidden = true;
  $('search').value = '';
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

function populateLibrary(rows, take) {
  takes = rows;
  library.replaceChildren(new Option('Saved recordings · ' + rows.length, ''));
  library.firstChild.disabled = true;
  for (const t of rows) library.add(new Option(title(t), t.id));
  library.title = take ? title(take) : 'Saved recordings';
  library.value = take?.id || '';
  library.disabled = busy || !rows.length;
}

// A launcher or terminal can record while the library stays open. Refresh
// the chooser on return without touching playback, search or unsaved ink.
async function refreshChoices() {
  if (busy || capture || document.hidden) return;
  const previous = takes;
  const rows = await api('choices').catch(() => null);
  if (!rows || previous !== takes || busy || capture || document.hidden) return;
  const active = rows.find(t => t.id === current?.id);
  if (current && !active) return; // A separate window may have moved this take.
  if (current?.active && !active.active) return libraryView(current.id);
  populateLibrary(rows, active);
}
window.addEventListener('focus', refreshChoices);

async function libraryView(id) {
  lock(true);
  try {
    const rows = await api(id ? 'choices/' + id : 'choices');
    // Opening the app should never show the previous recording unprompted.
    const take = rows.find(t => t.id === id);
    reset(take);
    populateLibrary(rows, take);
    if (!take) {
      fitWindow(false);
      $('status').textContent = 'Ready';
      $('prepare').textContent = 'Choose what to share, then allow your microphone.';
      return;
    }
    $('files').hidden = take.active;
    $('location').textContent = take.location + (take.ready ? '/' + take.video : '');
    $('original').hidden = !take.ready;
    $('original').lastChild.textContent = 'Open ' + take.video;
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
    video.controls = false;
    video.src = base + take.id + '/' + take.video;
    video.hidden = false;
    const models = await api('engines');
    const select = $('engine');
    const previous = select.value;
    select.replaceChildren(...Object.entries(models.choices).map(([key, label]) => new Option(label, key)));
    select.value = models.choices[previous] ? previous : models.default;
    await Promise.all([loadSpeech(true), openReview(take)]);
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
  $('agent').hidden = Boolean(unreadable);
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
    speechRows(segments);
    if (!segments.length) $('speech').textContent = 'No speech detected.';
    $('search').hidden = !segments.length;
    filterSpeech();
    highlightSpeech(video.currentTime * 1000, true);
    $('copyText').hidden = !segments.length;
    $('copyText').textContent = 'Copy text';
  }
  reviewHint();
}

function filterSpeech() {
  const words = $('search').value.toLocaleLowerCase().trim().split(/\s+/).filter(Boolean);
  let matches = 0;
  for (const [i, button] of Array.from($('speech').children).entries()) {
    const text = saved.speech.segments[i].text.toLocaleLowerCase();
    button.hidden = !words.every(word => text.includes(word));
    if (!button.hidden) matches++;
  }
  $('matches').hidden = !words.length;
  $('matches').textContent = matches + (matches === 1 ? ' match' : ' matches');
}
$('search').oninput = filterSpeech;
$('search').onkeydown = event => {
  if (event.key === 'Enter') $('speech').querySelector('button:not([hidden])')?.click();
};

let highlighted;
function highlightSpeech(ms, force = false) {
  const segments = saved?.speech?.segments;
  if (!segments?.length) return;
  const i = indexAt(segments, ms, segment => segment.start_ms);
  // A click can slightly precede the recognized phrase. On a mark jump,
  // highlight the same phrase that the exported screenshot links to.
  const linked = selectedMark && $('marks').children[current.marks.indexOf(selectedMark)]?.dataset.segment;
  const next = linked != null ? Number(linked) : i >= 0 && ms < segments[i].end_ms ? i : -1;
  if (highlighted === next && !force) return;
  const buttons = $('speech').children;
  buttons[highlighted]?.classList.remove('active');
  buttons[next]?.classList.add('active');
  reveal(buttons[next]);
  highlighted = next;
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
  reviewHint();
};

function reviewHint() {
  const model = engineName[saved?.speech?.engine];
  const selected = engineName[$('engine').value];
  $('export').hidden = Boolean(saved?.unreadable);
  $('export').textContent = current.exported ? 'Export again' : 'Export locally';
  $('hint').textContent = saved?.unreadable ? 'Retranscribe before exporting.' :
    model && selected !== model ? 'Export uses ' + model + ' text. Retranscribe to use ' + selected + '.' :
    current.exported && saved?.export_current === false ? 'New changes. Export again for an updated copy.' :
    current.exported ? 'The latest export includes this transcript. Export again creates a new folder.' :
    saved?.speech ? 'Export uses saved text and fresh frames.' :
    'Export includes local transcription and frames.';
}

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
      error('Could not open ' + (id === 'original' ? current.video : id === 'folder' ? 'the recording folder' : 'the export folder') +
        '. Check the location below and your default apps.');
    } finally { lock(false); }
  };
}

for (const [button, source] of [['copyPath', 'location'], ['copyHelper', 'helperPath'], ['copyRestart', 'restartCommand'],
  ['copyBinding', 'bindingCommand'], ['copyDirect', 'directCommand']]) {
  const label = $(button).textContent;
  let reset;
  $(button).onclick = async () => {
    const take = current;
    try {
      await navigator.clipboard.writeText($(source).textContent);
      if (current !== take) return;
      $(button).textContent = 'Copied';
      clearTimeout(reset);
      reset = setTimeout(() => { $(button).textContent = label; }, 2500);
    } catch {
      error('Could not copy automatically. Select the text to copy it manually.');
    }
  };
}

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
  endInk();
  const exporting = action === 'export';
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
    selectedMark = null;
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

/** The optional watermark remover: marking the places on a saved video or photo, and trying it on one frame. */
import { $, tell, api, make } from './common.js';

const URLS = '/api/files/';
let file = null;        // {id, width, height, duration, photo, job}
let boxes = [];         // {x, y, w, h} as shares of the picture
let active = 0;         // the box that dragging moves
let time = 0, turn = 0, trying = false, tried = false, hooks;
export let installed = false;

const clamp = (value, low, high) => Math.min(Math.max(value, low), high);
export const cleanable = job => installed && job.saved && /\.(mp4|webm|mkv|mov|jpe?g|png|webp)$/i.test(job.filename || '');

// ---------------------------------------------------------------- the add-on

export async function setUp(given) {
  hooks = given;
  try { drawAddOn(await api('/api/cleaner')); } catch { /* Settings simply won't offer it */ }
}

let asking;
function drawAddOn(state) {
  const getting = state.progress !== null, size = `${Math.round(state.size / 1e6)} MB`;
  installed = state.installed;
  $('extras').hidden = !state.available;
  $('getCleaner').hidden = installed || getting; $('dropCleaner').hidden = !installed && !getting;
  $('getCleaner').textContent = `${state.older ? 'Update' : state.problem ? 'Try again' : 'Get'} · ${size}`;
  $('dropCleaner').textContent = getting ? 'Cancel' : 'Uninstall';
  $('cleanerAbout').textContent = getting ? `Getting it: ${Math.floor(state.progress * 100)}% of ${size}` : installed ? 'Ready. In your Library, press the eraser next to a video or photo.'
    : state.older ? 'A new version removes watermarks much better, with an AI that runs on your device.' : "Erases logos, usernames and stickers from videos and photos you've saved, with an AI that runs on your device.";
  $('cleanerProblem').textContent = state.problem; $('cleanerProblem').hidden = !state.problem;
  clearTimeout(asking);
  if (getting) asking = setTimeout(async () => { try { drawAddOn(await api('/api/cleaner')); } catch { drawAddOn(state); } }, 700);
  hooks.changed();
}

async function change(method, button) {
  button.disabled = true;
  try { drawAddOn(await api('/api/cleaner', { method })); }
  catch (error) { $('cleanerProblem').textContent = error.message; $('cleanerProblem').hidden = false; }
  finally { button.disabled = false; }
}
$('getCleaner').onclick = event => change('POST', event.currentTarget);
$('dropCleaner').onclick = event => change('DELETE', event.currentTarget);

// ----------------------------------------------------------------- open a file

export function openCleaner(job) {
  file = null; boxes = []; active = 0; time = 0; turn++;
  $('cleanLoading').hidden = false; $('cleaner').hidden = true;
  hooks.show('clean');
  tell('edit', { id: job.id, uri: job.saved.uri, name: job.filename });
  pending = job;
}
let pending = null;

/** The app has handed the file to the engine, or couldn't. */
export function fileReady(message) {
  if (!pending || message.id !== pending.id || hooks.view() !== 'clean') return;
  if (!message.file) { hooks.toast(message.reason || "That file couldn't be opened. It may have been moved or deleted."); return hooks.show('library'); }
  file = { ...JSON.parse(message.file), job: pending };
  pending = null;
  $('cleanTimeBox').hidden = file.photo;
  $('cleanTime').max = file.duration; $('cleanTime').value = time = file.photo ? 0 : Math.min(file.duration / 3, 20);
  $('cleanLoading').hidden = true; $('cleaner').hidden = false;
  $('canvas').style.aspectRatio = `${file.width} / ${file.height}`;
  $('canvas').style.setProperty('--shape', file.width / file.height);
  $('frame').removeAttribute('src');
  draw(); loadFrame();
}

export function closeCleaner() { file = pending = null; boxes = []; turn++; $('frame').removeAttribute('src'); }

// ------------------------------------------------------------------ the picture

let waiting = false, again = false;
/** Shows the frame at the slider; while one loads, only the newest request is kept. */
async function loadFrame() {
  tried = false; drawButtons();
  if (waiting) { again = true; return; }
  waiting = true;
  const mine = turn, next = new Image();
  next.src = `${URLS}${file.id}/frame?t=${time}`;
  try { await next.decode(); if (mine === turn && !tried && !trying) $('frame').src = next.src; } catch { /* the last frame stays */ }
  waiting = false;
  if (again && file) { again = false; loadFrame(); }
}
let slide;
$('cleanTime').oninput = event => { time = Number(event.target.value); clearTimeout(slide); slide = setTimeout(loadFrame, 60); };

// -------------------------------------------------------------------- the boxes

function draw() {
  active = clamp(active, 0, Math.max(boxes.length - 1, 0));
  $('marks').replaceChildren(...boxes.map((box, index) => {
    const mark = make('div', { className: index === active ? 'mark active' : 'mark', tabIndex: 0 });
    mark.setAttribute('role', 'group');
    mark.setAttribute('aria-label', `Marked place ${index + 1}. Arrow keys move it, Shift and arrow keys resize it, Delete removes it.`);
    place(mark, box);
    if (index === active) mark.append(...CORNERS.map(name => make('i', { className: name })));
    mark.onfocus = () => { if (active !== index) { active = index; draw(); $('marks').children[index].focus(); } };
    mark.onkeydown = event => {
      const [dx, dy] = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key] || [];
      if (event.key === 'Delete' || event.key === 'Backspace') { event.preventDefault(); return $('dropMark').click(); }
      if (dx === undefined) return;
      event.preventDefault();
      if (event.shiftKey) { box.w = clamp(box.w + dx * .01, .02, 1 - box.x); box.h = clamp(box.h + dy * .01, .02, 1 - box.y); }
      else { box.x = clamp(box.x + dx * .01, 0, 1 - box.w); box.y = clamp(box.y + dy * .01, 0, 1 - box.h); }
      place(mark, box); edited();
    };
    return mark;
  }));
  drawButtons();
}
const CORNERS = ['nw', 'ne', 'sw', 'se'];
const place = (mark, { x, y, w, h }) => Object.assign(mark.style, { left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%` });

/** Marks changed, so a finished-looking frame no longer matches them. */
function edited() { if (tried) loadFrame(); else drawButtons(); }

function drawButtons() {
  $('tryClean').disabled = $('runClean').disabled = !boxes.length || trying;
  $('tryClean').textContent = trying ? 'Working' : tried ? 'Show original' : 'Preview';
  $('marks').classList.toggle('tried', tried);
  $('canvas').classList.toggle('working', trying);
  $('dropMark').hidden = !boxes.length; $('dropMark').disabled = $('addMark').disabled = trying;
  $('cleanHint').textContent = tried ? 'This is how it will look. To adjust it, move or resize the box.'
    : !boxes.length ? 'Drag a box around the watermark.'
    : byTouch ? 'Drag anywhere to move the box, or a corner to resize it. Cover the whole watermark.'
    : 'Drag the box to move it, or a corner to resize it. Cover the whole watermark.';
}

// Fingers cover what they touch, so with a finger the box follows a drag made anywhere, and a magnifier shows what's under it.
let byTouch = matchMedia('(pointer: coarse)').matches;

$('canvas').onpointerdown = event => {
  if (event.button || !event.isPrimary || !file || trying) return;
  event.preventDefault();
  byTouch = event.pointerType !== 'mouse';
  const canvas = $('canvas'), area = canvas.getBoundingClientRect();
  const at = e => [(e.clientX - area.left) / area.width, (e.clientY - area.top) / area.height];
  const [startX, startY] = at(event), pixels = (dx, dy) => Math.hypot(dx * area.width, dy * area.height);
  const within = ({ x, y, w, h }) => startX >= x && startX <= x + w && startY >= y && startY <= y + h;

  // A corner of the chosen box: easy to hit from outside, without covering the middle of a small box.
  let corner = '';
  if (boxes[active]) {
    const box = boxes[active], inside = within(box), small = Math.min(box.w * area.width, box.h * area.height);
    const reach = inside ? Math.min(byTouch ? 24 : 12, small / 3) : byTouch ? 34 : 14;
    const near = CORNERS.map(name => [pixels(startX - box.x - (name[1] === 'e' ? box.w : 0), startY - box.y - (name[0] === 's' ? box.h : 0)), name]).sort((a, b) => a[0] - b[0])[0];
    if (near[0] <= reach) corner = near[1];
  }
  let fresh = false;
  if (!corner) {
    const under = boxes.findIndex(within);
    if (under >= 0 && !(boxes[active] && within(boxes[active]))) active = under;
    else if (under < 0 && (!boxes.length || !byTouch)) {
      if (boxes.length >= 6) return hooks.toast('You can mark up to 6 places at a time');
      active = boxes.push({ x: clamp(startX, 0, 1), y: clamp(startY, 0, 1), w: 0, h: 0 }) - 1;
      fresh = true; corner = 'se';
    }
  }
  draw();
  const box = boxes[active], old = { ...box }, node = $('marks').children[active];
  const left = corner[1] === 'w' ? old.x + old.w : old.x, top = corner[0] === 'n' ? old.y + old.h : old.y;    // the corner that stays
  const grabX = corner[1] === 'w' ? old.x : old.x + old.w, grabY = corner[0] === 'n' ? old.y : old.y + old.h;
  canvas.setPointerCapture(event.pointerId);
  const move = canvas.onpointermove = e => {
    const [x, y] = at(e), dx = x - startX, dy = y - startY;
    if (corner) {
      const cx = clamp(grabX + dx, 0, 1), cy = clamp(grabY + dy, 0, 1);
      Object.assign(box, { x: Math.min(cx, left), y: Math.min(cy, top), w: Math.abs(cx - left), h: Math.abs(cy - top) });
      if (byTouch) magnify(box, cx, cy, x, y);
    } else {
      Object.assign(box, { x: clamp(old.x + dx, 0, 1 - old.w), y: clamp(old.y + dy, 0, 1 - old.h) });
      if (byTouch) magnify(box, box.x + box.w / 2, box.y + box.h / 2, x, y);
    }
    place(node, box);
  };
  canvas.onpointerup = canvas.onpointercancel = e => {
    if (e.type === 'pointerup') move(e);   // a slow phone may not have reported the last stretch
    canvas.onpointermove = canvas.onpointerup = canvas.onpointercancel = null;
    $('lens').hidden = true;
    if (fresh && (box.w < .015 || box.h < .01)) { boxes.splice(active, 1); return draw(); }   // a tap, not a box
    if (box.w < .02) box.w = Math.min(.02, 1 - box.x);
    if (box.h < .015) box.h = Math.min(.015, 1 - box.y);
    if (JSON.stringify(old) !== JSON.stringify(box)) edited();
    draw();
  };
};

/** Shows the place at x, y enlarged, in the corner furthest from both it and the finger. */
function magnify(box, x, y, fingerX, fingerY) {
  const lens = $('lens'), pen = lens.getContext('2d'), frame = $('frame'), size = lens.width;
  const { clientWidth: wide, clientHeight: high } = $('canvas'), largest = Math.max(box.w * wide, box.h * high);
  const across = Math.min(132, high * .5), middle = 10 + across / 2;      // smaller on a short, wide video
  const zoom = clamp(across * .8 / largest, 1.1, 2.2) * size / across;      // drawn at twice its size, for sharp screens
  lens.hidden = false;
  const free = CORNERS.map(name => {
    const cx = name[1] === 'e' ? wide - middle : middle, cy = name[0] === 's' ? high - middle : middle;
    return [Math.min(Math.hypot(cx - x * wide, cy - y * high), Math.hypot(cx - fingerX * wide, cy - fingerY * high)), name];
  }).sort((a, b) => b[0] - a[0])[0][1];
  lens.className = free;
  lens.style.width = lens.style.height = across + 'px';
  pen.fillStyle = '#000'; pen.fillRect(0, 0, size, size);
  pen.drawImage(frame, size / 2 - x * wide * zoom, size / 2 - y * high * zoom, wide * zoom, high * zoom);
  pen.lineWidth = 5; pen.strokeStyle = '#ee3f2c';
  pen.strokeRect(size / 2 + (box.x - x) * wide * zoom, size / 2 + (box.y - y) * high * zoom, box.w * wide * zoom, box.h * high * zoom);
}

$('dropMark').onclick = () => { boxes.splice(active, 1); edited(); draw(); };
$('addMark').onclick = () => {
  if (boxes.length >= 6) return hooks.toast('You can mark up to 6 places at a time');
  active = boxes.push({ x: .35, y: .44, w: .3, h: .12 }) - 1; edited(); draw(); $('marks').lastElementChild.focus({ preventScroll: true });
};

// ------------------------------------------------------------------------- go

$('tryClean').onclick = async () => {
  if (tried) return loadFrame();
  const mine = turn;
  trying = true; drawButtons();
  try {
    const response = await fetch(`${URLS}${file.id}/preview`, { method: 'POST', body: JSON.stringify({ areas: boxes, t: time }) });
    if (!response.ok) throw new Error((await response.json()).detail);
    const url = URL.createObjectURL(await response.blob()), picture = new Image();
    picture.src = url; await picture.decode();
    if (mine === turn) { $('frame').src = url; tried = true; }
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) { if (mine === turn) hooks.toast(error.message || "The preview didn't work. Try again."); }
  trying = false; drawButtons();
};

$('runClean').onclick = async () => {
  $('runClean').disabled = true;
  try {
    const job = await api(`${URLS}${file.id}/clean`, { body: { areas: boxes } });
    hooks.started(job, file.job);
  } catch (error) { hooks.toast(error.message); drawButtons(); }
};

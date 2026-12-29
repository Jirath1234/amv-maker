'use strict';
const $ = s => document.querySelector(s);
const el = (tag, props = {}, ...kids) => { const n = Object.assign(document.createElement(tag), props); n.append(...kids); return n; };
const song = $('#song'), voice = $('#voice'), vids = [...document.querySelectorAll('#screen video')];
let P = null, sel = -1, undo = [], tried = {}, uploads = {}, polling = 0, loaded = '', busy = false;

// ---------- ตัวช่วย ----------
let toastTimer;
function toast(msg) { const t = $('#toast'); (document.querySelector('dialog[open]') || document.fullscreenElement || document.body).append(t); t.textContent = msg; t.hidden = false; clearTimeout(toastTimer); toastTimer = setTimeout(() => t.hidden = true, 5000); }
async function api(path, method = 'GET', body) {
  let r;
  try { r = await fetch('/api/' + path, { method, headers: body ? { 'Content-Type': 'application/json' } : {}, body: body && JSON.stringify(body) }); }
  catch { throw Error('ติดต่อโปรแกรมไม่ได้ ตรวจว่าหน้าต่างโปรแกรมยังเปิดอยู่'); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw Error(j.error || `เกิดข้อผิดพลาด (${r.status})`);
  return j;
}
const guard = fn => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message); } };
// งานที่แก้ไทม์ไลน์ทำทีละงาน กันกดรัวแล้วข้อมูลทับกัน
const single = fn => guard(async (...a) => { if (busy) return; busy = true; try { await fn(...a); } finally { busy = false; } });
const clockText = (t, d = 1) => { const k = 10 ** d, n = Math.floor(Math.max(0, t) * k + 1e-6) / k, m = Math.floor(n / 60); return m + ':' + (n - m * 60).toFixed(d).padStart(d ? 3 + d : 2, '0'); };
function parseTime(s) {
  s = s.trim(); if (!s) return 0;
  if (!/^(\d+:){0,2}\d+(\.\d+)?$/.test(s)) throw Error(`อ่านเวลา "${s}" ไม่ได้ ให้พิมพ์แบบ 1:30`);
  return s.split(':').reduce((a, x) => a * 60 + +x, 0);
}
const fps = () => { const [a, b = 1] = P.video.fps.split('/'); return a / b; };
const range = () => { const d = P.song.duration, o = P.options, a = Math.min(o.start, Math.max(0, d - 1)), z = o.end ? Math.min(d, o.end) : d; return z - a >= 1 ? [a, z] : [a, d]; };
const total = () => { const c = P.clips.at(-1); return c ? c.at + c.frames : 0; };
const shotOf = c => P.shots.find(s => s.id === c.shot);
const ready = () => P && P.shots && P.song;
const thumb = f => `/thumb/${P.id}/${Math.round(f)}.jpg?v=${encodeURIComponent(P.files.video + P.video.duration)}`;

// ---------- หน้าโปรเจกต์ ----------
const JOBS = { video: 'กำลังแบ่งฉาก', song: 'กำลังฟังจังหวะ', render: 'กำลังเรนเดอร์', ai: 'AI กำลังดูฉาก', hear: 'AI กำลังฟังเสียง', subs: 'กำลังหาซับ', voice: 'กำลังเตรียมเสียง' };
const pending = {}, loading = id => Object.keys(pending[id] || {}).length;   // ไฟล์ที่กำลังโหลด แยกตามโปรเจกต์ ออกไปหน้าอื่นแล้วยังโหลดต่อ
const stage = p => loading(p.id) ? 'กำลังโหลดไฟล์' : p.jobs.length ? JOBS[p.jobs[0]] : p.output ? 'เรนเดอร์แล้ว' : p.clips ? `จัดฉากแล้ว ยาว ${clockText(p.length, 0)}` : p.ready ? 'พร้อมจัดฉาก' : !p.video && !p.song ? 'ยังไม่ได้ใส่ไฟล์' : !p.video ? 'ยังขาดวิดีโอ' : !p.song ? 'ยังขาดเพลง' : 'ยังวิเคราะห์ไม่เสร็จ';
function unload() { stop(); for (const m of [song, voice, ...vids]) { m.removeAttribute('src'); m.load(); } loaded = ''; }
let homeToken = 0;
async function home() {
  if (document.fullscreenElement) await document.exitFullscreen();
  document.querySelectorAll('dialog[open]').forEach(d => d.close());
  polling++; if (P) { unload(); P = null; }
  document.title = 'AMV Maker'; $('#home').hidden = false; for (const x of ['#bar', 'main', '#job', '#done']) $(x).hidden = true;
  const token = ++homeToken;
  while (token === homeToken) {
    const list = await api('projects'); if (token !== homeToken) return;
    drawCards(list); if (!list.some(p => p.jobs.length || loading(p.id))) return;
    await new Promise(r => setTimeout(r, 2000));
  }
}
function drawCards(list) {
  const day = t => new Date(t * 1000).toLocaleDateString('th-TH', { day: 'numeric', month: 'short', year: '2-digit' });
  const focus = document.activeElement?.dataset?.key;
  $('#cards').replaceChildren(el('div', { className: 'card add' }, el('button', { className: 'go', textContent: '+ สร้างโปรเจกต์ใหม่', onclick: () => { $('#newname').value = ''; $('#newbox').showModal(); } })), ...list.map(p => {
    const go = el('button', { className: 'go', ariaLabel: `เปิด ${p.name}`, onclick: () => location.hash = p.id }, p.cover === null ? 'ยังไม่มีภาพ' : el('img', { alt: '', src: `/thumb/${p.id}/${p.cover}.jpg?v=${encodeURIComponent(p.video)}` })); go.dataset.key = p.id;
    return el('div', { className: 'card' }, go, el('b', { textContent: p.name, title: p.name }), el('small', { textContent: `${stage(p)} · ${day(p.changed)}` }),
      el('div', { className: 'row' }, el('button', { className: 'quiet', textContent: 'เปลี่ยนชื่อ', onclick: () => askName(p) }), el('button', { className: 'quiet', textContent: 'ลบ', onclick: guard(async () => {
        if (!confirm(`ลบ "${p.name}" พร้อมวิดีโอที่เรนเดอร์ไว้ในโปรเจกต์นี้ไหม? (ไฟล์ต้นฉบับของคุณไม่ถูกลบ)`)) return;
        await api('p/' + p.id, 'DELETE'); await home();
      }) })));
  }));
  if (focus) $(`#cards [data-key="${focus}"]`)?.focus();
}
let naming = null;
const askName = p => { naming = p.id; $('#nametext').value = p.name; $('#namebox').showModal(); $('#nametext').select(); };
$('#nameform').onsubmit = guard(async e => {
  e.preventDefault(); const n = await api(`p/${naming}/name`, 'PUT', { name: $('#nametext').value }); $('#namebox').close();
  if (P?.id === naming) { P.name = n.name; drawName(); } else await home();
});
$('#newform').onsubmit = guard(async e => { e.preventDefault(); const p = await api('projects', 'POST', { name: $('#newname').value }); $('#newbox').close(); location.hash = p.id; });
$('#newclose').onclick = () => $('#newbox').close(); $('#nameclose').onclick = () => $('#namebox').close();
const drawName = () => { $('#name').textContent = P.name; document.title = `${P.name} · AMV Maker`; };
$('#name').onclick = () => askName(P);
$('#back').onclick = () => location.hash = '';
async function open(id) {
  homeToken++; stop(); const n = await api('p/' + id); P = n; sel = -1; undo = []; tried = {}; uploads = pending[id] ||= {}; loaded = ''; hideIdeas();
  $('#home').hidden = true; $('#bar').hidden = $('main').hidden = false; $('#reply').textContent = '';
  drawName(); showSide(!P.clips.length); fillOptions(); draw(); poll();
}
// ลิงก์ #รหัสโปรเจกต์ ปุ่มย้อนกลับของหน้าต่างจึงใช้ได้ด้วย
const route = guard(async () => {
  const id = location.hash.slice(1); if (id && id === P?.id) return;
  if (!id) return home();
  if (P) unload();
  try { await open(id); } catch (e) { P = null; history.replaceState(null, '', location.pathname); home(); throw Error(/404/.test(e.message) ? 'ไม่พบโปรเจกต์นี้ อาจถูกลบไปแล้ว' : e.message); }
});
window.onhashchange = route;
function showSide(on) { $('main').classList.toggle('wide', !on); $('#toggleside').textContent = on ? 'ซ่อนการตั้งค่า' : 'ตั้งค่าและไฟล์'; $('#toggleside').ariaExpanded = on; if (P && ready() && P.clips.length) tick(true); }
$('#toggleside').onclick = () => showSide($('main').classList.contains('wide'));
$('#replan').onclick = () => makePlan();
$('#hidedone').onclick = () => { P.hideDone = P.output.at; drawJob(); };

// ---------- ไฟล์ ----------
const KINDS = {
  video: ['วิดีโออนิเมะ', 'ลากไฟล์มาวาง หรือคลิกเลือก (MKV, MP4)', '.mkv,.mp4,.mov,.avi,.webm,.m4v,.ts,.m2ts,.wmv,.flv', 'กำลังแบ่งฉาก'],
  song: ['เพลง', 'MP3, FLAC, WAV, M4A', '.mp3,.wav,.flac,.m4a,.aac,.ogg,.opus,.wma,.mp4,.webm', 'กำลังฟังจังหวะ'],
  lyrics: ['เนื้อเพลงที่มีเวลา (ถ้ามี)', '.lrc, .srt, .ass หรือ .vtt', '.lrc,.srt,.ass,.ssa,.vtt,.txt', '']
};
function drawFiles() {
  const box = $('#files'); box.replaceChildren();
  for (const [k, [title, hint, accept, doing]] of Object.entries(KINDS)) {
    const job = P.jobs[k], up = uploads[k], name = P.files[k];
    const have = k === 'lyrics' ? P.lyrics.length : k === 'video' ? P.shots : P.song;
    const running = job?.state === 'running', stuck = name && !have && !running && up === undefined;
    let note = hint;
    if (up !== undefined) note = `กำลังโหลดไฟล์ ${Math.round(up * 100)}%`;
    else if (running) note = doing + (k === 'video' ? ` ${Math.round(job.progress * 100)}%` : '…');
    else if (have) note = k === 'video' ? `${clockText(P.video.duration, 0)} นาที · พบ ${P.shots.length} ฉาก` : k === 'song' ? `${clockText(P.song.duration, 0)} นาที · ${P.song.bpm} BPM` : `${P.lyrics.length} ประโยค`;
    else if (stuck) note = job?.error || 'ยังวิเคราะห์ไม่เสร็จ';
    const input = el('input', { type: 'file', accept, title: name || title, disabled: running || up !== undefined });
    input.onchange = () => input.files[0] && upload(k, input.files[0]);
    const card = el('label', { className: 'file' + (have ? ' ok' : '') }, el('b', { textContent: name || title }), el('small', { textContent: note, className: stuck ? 'bad' : '' }), input);
    if (up !== undefined || running) card.append(el('progress', { max: 1, value: up ?? job.progress }));
    card.ondragover = e => { e.preventDefault(); card.classList.add('over'); };
    card.ondragleave = () => card.classList.remove('over');
    card.ondrop = e => { e.preventDefault(); card.classList.remove('over'); if (!input.disabled && e.dataTransfer.files[0]) upload(k, e.dataTransfer.files[0]); };
    box.append(card);
    if (stuck) box.append(el('button', { className: 'under', textContent: 'วิเคราะห์อีกครั้ง', onclick: guard(async () => { await api(`p/${P.id}/retry/${k}`, 'POST'); poll(); }) }));
    if (k === 'lyrics' && P.song) {
      box.append(el('button', { className: 'under', textContent: have ? 'เคาะหรือแก้เวลา' : 'ไม่มีไฟล์? เคาะเวลาเอง', onclick: openTap }));
      if (have) box.append(el('a', { className: 'under button', textContent: 'โหลด .srt', href: `/api/p/${P.id}/lyrics.srt` }));
    }
    if (k === 'lyrics' && have) box.append(el('button', { className: 'under quiet', textContent: 'เอาเนื้อเพลงออก', onclick: guard(async () => { P = await api(`p/${P.id}/lyrics`, 'DELETE'); draw(); }) }));
  }
}
function upload(kind, file) {
  const pid = P.id, ext = '.' + file.name.split('.').pop().toLowerCase();
  if (!KINDS[kind][2].split(',').includes(ext)) return toast(`ช่องนี้ไม่รองรับไฟล์ ${ext}`);
  if (kind !== 'lyrics' && P.clips.length && !confirm('เปลี่ยนไฟล์แล้วไทม์ไลน์ที่จัดไว้จะหายไป เปลี่ยนเลยไหม?')) return drawFiles();
  if (kind !== 'lyrics') { P.voice = false; stop(); for (const m of [song, voice, ...vids]) { m.removeAttribute('src'); m.load(); } loaded = ''; }
  const x = new XMLHttpRequest(), mine = pending[pid] ||= {};
  x.open('PUT', `/api/p/${pid}/file/${kind}?name=${encodeURIComponent(file.name)}`);
  x.upload.onprogress = e => { mine[kind] = e.loaded / (e.total || 1); if (P?.id === pid) drawFiles(); };
  x.onload = guard(async () => {
    delete mine[kind];
    let j = {}; try { j = JSON.parse(x.responseText); } catch { }
    if (P?.id !== pid) { if (x.status !== 200) throw Error(j.error || 'โหลดไฟล์ไม่สำเร็จ'); return; }
    if (x.status !== 200) { draw(); throw Error(j.error || 'โหลดไฟล์ไม่สำเร็จ'); }
    P = j; if (kind !== 'lyrics') { undo = []; sel = -1; loaded = ''; drawName(); showSide(true); }
    draw(); poll();
    if (kind === 'lyrics' && P.clips.length) toast('กด "จัดฉากใหม่" เพื่อให้คัตตรงกับเนื้อเพลง');
  });
  x.onerror = () => { delete mine[kind]; if (P?.id === pid) draw(); toast('โหลดไฟล์ไม่สำเร็จ ลองใหม่อีกครั้ง'); };
  mine[kind] = 0; drawFiles(); x.send(file);
}
async function poll() {
  const token = ++polling, pid = P.id;
  while (token === polling) {
    let n; try { n = await api('p/' + pid); } catch (e) { toast(e.message); await new Promise(r => setTimeout(r, 3000)); continue; }
    if (token !== polling) return;
    const was = P.jobs; P.jobs = n.jobs; P.output = n.output; if (P.name !== n.name) { P.name = n.name; drawName(); } for (const k of ['ai_shots', 'ai_segs', 'ai_stale', 'translation', 'oped', 'ai_moments', 'voice']) P[k] = n[k];
    if ((!P.shots && n.shots) || (!P.song && n.song)) { P.shots = n.shots; P.song = n.song; P.video = n.video; draw(); }
    if (was.render?.state === 'running' && n.jobs.render?.state === 'error') toast(n.jobs.render.error);
    if (was.hear?.state === 'running' && n.jobs.hear?.state !== 'running') {
      if (n.jobs.hear?.state !== 'done') toast(n.jobs.hear?.error || 'AI หยุดทำงาน กดเริ่มอีกครั้งได้');
      else if (!$('#hear').open) toast(n.ai_moments.length ? `AI เจอบทพูดที่ควรเปิดเสียง ${n.ai_moments.length} จุด กด "หาฉากที่ควรเปิดเสียง" เพื่อดู` : 'AI ไม่เจอบทพูดที่เด่นพอ');
    }
    if (was.ai?.state === 'running' && n.jobs.ai?.state !== 'running') { toast(n.jobs.ai?.state === 'done' ? 'AI ดูฉากเสร็จแล้ว กด "จัดฉาก" เพื่อใช้ผลที่ได้' : n.jobs.ai?.error || 'AI หยุดทำงาน กดเริ่มอีกครั้งได้'); if (P.clips.length) drawInspector(); }
    drawFiles(); drawJob(); drawHint(); if (was.subs?.state === 'running' && n.jobs.subs?.state !== 'running') { subsKey = ''; loadSubs(); } else drawBlurHint();
    if (!Object.values(P.jobs).some(j => j.state === 'running')) return;
    await new Promise(r => setTimeout(r, 700));
  }
}

// ---------- ตั้งค่า ----------
const form = $('#options');
function fillOptions() {
  const o = P.options, f = form.elements;
  f.blur_auto.value = o.blur_auto ? '1' : ''; f.pace.value = o.pace; f.order.value = o.order; f.lyric_offset.value = o.lyric_offset;
  f.start.value = o.start ? clockText(o.start, o.start % 1 ? 1 : 0) : ''; f.end.value = o.end ? clockText(o.end, o.end % 1 ? 1 : 0) : '';
  f.skips.value = o.skips.map(s => s.map(t => clockText(t, 0)).join('-')).join(', ');
  // เวลาเดี่ยวเก็บเป็นช่วงสั้น ๆ 0.1 วินาที
  f.focus.value = o.focus.map(([a, z]) => z - a < .2 ? clockText(a, a % 1 ? 1 : 0) : clockText(a, 1) + '-' + clockText(z, 1)).join(', ').replace(/\.0(?=\D|$)/g, '');
}
function readOptions() {
  const f = form.elements;
  const skips = f.skips.value.split(',').filter(s => s.trim()).map(s => {
    const p = s.split(/[-–]/); if (p.length !== 2) throw Error('ช่วงที่ไม่เอาให้พิมพ์แบบ 1:00-2:30');
    const r = p.map(parseTime); if (r[1] <= r[0]) throw Error(`ช่วง ${s.trim()} เวลาจบต้องมากกว่าเวลาเริ่ม`); return r;
  });
  const focus = f.focus.value.split(',').filter(s => s.trim()).map(s => {
    const r = s.split(/[-–]/).map(parseTime); if (r.length === 1) r.push(r[0] + .1);
    if (r.length !== 2 || r[1] <= r[0]) throw Error('ฉากที่อยากเน้นให้พิมพ์แบบ 5:20-5:35 หรือ 12:04'); return r;
  });
  const start = parseTime(f.start.value), end = parseTime(f.end.value);
  if (end && end - start < 1) throw Error('เวลาจบเพลงต้องมากกว่าเวลาเริ่ม');
  if (start > P.song.duration - 1) throw Error('เวลาเริ่มเกินความยาวเพลง');
  return { pace: f.pace.value, order: f.order.value, start, end, skips, focus, blur: P.options.blur, blur_auto: P.options.blur_auto, lyric_offset: +f.lyric_offset.value || 0 };
}
form.onsubmit = e => { e.preventDefault(); makePlan(); };
const makePlan = single(() => planWith(readOptions()));
async function planWith(options) {
  const before = P.clips.length ? snapshot() : null;
  $('#plan').disabled = true;
  try {
    const n = await api(`p/${P.id}/plan`, 'POST', { options, banned: P.banned });
    stop(); if (before) undo.push(before);
    if (!before) showSide(false);   // จัดเสร็จครั้งแรก: เปิดพื้นที่ให้ภาพ
    P = { ...n }; sel = -1; tried = {}; fillOptions(); draw(); seek(range()[0]);
  } finally { drawHint(); }
}
function drawHint() {
  drawAI();
  $('#plan').disabled = !ready(); $('#plan').textContent = P.clips.length ? 'จัดฉากใหม่' : 'จัดฉากให้เลย';
  $('#planhint').textContent = !P.files.video || !P.files.song ? 'ใส่วิดีโอกับเพลงก่อน' : !ready() ? 'รอวิเคราะห์ไฟล์ให้เสร็จก่อน ตั้งค่ารอไว้ได้เลย' : !P.lyrics.length ? 'ใส่ไฟล์เนื้อเพลงที่มีเวลาด้วย คัตจะตรงกับท่อนร้องมากขึ้น' : P.clips.length ? 'กดซ้ำจะได้การเรียงฉากแบบใหม่ ถ้าไม่ชอบกดย้อนกลับได้' : '';
}

// ---------- วาดหน้าจอ ----------
function draw() {
  drawFiles(); drawHint(); drawJob(); loadSubs();
  const has = ready() && P.clips.length > 0;
  $('#scroll').hidden = $('#inspector').hidden = !has; $('#renderbox').hidden = $('#replan').hidden = $('#undo').hidden = $('#full').hidden = $('.zoom').hidden = $('#speaker').hidden = !has; $('#line').hidden = !P.lyrics.length; $('#play').disabled = !has; $('#undo').disabled = !undo.length;
  $('#command').hidden = !ready(); $('#addlow').disabled = $('#addtop').disabled = !ready() || !P.clips.length;
  $('#empty').hidden = has; $('#empty').textContent = ready() ? 'ไฟล์พร้อมแล้ว\nตั้งค่าทางซ้าย แล้วกด "จัดฉากให้เลย"' : 'ใส่วิดีโออนิเมะกับเพลงทางซ้าย\nแล้วโปรแกรมจะแบ่งฉากและจับจังหวะให้';
  $('#bpm').textContent = P.song ? P.song.bpm + ' BPM' : '';
  if (!has) { placeBlur(null); vids.forEach(v => v.classList.remove('on')); $('#line').textContent = ''; $('#clock').textContent = '0:00.0 / 0:00.0'; return; }
  const key = P.id + P.files.video + P.files.song + P.video.duration;
  if (loaded !== key) {
    loaded = key; const v = '?v=' + encodeURIComponent(key);
    vids.forEach(x => { x.src = `/media/${P.id}/proxy.mp4${v}`; }); song.src = `/media/${P.id}/song.wav${v}`; song.currentTime = range()[0];
  }
  if (sel < 0 || sel >= P.clips.length) sel = 0;
  drawTrack(); drawMates(); drawInspector(); tick(true);
}
function drawTrack() {
  const z = +$('#zoom').value, [a, b] = range(), w = (b - a) * z, F = fps();
  $('#track').style.width = w + 'px';
  $('#lyrics').replaceChildren(...P.lyrics.map(l => ({ ...l, t: l.t + P.options.lyric_offset, end: l.end + P.options.lyric_offset })).filter(l => l.end > a && l.t < b).map(l => {
    const s = el('span', { textContent: l.text, title: l.text, className: l.hook ? 'hook' : '' }), x = Math.max(a, l.t); s.style.left = (x - a) * z + 'px'; s.style.width = Math.max(4, (Math.min(b, l.end) - x) * z - 1) + 'px'; return s;
  }));
  const pk = P.song.peaks.slice(Math.floor(a * 20), Math.ceil(b * 20));
  $('#wave').setAttribute('viewBox', `0 0 ${Math.max(1, pk.length)} 100`);
  $('#wave path').setAttribute('d', pk.map((p, i) => `M${i} ${50 - p * 48}h.8V${50 + p * 48}h-.8z`).join(''));
  $('#beats').replaceChildren(...P.song.beats.map((t, i) => { if (t < a || t > b) return ''; const n = el('i', { className: i % 4 === P.song.downbeat ? 'bar' : '' }); n.style.left = (t - a) * z + 'px'; return n; }).filter(Boolean));
  $('#clips').replaceChildren(...P.clips.map((c, i) => {
    const n = el('button', { className: (i === sel ? 'sel' : '') + (c.sound ? ' snd' : '') + (flows(i) ? '' : ' first') + (P.clips[i + 1] && flows(i + 1) ? '' : ' last'), ariaLabel: `คลิป ${i + 1}`, onclick: () => { if (editAreas) showAreas(false); select(i); seek(a + c.at / F); } });
    n.style.left = c.at / F * z + 'px'; n.style.width = c.frames / F * z + 'px'; n.style.backgroundImage = `url("${thumb(c.src + c.frames / 2)}")`; return n;
  }));
}
function select(i) { $('#clips .sel')?.classList.remove('sel'); sel = i; $('#clips').children[i]?.classList.add('sel'); drawMates(); drawInspector(); }
// คลิปที่เล่นต่อเนื่องเป็นเหตุการณ์เดียวกับคลิปที่เลือก
function eventSpan(i) { let a = i, z = i + 1; while (a > 0 && flows(a)) a--; while (z < P.clips.length && flows(z)) z++; return [a, z]; }
function drawMates() { const [a, z] = eventSpan(sel); [...$('#clips').children].forEach((n, i) => n.classList.toggle('mate', i >= a && i < z)); }
function drawInspector() {
  const c = P.clips[sel], s = c && shotOf(c); if (!s) return;
  $('#cliptitle').textContent = `คลิป ${sel + 1} จาก ${P.clips.length}`;
  $('#clipinfo').textContent = `${(c.frames / fps()).toFixed(2)} วินาที · มาจากนาทีที่ ${clockText(c.src / fps(), 0)} ในอนิเมะ`;
  $('#merge').disabled = sel === P.clips.length - 1; $('#split').disabled = c.frames < 12;
  $('#sound').textContent = c.sound ? 'ปิดเสียงฉากนี้' : 'เปิดเสียงฉากนี้'; $('#levels').hidden = !c.sound; if (c.sound) { $('#voicelevel').value = c.sound; $('#ducklevel').value = c.duck; }
  $('#fade').textContent = c.fade ? 'ตัดตรง ไม่ต้องจาง' : 'ให้ภาพจางเข้า'; $('#fade').disabled = !sel;
  $('#star').textContent = starred(s) ? 'เลิกเน้นฉากนี้' : 'เน้นฉากนี้';
  $('#bluroff').hidden = !P.options.blur.length; $('#bluroff').textContent = c.noblur || c.doblur ? 'กลับมาเบลออัตโนมัติ' : 'ปิดเบลออัตโนมัติคลิปนี้';
  const a = range()[0], g = segAt(a + c.at / fps(), a + (c.at + c.frames) / fps()), about = P.ai_shots?.[s.id]?.d;
  $('#meaning').hidden = !g?.meaning && !about;
  $('#meaning').replaceChildren(...(g?.meaning ? [el('b', { textContent: 'เพลง: ' }), g.meaning + '  '] : []), ...(about ? [el('b', { textContent: 'ฉาก: ' }), about] : []));
  if (ideasFor !== ideaKey()) hideIdeas(); else drawIdeas();
  const r = $('#slip'); r.min = s.a; r.max = Math.max(s.a, s.z - c.frames); r.value = c.src; r.disabled = +r.max <= +r.min;
}
function drawJob() {
  const j = P.jobs.render, on = j?.state === 'running', think = [P.jobs.ai, P.jobs.hear].find(x => x?.state === 'running');
  $('#job').hidden = !on && !think; $('#render').disabled = on;
  if (think && !on) { $('#jobtext').textContent = `AI กำลัง${think === P.jobs.hear ? 'ฟังเสียงทั้งตอน' : think.progress < .75 ? 'ดูฉาก' : 'จับคู่ฉากกับเพลง'} ${Math.round(think.progress * 100)}%${think.note ? ' · ' + think.note : ''}`; $('#jobbar').value = think.progress; }
  if (on) { $('#jobtext').textContent = `กำลังเรนเดอร์ ${Math.round(j.progress * 100)}%`; $('#jobbar').value = j.progress; }
  $('#done').hidden = on || !P.output || P.hideDone === P.output.at;
  if (P.output) { $('#donetext').textContent = `วิดีโอพร้อมแล้ว · ${P.output.height}p · ${(P.output.size / 1e6).toFixed(0)} MB · เรนเดอร์เมื่อ ${new Date(P.output.at * 1000).toLocaleTimeString('th-TH', { hour: '2-digit', minute: '2-digit' })}`; $('#download').href = `/api/p/${P.id}/download`; }
}

// ---------- พรีวิว: สลับวิดีโอสองตัว ตัวหนึ่งเล่น อีกตัวเตรียมฉากถัดไป ----------
let front = 0, shown = -1, prepared = -1, stamp = '';
const mark = c => c && `${c.src}:${c.frames}:${c.shot}`;
const clipAt = f => { let a = 0, z = P.clips.length - 1; while (a < z) { const m = (a + z + 1) >> 1; P.clips[m].at <= f ? a = m : z = m - 1; } return a; };
// ภาพจางเข้าหากันตอนเปลี่ยนเหตุการณ์ (คิดแบบเดียวกับตอนเรนเดอร์) วิดีโอตัวหลังอยู่ชั้นบนเสมอ จึงปรับความโปร่งที่ตัวนั้น
let leaving = null;
function fadeOf(i) {
  const c = P.clips[i], prev = P.clips[i - 1]; if (!prev || !c.fade) return null;
  const e = prev.src + prev.frames, home = P.shots.find(s => s.a < e && e <= s.z);
  return { v: vids[front], at: c.at / fps(), long: Math.min(c.fade, c.frames) / fps(), end: (e + (home ? Math.max(0, home.z - 2 - e) : 0) - .7) / fps() };
}
function endFade() { if (!leaving) return; leaving.v.pause(); leaving.v.classList.remove('on'); vids[1].style.opacity = ''; leaving = null; }
const flows = i => { const c = P.clips[i], b = P.clips[i - 1]; return !!b && !c.fade && b.src + b.frames === c.src; };
function prepare(i) { const n = P.clips[i]; if (!n || flows(i)) return; const v = vids[1 - front]; v.pause(); v.currentTime = (n.src + .3) / fps(); prepared = i; }
function tick(force) {
  if (!ready() || !P.clips.length) return;
  const F = fps(), [a, b] = range(), t = Math.min(Math.max(song.currentTime, a), b), f = (t - a) * F;
  const i = clipAt(f), c = P.clips[i], want = (c.src + Math.min(c.frames - 1, Math.max(0, f - c.at)) + .3) / F, playing = !song.paused;
  // คลิปที่ต่อเนื่องกันในต้นฉบับ: เล่นตัวเดิมต่อไปเลย ไม่สลับวิดีโอ ภาพจะได้ไม่สะดุด
  if (playing && !force && i === shown + 1 && flows(i) && !vids[front].paused && Math.abs(vids[front].currentTime - want) < .3) { endFade(); shown = i; stamp = mark(c); prepare(i + 1); select(i); }
  else if (i !== shown || force || stamp !== mark(c)) {
    endFade(); const swap = !force && prepared === i, soft = swap && playing ? fadeOf(i) : null;
    if (swap) { if (!soft) vids[front].pause(); front = 1 - front; } else if (Math.abs(vids[front].currentTime - want) > .01) vids[front].currentTime = want;
    vids[front].classList.add('on'); if (!soft) vids[1 - front].classList.remove('on'); leaving = soft;
    shown = i; stamp = mark(c); prepared = -1;
    if (playing) { vids[front].play().catch(() => { }); if (!soft) prepare(i + 1); select(i); }
  } else if (playing && !vids[front].seeking && Math.abs(vids[front].currentTime - want) > .12) vids[front].currentTime = want;
  if (leaving) {
    const k = (t - a - leaving.at) / leaving.long;
    if (!playing || k >= 1 || k < 0) { endFade(); if (playing) prepare(i + 1); }
    else { vids[1].style.opacity = front === 1 ? k : 1 - k; if (leaving.v.currentTime >= leaving.end) leaving.v.pause(); }
  }
  playVoice(t - a, playing);
  placeBlur(c);
  if (playing && vids[front].paused) vids[front].play().catch(() => { });
  $('#clock').textContent = `${clockText(t - a)} / ${clockText(b - a)}`; if (document.activeElement !== $('#scrub') || playing) $('#scrub').value = (t - a) / (b - a);
  const lt = t - P.options.lyric_offset; $('#line').textContent = P.lyrics.findLast(l => l.t <= lt && lt < l.end)?.text || '';
  const x = (t - a) * +$('#zoom').value, sc = $('#scroll'); $('#head').style.left = x + 'px';
  if (playing && (x < sc.scrollLeft || x > sc.scrollLeft + sc.clientWidth * .85)) sc.scrollLeft = x - sc.clientWidth * .15;
  if (playing && t >= b - .02) stop();
}
// เสียงฉาก: เพลงค่อย ๆ เบาลงก่อนถึงคลิป แล้วค่อยกลับมา (สูตรเดียวกับตอนเรนเดอร์)
const RAMP = .3, EDGE = .08;
const joined = i => { const x = P.clips[i], y = P.clips[i + 1]; return x?.sound && y?.sound && x.src + x.frames === y.src; };
function playVoice(t, playing) {
  let low = 1, now = null, next = null; const F = fps();
  P.clips.forEach((c, i) => {
    if (!c.sound) return; const a = c.at / F, z = (c.at + c.frames) / F, far = t < a ? a - t : t >= z ? t - z : 0;
    low = Math.min(low, c.duck + (1 - c.duck) * Math.min(1, far / RAMP));
    if (t >= a && t < z) now = { c, at: c.src / F + t - a, v: c.sound * Math.min(1, joined(i - 1) ? 1 : (t - a) / EDGE, joined(i) ? 1 : (z - t) / EDGE) }; else if (t < a) next ??= c;
  });
  song.volume = low * speaker(); if (!P.voice || !(now || next)) { voice.pause(); return; }
  const src = `/media/${P.id}/voice.m4a?v=${encodeURIComponent(loaded)}`; if (voice.getAttribute('src') !== src) voice.src = src;
  if (now && playing) {
    voice.volume = Math.min(1, Math.max(0, now.v)) * speaker();
    const late = now.at - voice.currentTime;   // เหลื่อมนิดเดียวเร่งให้ทัน เหลื่อมมากค่อยกระโดด
    if (!voice.seeking && Math.abs(late) > .2) voice.currentTime = now.at;
    voice.playbackRate = Math.abs(late) < .015 ? 1 : 1 + Math.min(.08, Math.max(-.08, late * 2));
    if (voice.paused) voice.play().catch(() => { });
  } else {
    voice.pause(); const to = now ? now.at : next.src / F;   // เตรียมไว้ก่อน ถึงคลิปแล้วเสียงออกทันที
    if (!voice.seeking && Math.abs(voice.currentTime - to) > .01) voice.currentTime = to;
  }
}
function loop() { if (song.paused) return; tick(); requestAnimationFrame(loop); }
function stop() { endFade(); $('#screen').classList.remove('playing'); song.pause(); voice.pause(); vids.forEach(v => v.pause()); $('#play').textContent = 'เล่น'; }
function seek(t) { song.currentTime = t; prepared = -1; tick(true); }
song.onseeked = () => tick(true);
vids.forEach(v => v.onloadeddata = () => tick(true)); // กรอบเบลอต้องรู้ขนาดวิดีโอก่อน
song.onended = () => stop();
$('#play').onclick = guard(async () => {
  if (editAreas) showAreas(false);
  if (!song.paused) { stop(); return tick(true); }
  const [a, b] = range(); if (song.currentTime < a || song.currentTime >= b - .05) song.currentTime = a;
  await song.play(); $('#screen').classList.add('playing'); $('#play').textContent = 'หยุด'; shown = -1; loop();
});
$('#scrub').oninput = e => { const [a, b] = range(), on = !song.paused; song.currentTime = a + (b - a) * Math.min(.9995, +e.target.value); prepared = -1; if (!on) tick(true); };
// เต็มจอ: เหลือแค่ภาพกับแถบเล่น นิ่งสักพักแถบจะหายไป
let idleTimer;
const wake = () => { const s = $('#stage'); s.classList.remove('idle'); clearTimeout(idleTimer); if (document.fullscreenElement) idleTimer = setTimeout(() => { if (!song.paused) s.classList.add('idle'); }, 2500); };
$('#full').onclick = guard(async () => { if (document.fullscreenElement) await document.exitFullscreen(); else await $('#stage').requestFullscreen(); });
$('#screen').ondblclick = e => { if (!e.target.closest('.blurbox') && P?.clips.length) $('#full').click(); };
$('#stage').onpointermove = $('#stage').onpointerdown = wake;
document.onfullscreenchange = () => { const on = !!document.fullscreenElement; $('#full').textContent = on ? 'ออกจากเต็มจอ' : 'เต็มจอ'; if (!on) document.body.append($('#toast')); wake(); setTimeout(() => { if (P && ready() && P.clips.length) tick(true); }, 60); };
// ลำโพง: ความดังตอนฟังในแอปเท่านั้น จำไว้ในเครื่อง ไม่บันทึกลงโปรเจกต์และไม่มีผลกับวิดีโอที่เรนเดอร์
let loud = localStorage.loud === undefined ? 100 : +localStorage.loud, muted = localStorage.muted === '1';
const speaker = () => muted ? 0 : loud / 100;
function drawSpeaker() {
  const now = muted ? 0 : loud; $('#volume').value = now; $('#speaker').dataset.level = now === 0 ? 0 : now < 50 ? 1 : 2;
  $('#mute').ariaPressed = now === 0; $('#mute').ariaLabel = now === 0 ? 'เปิดเสียงลำโพง' : 'ปิดเสียงลำโพง';
  localStorage.loud = loud; localStorage.muted = muted ? 1 : 0; if (sample) sample.volume = speaker();
}
$('#volume').oninput = e => { const v = +e.target.value; muted = v === 0; if (v) loud = v; drawSpeaker(); };
$('#mute').onclick = () => { muted = !muted; drawSpeaker(); };
$('#zoom').oninput = () => { if (ready() && P.clips.length) { drawTrack(); tick(true); } };
$('#track').onclick = e => { if (e.target.closest('#clips')) return; const t = range()[0] + (e.clientX - $('#track').getBoundingClientRect().left) / +$('#zoom').value; seek(t); select(shown); };

// ---------- แก้ไทม์ไลน์ ----------
const snapshot = () => structuredClone({ clips: P.clips, banned: P.banned, options: P.options });
async function commit(clips, banned = P.banned, options = P.options) {
  const before = snapshot();
  await api(`p/${P.id}/clips`, 'PUT', { clips, banned, options });
  undo.push(before); if (undo.length > 60) undo.shift();
  P.clips = clips; P.banned = banned; P.options = options; draw();
  // แก้แค่กรอบเบลอ: อยู่ที่เฟรมเดิม ไม่เด้งกลับต้นคลิป
  const o = before.clips[sel], n = clips[sel];
  if (!o || !n || mark(o) !== mark(n) || o.at !== n.at || nowClip() !== n) showClip();
}
function showClip() { if (song.paused) seek(range()[0] + P.clips[sel].at / fps() + .001); }
const askSwap = (clips, index, avoid = [], banned = P.banned) => api(`p/${P.id}/swap`, 'POST', { clips, index, avoid, banned });
// ฉากอื่นที่เข้ากับช่องนี้ เสนอหลายอันให้เลือก แทนการสุ่มทีละอัน
let ideas = [], ideasFor = '', whole = true;   // whole = กำลังเปลี่ยนทั้งเหตุการณ์
const ideaKey = () => { const [a, z] = whole ? eventSpan(sel) : [sel, sel + 1], c = P.clips[a], e = P.clips[z - 1]; return `${whole}:${c.at}:${e.at + e.frames}`; };
const segAt = (a, z) => {   // ท่อนเพลงที่ทับกับคลิปนี้มากสุด
  let best = null, most = 0; const d = P.options.lyric_offset;
  for (const g of P.ai_segs || []) { const o = Math.min(z, g.end + d) - Math.max(a, g.t + d); if (o > most) { best = g; most = o; } } return best;
};
function hideIdeas() { ideas = []; ideasFor = ''; $('#ideas').hidden = true; }
async function loadIdeas(more, all = whole) {
  whole = all; const c = P.clips[sel], a = eventSpan(sel)[0], own = whole ? P.clips[a].src : c.shot, id = x => whole ? x.src : x.shot, key = ideaKey();
  const seen = tried[key] = more ? tried[key] || [] : [own];
  const ask = avoid => api(`p/${P.id}/${whole ? 'events' : 'suggest'}`, 'POST', { clips: P.clips, index: sel, avoid });
  let got = await ask(seen); if (!got.length && more) { tried[key] = [own]; got = await ask([own]); }   // ดูครบแล้ว วนกลับไปชุดแรก
  if (!got.length) throw Error(whole ? 'ไม่เหลือเหตุการณ์อื่นที่ยาวพอ ลองเปลี่ยนเฉพาะคลิปนี้' : 'ไม่มีฉากอื่นที่ยาวพอสำหรับช่องนี้ ลองแบ่งคลิปก่อน');
  if (got.some(x => seen.includes(id(x)))) tried[key] = [own];
  tried[key].push(...got.map(id)); ideas = got; ideasFor = key; drawIdeas(); $('#ideas').scrollLeft = 0;
}
function drawIdeas() {
  const c = P.clips[sel]; $('#ideas').hidden = false;
  $('#ideas').replaceChildren(...ideas.map(x => {
    const parts = x.clips || [{ ...x, frames: c.frames }], n = parts.reduce((s, p) => s + p.frames, 0), about = P.ai_shots?.[parts[0].shot]?.d;
    const text = (x.fit >= .7 ? '★ ' : '') + `นาทีที่ ${clockText(x.src / fps(), 0)}` + (about ? ' ' + about : ''), pics = x.clips ? [.12, .5, .88] : [.5];
    const b = el('button', { className: 'idea' + (x.clips ? ' event' : '') + (x.src === (x.clips ? P.clips[eventSpan(sel)[0]].src : c.src) ? ' cur' : ''), title: text }, el('span', {}, ...pics.map(k => el('img', { src: thumb(x.src + n * k), alt: '' }))), el('small', { textContent: text }));
    b.onclick = single(async () => {
      const clips = [...P.clips];
      if (x.clips) { const [a, z] = eventSpan(sel), { fade } = clips[a]; clips.splice(a, z - a, ...x.clips.map((p, i) => i || !fade ? { ...p } : { ...p, fade })); sel = a; ideasFor = ''; const keep = ideas; await commit(clips); ideas = keep; ideasFor = ideaKey(); drawIdeas(); }
      else { const { noblur, doblur, boxes, sound, duck, ...keep } = clips[sel]; clips[sel] = { ...keep, shot: x.shot, src: x.src }; await commit(clips); }
    });
    return b;
  }), el('button', { textContent: 'ดูชุดอื่น', onclick: single(() => loadIdeas(true)) }), el('button', { className: 'quiet', textContent: 'ซ่อน', onclick: hideIdeas }));
}
$('#swap').onclick = single(() => { stop(); whole = true; return loadIdeas(ideasFor === ideaKey(), true); });
$('#swapone').onclick = single(() => { stop(); whole = false; return loadIdeas(ideasFor === ideaKey(), false); });
$('#more').onclick = () => { const m = $('#moretools'); m.hidden = !m.hidden; $('#more').ariaExpanded = !m.hidden; tick(true); };
$('#sound').onclick = single(async () => {
  stop(); const clips = [...P.clips], { sound, duck, ...c } = clips[sel];
  if (!sound) await needVoice();
  clips[sel] = sound ? c : { ...c, sound: 1, duck: .25 }; await commit(clips);
});
async function needVoice() {
  if (P.voice) return; const pid = P.id;
  toast('กำลังเตรียมเสียงจากวิดีโอ ทำแค่ครั้งแรก รอสักครู่'); await api(`p/${pid}/voice`, 'POST');
  for (;;) {
    await new Promise(r => setTimeout(r, 500)); if (P.id !== pid) throw Error('เปลี่ยนโปรเจกต์แล้ว');
    const n = await api('p/' + pid); if (n.jobs.voice?.state === 'running') continue;
    if (!n.voice) throw Error(n.jobs.voice?.error || 'เตรียมเสียงไม่สำเร็จ'); P.voice = true; $('#toast').hidden = true; return;
  }
}
for (const [id, k] of [['#voicelevel', 'sound'], ['#ducklevel', 'duck']]) $(id).onchange = single(async e => { const clips = [...P.clips]; clips[sel] = { ...clips[sel], [k]: +e.target.value }; await commit(clips); });
// บทพูดมักยาวกว่าหนึ่งคลิป: ให้คลิปถัดไปเล่นต่อจากเฟรมเดิมเลย ทั้งภาพและเสียง
$('#longer').onclick = single(async () => {
  stop(); const c = P.clips[sel], n = P.clips[sel + 1]; if (!n) throw Error('นี่คือคลิปสุดท้ายแล้ว');
  const from = c.src + c.frames, s = P.shots.findLast(s => s.a <= from && from < s.z); if (!s || from + n.frames > P.video.duration * fps()) throw Error('ฉากในอนิเมะจบตรงนี้แล้ว เล่นต่อไม่ได้');
  const clips = [...P.clips]; clips[sel + 1] = { at: n.at, frames: n.frames, shot: s.id, src: from, sound: c.sound, duck: c.duck };
  for (let i = 0; i < clips.length; i++) if (i !== sel + 1 && clips[i].src < from + n.frames && from < clips[i].src + clips[i].frames) clips[i] = await askSwap(clips, i);   // ภาพเดียวกันที่อยู่ที่อื่น
  sel++; await commit(clips);
});
$('#fade').onclick = single(async () => { stop(); const clips = [...P.clips], { fade, ...c } = clips[sel]; clips[sel] = fade ? c : { ...c, fade: Math.round(.5 * fps()) }; await commit(clips); });
$('#split').onclick = single(async () => {
  const c = P.clips[sel], F = fps(), a = range()[0], mid = c.at + c.frames / 2;
  const near = P.song.beats.map(t => Math.round((t - a) * F)).filter(f => f - c.at >= 5 && c.at + c.frames - f >= 5).sort((x, y) => Math.abs(x - mid) - Math.abs(y - mid))[0] ?? Math.round(mid);
  const n = near - c.at, clips = [...P.clips];
  const { boxes, noblur, doblur, sound, duck, fade, ...bare } = c;
  clips.splice(sel, 1, { ...c, frames: n }, { ...bare, at: near, frames: c.frames - n, src: c.src + n });
  clips[sel + 1] = await askSwap(clips, sel + 1); await commit(clips);
});
$('#merge').onclick = single(async () => {
  const c = P.clips[sel], s = shotOf(c), n = { ...c, frames: c.frames + P.clips[sel + 1].frames }, clips = [...P.clips];
  clips.splice(sel, 2, n);
  const flows = P.clips[sel + 1].src === c.src + c.frames, src = flows ? c.src : Math.min(c.src, s.z - 2 - n.frames);   // ต่อเนื่องกันในต้นฉบับอยู่แล้ว: รวมได้เลย
  if (src >= s.a) n.src = src; else clips[sel] = await askSwap(clips, sel);
  await commit(clips);
});
$('#ban').onclick = single(async () => {
  const id = P.clips[sel].shot, banned = [...new Set([...P.banned, id])]; let clips = [...P.clips];
  for (let i = 0; i < clips.length; i++) if (clips[i].shot === id) clips[i] = await askSwap(clips, i, [], banned);
  await commit(clips, banned);
});
$('#slip').oninput = e => { stop(); vids[front].currentTime = (+e.target.value + .3) / fps(); };
$('#slip').onchange = single(async e => { const clips = [...P.clips]; clips[sel] = { ...clips[sel], src: +e.target.value }; await commit(clips); });
$('#undo').onclick = single(async () => {
  const b = undo.at(-1); if (!b) return; stop();
  await api(`p/${P.id}/clips`, 'PUT', b); undo.pop(); Object.assign(P, b); fillOptions(); draw(); showClip();
});

// ---------- สั่งงาน เน้นฉาก เบลอซับ ----------
const inFocus = (s, [a, z]) => { const F = fps(), m = (s.a + s.z) / 2, f = (a + z) / 2 * F; return (a * F <= m && m <= z * F) || (s.a <= f && f < s.z); };
const starred = s => P.options.focus.some(r => inFocus(s, r));
const setOptions = async options => {
  if (P.clips.length) await commit(P.clips, P.banned, options); else { P.options = (await api(`p/${P.id}/options`, 'PUT', { options })).options; draw(); }
  // เติมเฉพาะช่องที่เปลี่ยน ค่าอื่นที่พิมพ์ค้างไว้จะไม่หาย
  const f = form.elements, keep = ['skips', 'start', 'end', 'lyric_offset', 'pace', 'order'].map(k => [k, f[k].value]); fillOptions(); keep.forEach(([k, v]) => f[k].value = v);
};
async function toggleStar(s) {
  const o = P.options, r = [Math.round(s.a / fps() * 10) / 10, Math.round(s.z / fps() * 10) / 10], on = starred(s);
  await setOptions({ ...o, focus: on ? o.focus.filter(x => !inFocus(s, x)) : [...o.focus, r] });
  toast(on ? 'เลิกเน้นฉากนี้แล้ว' : 'จำไว้แล้ว กด "จัดฉากใหม่" เพื่อย้ายฉากนี้ไปท่อนที่แรงที่สุด');
}
$('#star').onclick = single(() => toggleStar(shotOf(P.clips[sel])));
// บริเวณที่หาซับทั้งเรื่อง (บน/ล่าง) เปิดปิดได้ ปกติไม่โชว์กรอบ
const isTop = b => b.y + b.h / 2 < .5;
const toggleArea = (top, y, h) => single(async () => {
  const b = P.options.blur, has = b.some(x => isTop(x) === top);
  await setOptions({ ...P.options, blur: has ? b.filter(x => isTop(x) !== top) : [...b, { id: Math.max(0, ...b.map(x => x.id)) + 1, x: .02, y, w: .96, h }] });
});
$('#addlow').onclick = toggleArea(false, .78, .21); $('#addtop').onclick = toggleArea(true, .01, .19);
let editAreas = false;
const showAreas = on => { editAreas = on; $('#areas').textContent = on ? 'ปรับเสร็จแล้ว' : 'ปรับบริเวณที่หาซับ'; blurKey = ''; if (P?.clips.length) tick(true); };
$('#areas').onclick = () => { stop(); showAreas(!editAreas); };
// กรอบที่วางเอง อยู่เฉพาะคลิปนั้น
let lastBox = { x: .25, y: .8, w: .5, h: .16 };
$('#addbox').onclick = single(async () => {
  stop(); showAreas(false);
  const c = P.clips[sel], old = c.boxes || []; if (old.length >= 8) throw Error('คลิปนี้มีกรอบเบลอครบ 8 กรอบแล้ว');
  const { x, y, w, h } = lastBox, clips = [...P.clips]; clips[sel] = { ...c, boxes: [...old, { id: Math.max(0, ...old.map(b => b.id)) + 1, x, y, w, h }] }; await commit(clips);
});
$('#bluroff').onclick = single(async () => {
  const { noblur, doblur, ...c } = P.clips[sel], clips = [...P.clips];
  clips[sel] = noblur || doblur ? c : { ...c, noblur: P.options.blur.map(b => b.id) }; await commit(clips);
});
$('#command').onsubmit = async e => {
  e.preventDefault(); const text = $('#say').value.trim(); if (!text) return;
  let action;
  await single(async () => {
    const r = await api(`p/${P.id}/command`, 'POST', { text, options: readOptions(), clip: sel });
    if (r.options && r.replan && P.clips.length) await planWith(r.options);
    else if (r.options && !r.action && JSON.stringify([r.options.blur, r.options.blur_auto]) !== JSON.stringify([P.options.blur, P.options.blur_auto])) await setOptions({ ...P.options, blur: r.options.blur, blur_auto: r.options.blur_auto });
    else if (r.options && r.replan) { P.options = (await api(`p/${P.id}/options`, 'PUT', { options: r.options })).options; fillOptions(); draw(); }
    action = r.action; $('#reply').textContent = r.reply; if (r.options) $('#say').value = '';
  })();
  if (action && !(action === 'bluroff' && P.clips[sel].noblur) && !(action === 'soundoff' && !P.clips[sel].sound) && !(action === 'sound' && P.clips[sel].sound)) $('#' + action.replace('soundoff', 'sound')).click();
};
// การหาซับอัตโนมัติในแต่ละคลิป: auto = ตามที่ตรวจเจอ, off = ปิด, on = มาจากงานเวอร์ชันเก่า
let subs = null, subsKey = '';
const blurMode = (c, id) => c.noblur?.includes(id) ? 'off' : c.doblur?.includes(id) ? 'on' : 'auto';
const spans = id => P.options.blur_auto && subs ? subs[id] || [] : null;   // null = ยังไม่รู้ หรือเบลอตลอด
const nowFrame = c => Math.floor(c.src + Math.min(c.frames - 1, Math.max(0, (song.currentTime - range()[0]) * fps() - c.at)) + .01);
// บริเวณที่ต้องเบลอในเฟรมนี้ [x, y, w, h] เทียบกับทั้งภาพ
function blurAreas(c, b, f) {
  const m = blurMode(c, b.id), s = spans(b.id); if (m === 'off') return [];
  return m === 'on' || !s ? [[b.x, b.y, b.w, b.h]] : s.filter(([a, z]) => a <= f && f < z).map(r => r.slice(2));
}
const hasSub = (c, id) => { const s = spans(id); return !s || s.some(([a, z]) => a < c.src + c.frames && z > c.src); };
async function loadSubs() {
  const o = P.options, need = ready() && P.clips.length && o.blur.length && o.blur_auto, key = need ? P.id + P.files.video + P.video.duration + JSON.stringify(o.blur) : '';
  if (key !== subsKey) {
    subsKey = key; if (!need) subs = null;
    if (need) try {
      const r = await api(`p/${P.id}/subs`); if (subsKey !== key) return;
      subs = r.boxes; if (!subs) { subsKey = ''; if (r.error) toast(r.error); else if (P.jobs.subs?.state !== 'running') poll(); }
    } catch (e) { subsKey = ''; toast(e.message); }
    if (P.clips.length) tick(true);
  }
  drawBlurHint();
}
function drawBlurHint() {
  const o = P.options, j = P.jobs.subs;
  $('#blurwhen').hidden = $('#areas').hidden = !o.blur.length; if (!o.blur.length) editAreas = false;
  $('#addlow').ariaPressed = o.blur.some(b => !isTop(b)); $('#addtop').ariaPressed = o.blur.some(isTop);
  $('#blurhint').textContent = !o.blur.length ? 'กดเลือกตำแหน่งที่มีซับฝังในภาพ แอปจะหาและเบลอให้เอง' : !o.blur_auto ? '' : j?.state === 'running' ? `กำลังหาซับ ${Math.round(j.progress * 100)}%` : subs ? `เจอซับใน ${P.clips.filter(c => o.blur.some(b => hasSub(c, b.id))).length} จาก ${P.clips.length} คลิป` : '';
}
for (const r of form.elements.blur_auto) r.onchange = single(async () => { try { await setOptions({ ...P.options, blur_auto: !!form.elements.blur_auto.value }); } finally { form.elements.blur_auto.value = P.options.blur_auto ? '1' : ''; } });

let drag = null, blurKey = '';
const picture = () => { const v = vids[front], W = $('#screen').clientWidth, H = $('#screen').clientHeight, k = Math.min(W / v.videoWidth, H / v.videoHeight); return [v.videoWidth * k, v.videoHeight * k, W, H]; };
const nowClip = () => P.clips[clipAt((song.currentTime - range()[0]) * fps())];
function placeBlur(c) {
  const host = $('#blurs'), show = c && vids[front].videoWidth, paused = song.paused;
  const live = (k, b) => drag && drag.key === k + b.id ? drag.box : b;
  const own = show ? (c.boxes || []).map(b => live('c', b)) : [], areas = show ? P.options.blur.map(b => live('g', b)) : [], at = show ? nowFrame(c) : 0;
  const veils = [...own.map(b => [b.x, b.y, b.w, b.h]), ...areas.flatMap(b => blurAreas(c, b, at))];
  const frames = !paused ? [] : [...own.map(b => ['c', b]), ...(editAreas ? areas.map(b => ['g', b]) : [])];
  const [w, h, W, H] = show ? picture() : [0, 0, 0, 0], key = JSON.stringify([veils, frames, W, H, w]);
  if (key === blurKey) return; blurKey = key;
  const put = (n, x, y, bw, bh) => Object.assign(n.style, { left: (W - w) / 2 + x * w + 'px', top: (H - h) / 2 + y * h + 'px', width: bw * w + 'px', height: bh * h + 'px' });
  host.style.setProperty('--b', h / 60 + 'px'); host.style.setProperty('--soft', h / 120 + 'px');
  host.querySelectorAll('.veil').forEach(n => n.remove());
  for (const v of veils) { const n = el('div', { className: 'veil' }); put(n, ...v); host.prepend(n); }
  // ใช้กล่องเดิมซ้ำ การลากจะได้ไม่สะดุด
  const boxes = [...host.querySelectorAll('.blurbox')];
  for (const n of boxes) if (!frames.some(([k, b]) => k + b.id === n.dataset.key)) n.remove();
  for (const [k, b] of frames) { let n = boxes.find(x => x.dataset.key === k + b.id); if (!n) { n = blurBox(k, b.id); host.append(n); } put(n, b.x, b.y, b.w, b.h); }
}
function blurBox(kind, id) {
  const mine = kind === 'c', del = el('button', { textContent: 'ลบ' }), n = el('div', { className: 'blurbox' + (mine ? '' : ' area'), title: 'ลากเพื่อย้าย ลากมุมขวาล่างเพื่อปรับขนาด' }, el('em', { textContent: mine ? 'เฉพาะคลิปนี้' : 'บริเวณที่หาซับ ใช้ทุกคลิป' }), del, el('i'));
  n.dataset.key = kind + id;
  const list = () => (mine ? nowClip().boxes : P.options.blur) || [];
  const store = async boxes => {
    if (!mine) return commit(P.clips, P.banned, { ...P.options, blur: boxes });
    const i = P.clips.indexOf(nowClip()), clips = [...P.clips], { boxes: _, ...c } = clips[i]; clips[i] = boxes.length ? { ...c, boxes } : c; sel = i; await commit(clips);
  };
  del.onclick = single(() => store(list().filter(b => b.id !== id)));
  n.onpointerdown = e => { if (busy || e.button || e.target.tagName === 'BUTTON') return; e.preventDefault(); n.setPointerCapture(e.pointerId); const from = list().find(b => b.id === id); if (from) drag = { key: kind + id, x: e.clientX, y: e.clientY, from, box: from, size: e.target.tagName === 'I' }; };
  n.onpointermove = e => {
    if (!drag) return; const [w, h] = picture(), dx = (e.clientX - drag.x) / w, dy = (e.clientY - drag.y) / h, f = drag.from, fit = (v, a, z) => Math.min(z, Math.max(a, v));
    drag.box = drag.size ? { ...f, w: fit(f.w + dx, .05, 1 - f.x), h: fit(f.h + dy, .04, 1 - f.y) } : { ...f, x: fit(f.x + dx, 0, 1 - f.w), y: fit(f.y + dy, 0, 1 - f.h) };
    placeBlur(nowClip());
  };
  n.onpointerup = n.onpointercancel = single(async () => { const d = drag; if (!d) return; try { if (d.box !== d.from) { if (mine) lastBox = d.box; await store(list().map(b => b.id === id ? d.box : b)); } } finally { drag = null; tick(true); } });
  return n;
}
window.onresize = () => { if (P && ready() && P.clips.length) tick(true); };

// ---------- คลังฉาก ----------
function drawGallery() {
  const c = P.clips[sel], used = {}; P.clips.forEach(x => used[x.shot] = (used[x.shot] || 0) + 1);
  $('#shots').replaceChildren(...P.shots.filter(s => !$('#unused').checked || !used[s.id]).map(s => {
    const off = P.banned.includes(s.id), short = s.z - s.a - 2 < c.frames;
    const pick = el('button', { className: `shot${s.id === c.shot ? ' cur' : ''}${short || off ? ' short' : ''}`, disabled: short || off, ariaLabel: `ฉากนาทีที่ ${clockText(s.a / fps(), 0)}` }, el('img', { loading: 'lazy', alt: '', src: thumb((s.a + s.z) / 2) }));
    pick.onclick = single(async () => { const clips = [...P.clips]; const { noblur, doblur, boxes, sound, duck, ...keep } = c; clips[sel] = { ...keep, shot: s.id, src: Math.min(s.a + 2, s.z - c.frames) }; await commit(clips); $('#gallery').close(); });
    const info = el('p', {}, el('span', { textContent: `${clockText(s.a / fps(), 0)} · ${((s.z - s.a) / fps()).toFixed(1)} วิ${used[s.id] ? ' · ใช้แล้ว' : ''}` }));
    if (off) info.append(el('button', { textContent: 'ใช้ได้อีก', onclick: single(async () => { await commit(P.clips, P.banned.filter(x => x !== s.id)); drawGallery(); }) }));
    const on = starred(s);
    info.append(el('button', { textContent: on ? '★ เน้นอยู่' : '☆ เน้น', className: on ? 'on' : '', onclick: single(async () => { await toggleStar(s); const y = $('#shots').scrollTop; drawGallery(); $('#shots').scrollTop = y; }) }));
    return el('div', {}, pick, info);
  }));
}
$('#pick').onclick = () => { stop(); drawGallery(); $('#gallery').showModal(); $('#shots .cur')?.scrollIntoView({ block: 'center' }); };
$('#unused').onchange = drawGallery;
$('#closegallery').onclick = () => $('#gallery').close();

// ---------- เรนเดอร์และคีย์ลัด ----------
$('#render').onclick = single(async () => { stop(); await api(`p/${P.id}/render`, 'POST', { height: +$('#height').value }); poll(); });
$('#cancel').onclick = guard(() => api(`p/${P.id}/cancel/${P.jobs.render?.state === 'running' ? 'render' : P.jobs.ai?.state === 'running' ? 'ai' : 'hear'}`, 'POST'));
document.onkeydown = e => {
  if (e.target.matches('input:not([type=range],[type=radio],[type=checkbox]),select') || $('#gallery').open || document.querySelector('dialog[open]') || !P?.clips.length) return;
  if (e.code === 'KeyM' && !e.ctrlKey && !e.metaKey && !e.altKey) $('#mute').click();
  else if (e.code === 'Space') { e.preventDefault(); if (!e.repeat) $('#play').click(); }
  else if ((e.ctrlKey || e.metaKey) && e.code === 'KeyZ') { e.preventDefault(); $('#undo').click(); }
  else if (e.ctrlKey || e.metaKey || e.altKey || e.target.matches('input')) return;
  else if (e.code === 'KeyR') $('#swap').click();
  else if (e.code === 'KeyF') $('#full').click();
  else if (e.code === 'ArrowLeft' || e.code === 'ArrowRight') { e.preventDefault(); stop(); select(Math.min(P.clips.length - 1, Math.max(0, sel + (e.code === 'ArrowLeft' ? -1 : 1)))); showClip(); $('#clips .sel').scrollIntoView({ inline: 'nearest', block: 'nearest' }); }
};
document.onkeyup = e => { if (e.code === 'Space' && e.target.matches('button') && P?.clips.length && !document.querySelector('dialog[open]')) e.preventDefault(); };
// ---------- AI ----------
let hasKey = false;
function drawAI() {
  drawMoments();
  const on = P.jobs.ai?.state === 'running', done = P.ai_segs?.length;
  $('#aiopen').textContent = on ? 'AI กำลังทำงาน' : done ? 'ให้ AI ดูใหม่' : 'ให้ AI ช่วยดู';
  $('#aihint').textContent = !done ? 'ใช้ Gemini แบบฟรีได้ ต้องมี key ของตัวเอง' : P.ai_stale ? 'เนื้อเพลงหรือคำแปลเปลี่ยนแล้ว ให้ AI ดูใหม่จะตรงขึ้น' : 'AI ดูแล้ว กดจัดฉากใหม่เพื่อใช้ผล';
  $('#keybox').hidden = hasKey; $('#keyok').hidden = !hasKey;
  $('#aigo').disabled = !hasKey || !ready() || on;
  $('#ainote').textContent = on ? 'กำลังทำงานอยู่' : !hasKey ? 'ใส่ key ก่อน' : !ready() ? 'รอวิเคราะห์วิดีโอและเพลงให้เสร็จก่อน' : !P.lyrics.length ? 'ยังไม่มีเนื้อเพลงที่มีเวลา AI จะรู้แค่ภาพรวม ใส่หรือเคาะเนื้อเพลงก่อนจะตรงกว่ามาก' : '';
}
$('#aiopen').onclick = guard(async () => { stop(); hasKey = (await api('key')).has; $('#translation').value = P.translation || ''; drawAI(); $('#ai').showModal(); });
$('#aiclose').onclick = () => $('#ai').close();
$('#keysave').onclick = single(async () => { hasKey = (await api('key', 'PUT', { key: $('#key').value })).has; $('#key').value = ''; drawAI(); toast('บันทึก key แล้ว'); });
$('#keydrop').onclick = single(async () => { if (!confirm('ลบ key ออกจากเครื่องนี้ไหม?')) return; hasKey = (await api('key', 'DELETE')).has; drawAI(); });
$('#aigo').onclick = single(async () => { await api(`p/${P.id}/ai`, 'POST', { translation: $('#translation').value }); $('#ai').close(); poll(); });

// ---------- บทพูดที่ควรเปิดเสียง ----------
let sample = null, momentsKey = '';
const hush = () => { sample?.pause(); sample = null; $('#moments .on')?.classList.remove('on'); };
function drawMoments() {
  const on = P.jobs.hear?.state === 'running', list = P.ai_moments;
  $('#heargo').textContent = list ? 'ให้ AI ฟังใหม่' : 'ให้ AI ฟังทั้งตอน'; $('#heargo').disabled = on || !hasKey || !ready();
  $('#hearnote').textContent = on ? `กำลังฟัง ${Math.round(P.jobs.hear.progress * 100)}%${P.jobs.hear.note ? ' · ' + P.jobs.hear.note : ''}` : !hasKey ? 'ใส่ key ของ Gemini ที่ปุ่ม "ให้ AI ช่วยดู" ก่อน' : !ready() ? 'รอวิเคราะห์วิดีโอและเพลงให้เสร็จก่อน' : list && !list.length ? 'ไม่เจอบทพูดที่เด่นพอ ลองให้ฟังใหม่ หรือเปิดเสียงคลิปเองได้' : list && !P.clips.length ? 'กดจัดฉากก่อน แล้วค่อยใส่บทพูด' : '';
  const key = P.id + JSON.stringify(list) + P.clips.length + P.options.lyric_offset + P.options.start; if (key === momentsKey) return; momentsKey = key; hush();
  $('#moments').replaceChildren(...(list || []).map(m => {
    const [a, b] = range(), at = Math.min(b, Math.max(a, m.at + P.options.lyric_offset)), small = el('small');
    const time = () => { small.textContent = `นาทีที่ ${clockText(m.start, 1)} ยาว ${(m.end - m.start).toFixed(1)} วินาที · ${m.why}`; }; time();
    const nudge = (k, d, label, title) => el('button', { textContent: label, title, className: 'quiet', onclick: () => { const v = Math.round((m[k] + d) * 100) / 100; if (v < 0 || v > P.video.duration || (k === 'start' ? m.end - v : v - m.start) < 1) return; m[k] = v; time(); listen(m, play); } });
    const play = el('button', { textContent: 'ฟัง', onclick: () => listen(m, play) });
    return el('li', {}, el('img', { alt: '', src: thumb((m.start + m.end) / 2 * fps()) }), el('div', {}, el('p', { className: 'quote', textContent: m.quote }), el('p', { textContent: m.thai }), small,
      el('div', { className: 'row' }, play, el('button', { textContent: `ใส่ที่ ${clockText(at - a, 0)} ตามที่แนะนำ`, disabled: !P.clips.length, onclick: single(() => placeMoment(m, nearestClip(at - a))) }), el('button', { textContent: `ใส่ที่คลิปที่เลือกอยู่`, disabled: !P.clips.length, onclick: single(() => placeMoment(m, sel)) })),
      el('div', { className: 'row' }, nudge('start', -.3, 'เริ่มเร็วขึ้น', 'ถ้าต้นประโยคขาด'), nudge('start', .3, 'เริ่มช้าลง', 'ถ้าติดเสียงก่อนหน้า'), nudge('end', -.3, 'จบเร็วขึ้น', 'ถ้าติดเสียงถัดไป'), nudge('end', .3, 'จบช้าลง', 'ถ้าท้ายประโยคขาด'))));
  }));
}
const nearestClip = t => P.clips.reduce((best, c, i) => Math.abs(c.at / fps() - t) < Math.abs(P.clips[best].at / fps() - t) ? i : best, 0);
function listen(m, button) {
  const again = button.classList.contains('on') && sample && !sample.paused && sample.from === m.start && sample.to === m.end; hush(); if (again) return;
  const s = sample = new Audio(`/media/${P.id}/voice.m4a?v=${encodeURIComponent(P.files.video + P.files.song)}`); s.volume = speaker(); s.from = m.start; s.to = m.end; s.currentTime = m.start; button.classList.add('on');
  s.ontimeupdate = () => { if (s.currentTime >= m.end) { s.pause(); if (sample === s) hush(); } }; s.play().catch(() => toast('เปิดเสียงไม่ได้'));
}
// วางบทพูดต่อเนื่องทั้งภาพและเสียง เริ่มที่คลิปที่ i กินกี่คลิปก็ได้จนจบประโยค
async function placeMoment(m, i) {
  hush(); stop(); const F = fps(), from = Math.round(m.start * F), need = Math.ceil((m.end - m.start) * F), clips = [...P.clips];
  while (i > 0 && total() - clips[i].at < need) i--;
  if (total() - clips[i].at < need) throw Error('เพลงช่วงที่เลือกสั้นกว่าบทพูดนี้');
  const first = i; let got = 0;
  for (; got < need; i++) {
    const c = clips[i], src = from + got, s = P.shots.findLast(s => s.a <= src && src < s.z); let n = c.frames;
    if (!s) throw Error('ภาพบางช่วงของบทพูดนี้มืดหรือนิ่งจนใช้ไม่ได้ ลองกดเริ่มเร็วขึ้นหรือช้าลง');
    if (got + n - need > 1.2 * F) {   // บทจบกลางคลิป: ที่เหลือคืนให้ฉากเดิม ตัดตรงบีต
      const low = c.at + need - got, a = range()[0], cut = P.song.beats.map(t => Math.round((t - a) * F)).find(f => f >= low && c.at + c.frames - f >= .8 * F) ?? low;
      n = cut - c.at; const { sound, duck, fade, ...rest } = c; clips.splice(i + 1, 0, { ...rest, at: cut, frames: c.frames - n, src: c.src + n });
    }
    clips[i] = { at: c.at, frames: n, shot: s.id, src, sound: 1, duck: .25 }; got += n;
  }
  if (from + got > P.video.duration * F) throw Error('บทพูดนี้อยู่ท้ายวิดีโอเกินไป');
  for (let k = 0; k < clips.length; k++) if ((k < first || k >= i) && clips[k].src < from + got && from < clips[k].src + clips[k].frames) clips[k] = await askSwap(clips, k);   // ภาพเดียวกันที่อยู่ที่อื่น
  sel = first; await commit(clips); $('#hear').close(); $('#clips .sel')?.scrollIntoView({ inline: 'center', block: 'nearest' }); toast('ใส่บทพูดแล้ว กดเล่นฟังได้เลย ถ้าไม่ชอบกดย้อนกลับ');
}
$('#hearopen').onclick = guard(async () => { stop(); hasKey = (await api('key')).has; drawAI(); $('#hear').showModal(); });
$('#hearclose').onclick = () => $('#hear').close();
$('#hear').onclose = hush;
$('#heargo').onclick = single(async () => { hush(); await api(`p/${P.id}/hear`, 'POST'); poll(); });

// ---------- เคาะเวลาเนื้อเพลง ----------
let tapRows = [], tapAt = 0, tapKey = '';
const tapSong = $('#tapsong');
const tapStage = play => { $('#tapwrite').hidden = play; $('#tapplay').hidden = !play; if (!play) tapSong.pause(); };
const tapDraft = () => { localStorage[tapKey] = JSON.stringify(tapRows); };
function openTap() {
  stop(); tapKey = 'tap-' + P.id + P.files.song;
  // งานที่เคาะค้างไว้มาก่อน ถ้าไม่มีค่อยใช้เนื้อเพลงที่บันทึกแล้ว
  try { tapRows = JSON.parse(localStorage[tapKey]); } catch { tapRows = P.lyrics.map((l, i) => ({ text: l.text, t: l.t, end: P.lyrics[i + 1] && l.end >= P.lyrics[i + 1].t - .01 ? null : l.end })); }
  $('#taptext').value = tapRows.map(r => r.text).join('\n');
  const src = `/media/${P.id}/song.wav?v=${encodeURIComponent(P.files.song + P.song.duration)}`; if (tapSong.getAttribute('src') !== src) tapSong.src = src;
  const first = tapRows.findIndex(r => r.t == null); tapAt = first < 0 ? tapRows.length : first;
  tapStage(tapRows.length > 0); drawTap(); $('#tap').showModal();
  if (tapRows.length) $('#tapmark').focus(); else $('#taptext').focus();
}
$('#tapgo').onclick = guard(async () => {
  const text = $('#taptext').value;
  if (/^\s*\[\d+:\d/m.test(text) || text.includes('-->')) {   // วางไฟล์ที่มีเวลาอยู่แล้ว ใช้ได้เลย
    const r = await fetch(`/api/p/${P.id}/file/lyrics?name=pasted.lrc`, { method: 'PUT', body: text }), j = await r.json(); if (!r.ok) throw Error(j.error);
    delete localStorage[tapKey]; P = j; $('#tap').close(); draw(); return toast('เนื้อเพลงนี้มีเวลาอยู่แล้ว ใช้ได้เลยไม่ต้องเคาะ');
  }
  const lines = text.split('\n').map(s => s.trim()).filter(s => s && !/^[\[(【][^\])】]*[\])】]$/.test(s)); if (!lines.length) throw Error('วางเนื้อเพลงก่อน บรรทัดละหนึ่งประโยค');
  // เทียบจากหัวและท้าย แทรกหรือลบบรรทัดกลางเพลงแล้วเวลาที่เหลือไม่หาย
  const old = tapRows; let a = 0, z = 0;
  while (a < lines.length && a < old.length && old[a].text === lines[a]) a++;
  while (z < lines.length - a && z < old.length - a && old.at(-1 - z).text === lines.at(-1 - z)) z++;
  tapRows = lines.map((text, i) => i < a ? old[i] : i >= lines.length - z ? old[i - lines.length + old.length] : lines.length === old.length ? { ...old[i], text } : { text, t: null, end: null });
  const first = tapRows.findIndex(r => r.t == null); tapAt = first < 0 ? tapRows.length : first;
  tapDraft(); tapStage(true); drawTap(); if (tapAt) tapSong.currentTime = Math.max(0, (tapRows[tapAt - 1].t ?? 0) - 1); $('#tapmark').focus();
});
$('#tapedit').onclick = () => { $('#taptext').value = tapRows.map(r => r.text).join('\n'); tapStage(false); $('#taptext').focus(); };
function drawTap() {
  $('#taplines').replaceChildren(...tapRows.map((r, i) => {
    const n = el('li', { className: i === tapAt ? 'next' : '' }, el('time', { textContent: r.t == null ? '–' : clockText(r.t, 2) }), el('p', { textContent: r.text }));
    if (r.t != null) for (const [d, label] of [[-.1, '-0.1'], [.1, '+0.1']]) n.append(el('button', { textContent: label, title: 'เลื่อนเวลาบรรทัดนี้', onclick: e => { e.stopPropagation(); r.t = Math.max(0, Math.round((r.t + d) * 100) / 100); tapDraft(); const y = $('#taplines').scrollTop; drawTap(); $('#taplines').scrollTop = y; } }));
    n.onclick = () => { tapAt = i; const t = r.t ?? tapRows.slice(0, i).findLast(x => x.t != null)?.t; if (t != null) tapSong.currentTime = Math.max(0, t - 2); drawTap(); $('#tapmark').focus(); };
    return n;
  }));
  const done = tapRows.filter(r => r.t != null).length;
  $('#tapcount').textContent = `เคาะแล้ว ${done} จาก ${tapRows.length} บรรทัด`; $('#tapsave').disabled = !done; $('#tapmark').disabled = tapAt >= tapRows.length; $('#tapback').disabled = tapAt === 0; $('#tapend').disabled = !tapRows[tapAt - 1];
  $('#taplines .next')?.scrollIntoView({ block: 'center' });
}
const tapPlay = () => tapSong.play().catch(() => toast('เปิดเพลงไม่ได้'));
$('#tapmark').onclick = () => {
  if (tapSong.paused) return tapPlay();   // กดครั้งแรกคือเริ่มเพลง
  if (tapAt >= tapRows.length) return;
  Object.assign(tapRows[tapAt], { t: Math.round(tapSong.currentTime * 100) / 100, end: null }); tapAt++; tapDraft(); drawTap();
};
$('#tapend').onclick = () => { const r = tapRows[tapAt - 1]; if (r?.t != null && tapSong.currentTime > r.t + .2) { r.end = Math.round(tapSong.currentTime * 100) / 100; tapDraft(); toast('จดเวลาจบประโยคแล้ว'); } };
$('#tapback').onclick = () => { if (!tapAt) return; tapAt--; const r = tapRows[tapAt], t = r.t; r.t = r.end = null; if (t != null) tapSong.currentTime = Math.max(0, t - 2); tapDraft(); drawTap(); };
$('#taprate').onchange = e => { tapSong.playbackRate = +e.target.value; $('#tapmark').focus(); };
tapSong.ontimeupdate = () => { const t = tapSong.currentTime, now = tapRows.findLastIndex(r => r.t != null && r.t <= t); [...$('#taplines').children].forEach((n, i) => n.classList.toggle('now', i === now)); };
$('#tapsave').onclick = single(async () => {
  const rows = tapRows.filter(r => r.t != null); if (rows.some((r, i) => i && r.t <= rows[i - 1].t)) throw Error('มีบรรทัดที่เวลาสลับกัน ลองเคาะบรรทัดนั้นใหม่');
  const out = rows.map((r, i) => { const next = rows[i + 1]?.t ?? P.song.duration; return { text: r.text, t: r.t, end: Math.max(r.t + .1, Math.min(r.end ?? r.t + 8, next)) }; });
  P = await api(`p/${P.id}/lyrics`, 'PUT', { rows: out }); if (rows.length === tapRows.length) delete localStorage[tapKey]; $('#tap').close(); draw(); toast(P.clips.length ? 'บันทึกแล้ว กด "จัดฉากใหม่" เพื่อให้คัตตรงกับเนื้อเพลง' : 'บันทึกเนื้อเพลงแล้ว');
});
$('#tapclose').onclick = () => $('#tap').close();
$('#tap').onclose = () => tapSong.pause();
$('#tap').addEventListener('keydown', e => {
  if ($('#tapplay').hidden || e.target.matches('select')) return;
  const b = { Space: '#tapmark', Enter: '#tapend', Backspace: '#tapback' }[e.code]; if (!b) return;
  e.preventDefault(); e.stopPropagation(); if (!e.repeat) $(b).click();
}, true);
$('#tap').addEventListener('keyup', e => { if (e.code === 'Space' && !$('#tapplay').hidden) e.preventDefault(); }, true);

window.ondragover = window.ondrop = e => e.preventDefault();

// ---------- อัปเดต ----------
guard(async () => {
  const u = await api('update'); $('#version').textContent = 'v' + u.current;
  if (u.latest) { $('#updatetext').textContent = `มีเวอร์ชันใหม่ ${u.latest} งานที่ทำไว้จะยังอยู่ครบ`; $('#update').hidden = false; }
})();
$('#updatenow').onclick = guard(async () => {
  const b = $('#updatenow'), old = await api('ping'); b.disabled = true; stop();
  try {
    $('#updatetext').textContent = 'กำลังโหลดเวอร์ชันใหม่…'; await api('update', 'POST');
    $('#updatetext').textContent = 'กำลังติดตั้ง อย่าเพิ่งปิดหน้าต่างนี้';
    for (let i = 0; i < 300; i++) {
      await new Promise(r => setTimeout(r, 1000));
      const n = await fetch('/api/ping').then(r => r.json()).catch(() => null);
      if (n && n.run !== old.run) { sessionStorage.note = n.version === old.version ? 'อัปเดตไม่สำเร็จ คืนเวอร์ชันเดิมให้แล้ว' : `อัปเดตเป็น ${n.version} แล้ว`; return location.reload(); }
    }
    throw Error('อัปเดตนานผิดปกติ ลองปิดแล้วเปิดแอปใหม่');
  } catch (e) { $('#updatetext').textContent = 'อัปเดตไม่สำเร็จ'; b.disabled = false; throw e; }
});
if (sessionStorage.note) { toast(sessionStorage.note); sessionStorage.removeItem('note'); }

new EventSource('/api/alive'); // ปิดหน้าต่างแล้วโปรแกรมปิดตาม

drawSpeaker(); route();

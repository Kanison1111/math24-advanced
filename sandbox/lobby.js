'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const createForm = $('create-form');
  const difficulty = {easy: 'ง่าย', medium: 'ปานกลาง', hard: 'ยาก', mixed: 'ผสม'};
  const messages = {
    already_in_room: 'คุณอยู่ในห้องแล้ว',
    invalid_input: 'ตรวจสอบชื่อ รหัสห้อง และการตั้งค่าอีกครั้ง',
    invalid_state: 'ห้องเปลี่ยนสถานะแล้ว',
    owner_only: 'เฉพาะเจ้าของห้องที่ทำรายการนี้ได้',
    players_unready: 'ต้องมีผู้แข่งขันอย่างน้อยสองคนและพร้อมทุกคน',
    rate_limited: 'ส่งคำขอบ่อยเกินไป กรุณารอสักครู่แล้วลองใหม่',
    room_unavailable: 'เข้าถึงห้องไม่ได้ กรุณาตรวจรหัสหรือสอบถามเจ้าของห้อง',
    session_required: 'เซสชันหมดอายุ กรุณาเข้าห้องอีกครั้ง',
  };
  let room = null;
  let busy = false;
  let synchronization;
  let connected = false;
  let reconnectUntil = 0;
  let pollTimer;

  function setText(id, text) {
    if ($(id).textContent !== text) $(id).textContent = text;
  }

  function showForm(name, focus) {
    for (const tab of ['create', 'join']) {
      $(tab + '-panel').hidden = tab !== name;
      if (tab === name) $(tab + '-tab').setAttribute('aria-current', 'page');
      else $(tab + '-tab').removeAttribute('aria-current');
    }
    if (focus) $(name + '-title').focus();
  }

  function row(label, status) {
    const item = document.createElement('li');
    for (const text of [label, status]) {
      const cell = document.createElement('span');
      cell.textContent = text;
      item.append(cell);
    }
    return item;
  }

  function controls() {
    for (const action of ['create', 'join', 'ready', 'finish', 'leave', 'confirm-leave']) {
      $(action).disabled = busy || !connected;
    }
    $('start').disabled = busy || !connected || !room?.canStart;
  }

  function render(next) {
    const previous = room;
    room = next;
    $('setup').hidden = !!room;
    $('lobby').hidden = !room;
    if (!room && previous) {
      $('leave-dialog').close();
      $('members').replaceChildren();
      $('results').replaceChildren();
      showForm('create', true);
    }
    if (room) {
      const me = room.members.find(member => member.self);
      const waiting = room.phase === 'waiting';
      const level = room.difficulty === 'mixed' ? 'ผสม ' + room.mix.join('/') : difficulty[room.difficulty];
      setText('lobby-title', room.name);
      setText('lobby-code', room.code);
      setText('rules', [
        room.count + ' ข้อ', room.duration + ' นาที',
        room.mode === 'basic' ? 'พื้นฐาน' : 'ขั้นสูง', level,
        room.ranking === 'live' ? 'อันดับสด' : 'อันดับหลังจบ',
      ].join(' · '));
      $('members').replaceChildren(...room.members.map(member => {
        const label = [member.name, member.owner && 'เจ้าของห้อง', member.self && 'คุณ'].filter(Boolean);
        return row(label.join(' · '), member.observer ? 'ผู้ดูการแข่งขัน' : member.ready ? 'พร้อม' : 'ยังไม่พร้อม');
      }));
      $('ready').hidden = !waiting || me.observer;
      setText('ready', me.ready ? 'ยกเลิกพร้อม' : 'พร้อมแข่งขัน');
      $('start').hidden = !waiting || !room.owner;
      $('finish').hidden = room.phase !== 'running' || !room.owner;
      setText('phase', waiting
        ? room.canStart ? 'ผู้แข่งขันพร้อมแล้ว' : 'รอผู้แข่งขันอย่างน้อยสองคน และให้ทุกคนกดพร้อม'
        : room.phase === 'running' ? 'กำลังแข่งขันรอบทดสอบ' : 'จบรอบทดสอบแล้ว');
      $('results').hidden = !room.results?.length;
      $('results').replaceChildren(...(room.results || []).map(result => row(
        result.name, result.score + ' คะแนน · ถูก ' + result.solved + ' ข้อ',
      )));
      setText('results-status', waiting ? '' : room.results === null
        ? 'ซ่อนคะแนนและอันดับจนกว่าจะจบการแข่งขัน'
        : room.results.length ? 'ผลการแข่งขัน' : 'รอบนี้ยังไม่มีคะแนน');
      if (previous?.id !== room.id) $('lobby-title').focus();
    }
    controls();
  }

  async function request(action, body) {
    const options = {cache: 'no-store', signal: AbortSignal.timeout(4000)};
    if (body) Object.assign(options, {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body),
    });
    const response = await fetch('./api/' + action, options);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error);
    return data.room;
  }

  function schedule(delay) {
    clearTimeout(pollTimer);
    pollTimer = setTimeout(sync, delay);
  }

  function sync() {
    if (busy || synchronization) return;
    synchronization = refresh().finally(() => { synchronization = null; });
  }

  async function refresh() {
    try {
      const next = await request('room');
      connected = true;
      setText('status', room && !next ? 'ออกจากห้องแล้ว หรือเจ้าของห้องปิดห้อง' : 'เชื่อมต่อเซิร์ฟเวอร์ทดสอบแล้ว');
      render(next);
    } catch {
      connected = false;
      setText('status', 'การเชื่อมต่อขัดข้อง กำลังลองใหม่…');
      controls();
    } finally {
      if (room || !connected || Date.now() < reconnectUntil) schedule(connected ? 1000 : 3000);
    }
  }

  async function mutate(action, payload) {
    if (busy || !connected) return;
    busy = true;
    clearTimeout(pollTimer);
    controls();
    setText('error', '');
    try {
      await synchronization;
      if (!connected) return;
      if (action === 'create' || action === 'join') await request('session', {});
      render(await request(action, payload));
      if (action === 'leave') $('leave-dialog').close();
    } catch (error) {
      const message = messages[error.message];
      setText('error', message || 'ตรวจสอบผลคำขอไม่ได้ กำลังโหลดสถานะจากเซิร์ฟเวอร์');
      if (!message) reconnectUntil = Date.now() + 15000;
    } finally {
      busy = false;
      controls();
      sync();
    }
  }

  for (const tab of ['create', 'join']) {
    $(tab + '-tab').onclick = () => {
      setText('error', '');
      showForm(tab, true);
    };
  }
  createForm.elements.difficulty.onchange = () => {
    const mixed = createForm.elements.difficulty.value === 'mixed';
    $('mix').hidden = !mixed;
    $('mix').disabled = !mixed;
  };
  createForm.onsubmit = event => {
    event.preventDefault();
    const form = Object.fromEntries(new FormData(createForm));
    const mix = form.difficulty === 'mixed' ? [form.easy, form.medium, form.hard].map(Number) : [0, 0, 0];
    const count = Number(form.count);
    if (form.difficulty === 'mixed' && mix.reduce((sum, n) => sum + n, 0) !== count) {
      setText('error', 'จำนวนข้อแต่ละระดับรวมกันต้องเท่ากับจำนวนโจทย์');
      return;
    }
    mutate('create', {
      name: form.name, nickname: form.nickname, mode: form.mode,
      difficulty: form.difficulty, ranking: form.ranking, hostRole: form.hostRole,
      count, duration: Number(form.duration), mix,
    });
  };
  $('join-form').onsubmit = event => {
    event.preventDefault();
    mutate('join', Object.fromEntries(new FormData(event.currentTarget)));
  };
  $('ready').onclick = () => mutate('ready', {
    room: room.id, ready: !room.members.find(member => member.self).ready,
  });
  for (const action of ['start', 'finish']) {
    $(action).onclick = () => mutate(action, {room: room.id});
  }
  $('leave').onclick = () => {
    setText('leave-description', room.owner ? 'ห้องทดสอบจะปิดสำหรับทุกคน' : 'คุณจะออกจากรายชื่อผู้เล่น');
    $('leave-dialog').showModal();
  };
  $('cancel-leave').onclick = () => $('leave-dialog').close();
  $('confirm-leave').onclick = () => mutate('leave', {room: room.id});
  window.addEventListener('online', sync);
  window.addEventListener('focus', sync);
  sync();
})();

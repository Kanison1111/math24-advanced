'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const createForm = $('create-form');
  const useSupabase = document.body.dataset.lobbyBackend === 'supabase';
  let transport;
  let canChooseHostRole = !useSupabase;
  let matchEnabled = false;
  let admissions = false;
  let batchInvites = false;
  let useSnapshotRpc = false;
  let matchClockEnd = 0;
  const actionDialog = $('leave-dialog');
  let confirmation;
  if (useSupabase) {
    const config = globalThis.math24SupabaseConfig;
    if (!config || !globalThis.supabase || typeof createSupabaseLobbyTransport !== 'function') {
      $('status').textContent = 'เปิด Multiplayer ไม่สำเร็จ กรุณารีเฟรชแล้วลองอีกครั้ง';
      return;
    }
    const client = globalThis.supabase.createClient(config.url, config.key, {
      auth: {detectSessionInUrl: false},
      db: {retry: false, timeout: 5000},
    });
    const signupChallenge = config.turnstileSiteKey ? createSignupChallenge(config.turnstileSiteKey) : undefined;
    transport = createSupabaseLobbyTransport(client, config.fields, {...config, signupChallenge});
    batchInvites = Boolean(config.batchInvites);
    useSnapshotRpc = Boolean(config.snapshotRpc);
    $('invite-batch-form').hidden = !batchInvites;
    matchEnabled = Boolean(config.matchUrl);
    admissions = Boolean(config.admissions);
    $('invite-field').hidden = !admissions;
    $('invite-field').querySelector('input').disabled = !admissions;
    canChooseHostRole = Boolean(config.fields.rooms.hostRole);
    for (const field of canChooseHostRole ? ['nickname'] : ['nickname', 'hostRole']) {
      const control = createForm.elements[field];
      control.disabled = true;
      control.closest('label').hidden = true;
    }
    document.querySelector('.notice').textContent =
      (matchEnabled
        ? 'ระบบตรวจสูตร คะแนน เวลา และคำใบ้จากเซิร์ฟเวอร์'
        : 'ห้องทดสอบ Local Supabase · สร้าง เข้าห้อง และเริ่มรอบได้ในสภาพแวดล้อมทดสอบ ขณะนี้ยังไม่มีคะแนนการแข่งขัน') +
      (canChooseHostRole ? '' : ' เจ้าของห้องเข้าร่วมในฐานะผู้เล่น');
  }
  const difficulty = {easy: 'ง่าย', medium: 'ปานกลาง', hard: 'ยาก', mixed: 'ผสม'};
  const messages = {
    already_in_room: 'คุณอยู่ในห้องแล้ว',
    invalid_input: 'ตรวจสอบชื่อ รหัสห้อง และการตั้งค่าอีกครั้ง',
    invalid_state: 'ห้องเปลี่ยนสถานะแล้ว',
    owner_only: 'เฉพาะเจ้าของห้องที่ทำรายการนี้ได้',
    players_unready: 'ต้องมีผู้แข่งขันอย่างน้อยสองคนและพร้อมทุกคน',
    rate_limited: 'ส่งคำขอบ่อยเกินไป กรุณารอสักครู่แล้วลองใหม่',
    room_unavailable: admissions
      ? 'เข้าห้องไม่ได้ ตรวจรหัสห้องและขอคำเชิญใช้ครั้งเดียวจากเจ้าของหากเข้าด้วยรหัสห้องไม่ได้'
      : 'เข้าถึงห้องไม่ได้ กรุณาตรวจรหัสหรือสอบถามเจ้าของห้อง',
    session_required: 'ตรวจสอบเซสชันไม่ได้ กรุณารอเชื่อมต่ออีกครั้ง',
    auth_unavailable: 'เปิดเซสชันผู้เล่นไม่ได้ กรุณาตรวจการยืนยันและลองอีกครั้ง',
    auth_rate_limited: 'มีการสมัครผู้เล่นใหม่จากเครือข่ายนี้มากเกินไป กรุณาแจ้งเจ้าของห้อง',
    captcha_required: 'ยืนยันว่าเป็นมนุษย์ แล้วกดปุ่มสร้างหรือเข้าห้องอีกครั้ง',
    invite_capacity: 'ออกชุดคำเชิญไม่ได้ ห้องต้องยังรอแข่งขันและมีคำเชิญที่ยังใช้ได้รวมไม่เกิน 49 รายการ',
    multiple_rooms: 'พบว่าคุณอยู่ในหลายห้อง กรุณาติดต่อเจ้าของห้อง',
    rpc_denied: 'เซิร์ฟเวอร์ปฏิเสธคำขอ กรุณาตรวจสถานะห้อง',
    snapshot_unavailable: 'โหลดข้อมูลห้องไม่ได้ กำลังลองใหม่…',
    unexpected_contract: 'ข้อมูลห้องไม่สมบูรณ์ กรุณารีเฟรชแล้วลองอีกครั้ง',
    unsupported_operation: 'ห้องนี้ยังไม่รองรับรายการนี้',
  };
  let room = null;
  let busy = false;
  let synchronization;
  let connected = false;
  let reconnectUntil = 0;
  let pollTimer;

  function createSignupChallenge(siteKey) {
    let availableToken;
    let widget;
    let requested = false;
    const status = text => { $('signup-feedback').textContent = text; };

    function load() {
      if (requested) return;
      requested = true;
      const script = document.createElement('script');
      script.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
      script.onload = () => {
        if (!globalThis.turnstile) {
          status('โหลดการยืนยันไม่สำเร็จ กรุณารีเฟรชแล้วลองอีกครั้ง');
          return;
        }
        widget = globalThis.turnstile.render('#signup-widget', {
          sitekey: siteKey,
          callback: value => {
            availableToken = value;
            status('ยืนยันแล้ว กดปุ่มสร้างหรือเข้าห้องต่อได้');
          },
          'expired-callback': () => { availableToken = undefined; status('การยืนยันหมดอายุ'); },
          'error-callback': () => { availableToken = undefined; status('ยืนยันไม่สำเร็จ กรุณาลองอีกครั้ง'); },
        });
      };
      script.onerror = () => {
        requested = false;
        script.remove();
        status('โหลดการยืนยันไม่สำเร็จ กรุณากดปุ่มสร้างหรือเข้าห้องเพื่อลองอีกครั้ง');
      };
      document.head.append(script);
    }

    return {
      token() {
        if (availableToken) return availableToken;
        $('signup-challenge').hidden = false;
        load();
        throw new Error('captcha_required');
      },
      reset() {
        availableToken = undefined;
        $('signup-challenge').hidden = true;
        if (widget !== undefined) globalThis.turnstile.reset(widget);
      },
    };
  }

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

  function row(label, detail, {self = false, state} = {}) {
    const item = document.createElement('li');
    const name = document.createElement('span');
    const description = document.createElement('span');
    name.textContent = label;
    description.textContent = detail;
    description.className = state ? 'readiness' : 'result-detail';
    if (state) description.dataset.state = state;
    if (self) item.dataset.self = '';
    item.append(name, description);
    return item;
  }

  function resultForPlayer(results, player, match) {
    if (player.observer || !Number.isInteger(match?.score)) return null;
    const candidates = results.filter(result => result.name === player.name && result.score === match.score
      && result.solved === match.solved && result.skipped === match.skipped);
    return candidates.length === 1 ? candidates[0] : null;
  }

  function controls() {
    for (const action of ['create', 'join', 'ready', 'finish', 'leave', 'confirm-leave']) {
      $(action).disabled = busy || !connected;
    }
    $('start').disabled = busy || !connected || !room?.canStart;
    $('issue-invite').disabled = busy || !connected;
    $('issue-batch').disabled = busy || !connected;
    for (const id of ['submit-answer', 'match-hint', 'match-skip']) {
      $(id).disabled = busy || !connected || !room?.match?.cards;
    }
    $('match-hint').disabled ||= (room?.match?.hintsUsed ?? 0) >= (room?.match?.hintLimit ?? 0);
  }

  function render(next) {
    const previous = room;
    room = next;
    $('setup').hidden = !!room;
    $('lobby').hidden = !room;
    if (!room || previous?.id !== room.id) {
      $('issued-invite-field').hidden = true;
      $('issued-invite').value = '';
      $('invite-links-field').hidden = true;
      $('invite-links').value = '';
      setText('match-feedback', '');
    } else if (room.phase !== 'waiting') {
      $('issued-invite-field').hidden = true;
      $('issued-invite').value = '';
      $('invite-links-field').hidden = true;
      $('invite-links').value = '';
    }
    if (!room && previous) {
      actionDialog.close();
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
      if (JSON.stringify(previous?.members) !== JSON.stringify(room.members)) {
        $('members').replaceChildren(...room.members.map(member => {
          const label = [member.name, member.owner && 'เจ้าของห้อง', member.self && 'คุณ'].filter(Boolean);
          const detail = member.observer ? 'ผู้ดูการแข่งขัน' : member.ready ? '✓ พร้อม' : 'ยังไม่พร้อม';
          const state = member.observer ? 'observer' : member.ready ? 'ready' : 'waiting';
          return row(label.join(' · '), detail, {self: member.self, state});
        }));
      }
      $('ready').hidden = !waiting || me.observer || room.canSetReady === false;
      setText('ready', me.ready ? 'ยกเลิกพร้อม' : 'พร้อมแข่งขัน');
      $('start').hidden = !waiting || !room.owner;
      $('finish').hidden = (useSupabase && !matchEnabled) || room.phase !== 'running' || !room.owner;
      $('admission').hidden = !admissions || !waiting || !room.owner;
      $('ready').classList.toggle('primary', !room.owner || !room.canStart);
      renderMatch(previous?.match, room.match);
      setText('phase', waiting
        ? room.canStart ? 'ผู้แข่งขันพร้อมแล้ว' : 'รอผู้แข่งขันอย่างน้อยสองคน และให้ทุกคนกดพร้อม'
        : room.phase === 'running'
          ? useSupabase ? 'กำลังแข่งขัน' : 'กำลังแข่งขันรอบทดสอบ'
          : useSupabase ? 'จบการแข่งขันแล้ว' : 'จบรอบทดสอบแล้ว');
      $('ranking-panel').hidden = waiting;
      const results = room.results || [];
      $('results').hidden = !results.length;
      const ownResult = resultForPlayer(results, me, room.match);
      let place = 0;
      let last;
      $('results').replaceChildren(...results.map((result, index) => {
        if (!last || last.score !== result.score || last.solved !== result.solved
            || last.elapsedSeconds !== result.elapsedSeconds) place = index + 1;
        last = result;
        const self = result === ownResult;
        const name = matchEnabled ? place + '. ' + result.name + (self ? ' · คุณ' : '') : result.name;
        const detail = result.score + ' คะแนน · ถูก ' + result.solved + ' ข้อ';
        return row(name, matchEnabled ? detail + ' · คำใบ้ ' + result.hints + ' · ข้าม ' + result.skipped : detail, {self});
      }));
      setText('results-status', waiting ? '' : useSupabase && !matchEnabled ? 'ยังไม่มีผลคะแนนในห้องทดสอบนี้'
        : room.results === null ? 'ซ่อนคะแนนและอันดับจนกว่าจะจบการแข่งขัน'
        : room.results.length ? room.phase === 'finished' ? 'สรุปผลการแข่งขัน' : 'อันดับระหว่างแข่งขัน'
        : 'รอบนี้ยังไม่มีคะแนน');
      if (previous?.id !== room.id) $('lobby-title').focus();
      else if (previous.phase === 'waiting' && room.match && !actionDialog.open) $('match-title').focus();
    }
    controls();
  }

  function renderClock() {
    const remaining = Math.max(0, Math.ceil((matchClockEnd - performance.now()) / 1000));
    setText('match-timer', 'เหลือ ' + Math.floor(remaining / 60) + ':' + String(remaining % 60).padStart(2, '0'));
    setText('match-time-warning',
      room?.phase === 'running' && remaining > 0 && remaining <= 30 ? 'เหลือเวลาไม่เกิน 30 วินาที' : '');
  }

  function renderMatch(previous, match) {
    $('match').hidden = !match;
    $('answer-form').hidden = !match?.cards;
    if (!match) return;
    matchClockEnd = performance.now() + match.remainingMs;
    renderClock();
    setText('match-details', match.cards ? `ข้อ ${match.position} จาก ${match.count}`
      : match.phase === 'finished' ? 'จบรอบแล้ว'
      : match.finished ? 'คุณเล่นครบแล้ว รอผู้เล่นที่เหลือ' : 'ติดตามการแข่งขัน');
    setText('match-score', match.score === undefined ? '' : `คะแนนของคุณ · ${match.score} คะแนน · ถูก ${match.solved} · ข้าม ${match.skipped}`);
    setText('match-hint', `คำใบ้ ${match.hintsUsed ?? 0}/${match.hintLimit ?? 0}`);
    setText('hint-text', match.hint || '');
    if (match.cards && (previous?.position !== match.position || !$('match-cards').childElementCount)) {
      $('match-expression').value = '';
      $('match-cards').replaceChildren(...match.cards.map(card => {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = card < 0 ? '−' + Math.abs(card) : String(card);
        button.onclick = () => insertFormula(card < 0 ? '(' + card + ')' : String(card));
        return button;
      }));
    }
    for (const button of document.querySelectorAll('.advanced-key')) button.hidden = match.mode !== 'advanced';
  }

  function insertFormula(symbol) {
    const field = $('match-expression');
    if (field.value.length - (field.selectionEnd - field.selectionStart) + symbol.length > field.maxLength) return;
    field.setRangeText(symbol, field.selectionStart, field.selectionEnd, 'end');
    field.focus();
  }

  async function request(action, body) {
    if (transport) return transport.request(action, body);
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
    if (busy || synchronization || (useSnapshotRpc && document.hidden)) return;
    synchronization = refresh().finally(() => { synchronization = null; });
  }

  async function refresh() {
    try {
      const next = await request('room');
      connected = true;
      setText('status', room && !next ? 'ออกจากห้องแล้ว หรือเจ้าของห้องปิดห้อง' : (useSupabase ? 'เชื่อมต่อแล้ว' : 'เชื่อมต่อเซิร์ฟเวอร์ทดสอบแล้ว'));
      render(next);
    } catch (error) {
      connected = false;
      setText('status', messages[error.message] || 'การเชื่อมต่อขัดข้อง กำลังลองใหม่…');
      controls();
    } finally {
      const shouldPoll = room?.phase !== 'finished' || !useSnapshotRpc;
      if ((room && shouldPoll) || !connected || Date.now() < reconnectUntil) {
        if (!useSnapshotRpc || !document.hidden) {
          schedule(useSnapshotRpc ? 4500 + Math.random() * 1000 : useSupabase ? 5000 : connected ? 1000 : 3000);
        }
      }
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
      const response = await request(action, payload);
      if (action === 'invite') {
        $('issued-invite').value = response;
        $('issued-invite-field').hidden = false;
        $('issued-invite').focus();
        $('issued-invite').select();
      } else if (action === 'invite-batch') {
        const page = new URL(location.href);
        $('invite-links').value = response.map(invite => {
          page.hash = new URLSearchParams({room: room.code, invite}).toString();
          return page.href;
        }).join('\n');
        $('invite-links-field').hidden = false;
        $('invite-links').focus();
        $('invite-links').select();
      } else if (action === 'match') {
        render(response.room);
        $('match-feedback').dataset.outcome = response.outcome || '';
        setText('match-feedback', {
          correct: `ถูกต้อง ได้ ${response.awarded} คะแนน`, incorrect: 'สูตรยังไม่ถูกต้อง ลองอีกครั้ง',
          hint: 'แสดงคำใบ้แล้ว', skip: 'ข้ามข้อนี้แล้ว',
          stale: 'โหลดสถานะล่าสุดแล้ว กรุณาตรวจข้อปัจจุบัน',
          unavailable: 'ทำรายการไม่ได้ ตรวจเวลาและคำใบ้ที่เหลือ',
        }[response.outcome] || '');
      } else {
        render(response);
      }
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
      difficulty: form.difficulty, ranking: form.ranking, hostRole: canChooseHostRole ? form.hostRole : 'player',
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
  $('start').onclick = () => mutate('start', {room: room.id});
  function confirmAction(title, message, buttonText, action, payload) {
    confirmation = {action, payload};
    setText('leave-title', title);
    setText('leave-description', message);
    setText('confirm-leave', buttonText);
    actionDialog.showModal();
  }
  $('finish').onclick = () => {
    if (matchEnabled) {
      confirmAction('จบการแข่งขัน?', 'การแข่งขันจะจบสำหรับผู้เล่นทุกคนทันที',
        'ยืนยันจบการแข่งขัน', 'finish', {room: room.id});
    } else {
      mutate('finish', {room: room.id});
    }
  };
  $('issue-invite').onclick = () => mutate('invite', {room: room.id});
  $('invite-batch-form').onsubmit = event => {
    event.preventDefault();
    mutate('invite-batch', {room: room.id, count: Number($('invite-count').value)});
  };
  function readInviteLink() {
    const params = new URLSearchParams(location.hash.slice(1));
    const code = params.get('room');
    const invite = params.get('invite');
    if (params.size === 2 && /^[0-9]{6}$/.test(code) && /^[0-9a-f]{32}$/.test(invite)) {
      history.replaceState(null, '', location.pathname + location.search);
      const fields = $('join-form').elements;
      fields.code.value = code;
      fields.invite.value = invite;
      showForm('join', false);
    }
  }
  if (batchInvites) {
    window.addEventListener('hashchange', readInviteLink);
    readInviteLink();
  }
  function submitMatch(action, expression) {
    mutate('match', {room: room.id, action, expression, revision: room.match.revision});
  }
  $('answer-form').onsubmit = event => {
    event.preventDefault();
    submitMatch('answer', $('match-expression').value);
  };
  $('match-hint').onclick = () => submitMatch('hint');
  $('match-skip').onclick = () => confirmAction('ข้ามข้อนี้?', 'คุณจะไปข้อถัดไปโดยไม่ได้คะแนนจากข้อนี้',
    'ยืนยันข้ามข้อ', 'match', {room: room.id, action: 'skip', revision: room.match.revision});
  for (const key of document.querySelectorAll('[data-formula]')) key.onclick = () => insertFormula(key.dataset.formula);
  if (matchEnabled) setInterval(() => { if (room?.match) renderClock(); }, 1000);
  $('leave').onclick = () => confirmAction('ออกจากห้อง?',
    room.owner ? 'ห้องจะปิดสำหรับทุกคน' : 'คุณจะออกจากรายชื่อผู้เล่น',
    'ยืนยันออกจากห้อง', 'leave', {room: room.id});
  $('cancel-leave').onclick = () => actionDialog.close();
  $('confirm-leave').onclick = () => {
    const {action, payload} = confirmation;
    actionDialog.close();
    if (room?.id === payload.room) mutate(action, payload);
  };
  window.addEventListener('online', sync);
  window.addEventListener('focus', sync);
  document.addEventListener('visibilitychange', () => {
    if (!useSnapshotRpc) return;
    clearTimeout(pollTimer);
    if (!document.hidden) sync();
  });
  sync();
})();

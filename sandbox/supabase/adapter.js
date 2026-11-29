'use strict';

function createSupabaseLobbyTransport(client, fields, {admissions = false, batchInvites = false, matchUrl, snapshotRpc = false, signupChallenge} = {}) {
  const hostRoles = Boolean(fields.rooms.hostRole);
  const roomFields = Object.entries(fields.rooms).map(([alias, column]) => alias + ':' + column);
  const memberFields = Object.entries(fields.members).map(([alias, column]) => alias + ':' + column);
  const myMembership = 'mine:math24_room_members!inner(' + fields.members.actor + ')';
  const roster = 'members:math24_room_members(' + memberFields.join(',') + ')';
  const selection = [...roomFields, roster, myMembership].join(',');

  async function session() {
    const {data, error} = await client.auth.getSession();
    if (error) throw new Error('session_required');
    return data.session;
  }

  async function match(identity, payload) {
    const response = await fetch(matchUrl + '/match', {
      method: 'POST', signal: AbortSignal.timeout(6000),
      headers: {'Content-Type': 'application/json', Authorization: 'Bearer ' + identity.access_token},
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error);
    return data;
  }

  async function readRoom(identity, currentMatch) {
    if (!identity) return null;
    const {data, error} = await client.from('math24_rooms').select(selection)
      .eq('mine.' + fields.members.actor, identity.user.id).limit(2);
    if (error) throw new Error('snapshot_unavailable');
    if (!Array.isArray(data)) throw new Error('unexpected_contract');
    if (data.length === 0) return null;
    if (data.length > 1) throw new Error('multiple_rooms');

    const {members: rows, status, hostRole = 'player', mixEasy, mixMedium, mixHard, ownerId, ...room} = data[0];
    const phase = status === 'started' ? 'running' : status;
    const mix = [mixEasy ?? 0, mixMedium ?? 0, mixHard ?? 0];
    if (!['waiting', 'running', 'finished'].includes(phase) || !['player', 'observer'].includes(hostRole) || !Array.isArray(rows)
        || !rows.some(row => row?.actor === identity.user.id)
        || !rows.every(row => typeof row?.actor === 'string' && typeof row.name === 'string'
          && typeof row.ready === 'boolean')
        || typeof ownerId !== 'string' || typeof room.name !== 'string'
        || !Number.isInteger(room.count) || !Number.isInteger(room.duration)
        || !['easy', 'medium', 'hard', 'mixed'].includes(room.difficulty)
        || !mix.every(value => Number.isInteger(value) && value >= 0)
        || typeof room.id !== 'string' || !/^[0-9]{6}$/.test(room.code)
        || !['live', 'final'].includes(room.ranking) || !['basic', 'advanced'].includes(room.mode)) {
      throw new Error('unexpected_contract');
    }
    const owner = ownerId === identity.user.id;
    const members = rows.map(row => ({
      name: row.name, ready: row.ready === true, owner: row.actor === ownerId,
      self: row.actor === identity.user.id, observer: row.actor === ownerId && hostRole === 'observer',
    }));
    const competitors = members.filter(member => !member.observer);
    const model = {
      id: room.id, code: room.code, name: room.name, count: room.count, duration: room.duration,
      difficulty: room.difficulty, ranking: room.ranking, mode: room.mode,
      phase, mix, owner, members, hostRole,
      canSetReady: hostRoles || !owner,
      canStart: owner && phase === 'waiting' && competitors.length >= 2
        && competitors.every(member => member.ready),
      results: null,
    };
    if (matchUrl && phase !== 'waiting') {
      if (snapshotRpc) {
        const {data, error} = await client.rpc('math24_match_snapshot', {p_room_id: room.id});
        if (error || !data?.state) throw new Error('snapshot_unavailable');
        model.match = data.state;
        model.results = data.ranking;
      } else {
        model.match = currentMatch?.room === room.id
          ? currentMatch.state
          : (await match(identity, {room: room.id, action: 'view'})).state;
        const {data, error} = await client.rpc('math24_read_ranking', {p_room_id: room.id});
        if (error) throw new Error('snapshot_unavailable');
        model.results = data;
      }
      if (model.match?.phase === 'finished') model.phase = 'finished';
    }
    return model;
  }

  async function mutate(action, payload, identity) {
    if (!identity) throw new Error('session_required');
    let args;
    if (action === 'create') {
      if (!hostRoles && payload.hostRole !== 'player') throw new Error('unsupported_operation');
      args = {
        p_name: payload.name, p_question_count: payload.count, p_duration_minutes: payload.duration,
        p_mode: payload.mode, p_difficulty: payload.difficulty, p_ranking_mode: payload.ranking,
        p_mix_easy: payload.mix[0], p_mix_medium: payload.mix[1], p_mix_hard: payload.mix[2],
      };
      if (hostRoles) args.p_host_role = payload.hostRole;
    } else if (action === 'join') {
      args = {p_code: payload.code, p_nickname: payload.nickname};
      if (admissions && payload.invite) args.p_invite = payload.invite.trim().toLowerCase();
    } else if (['ready', 'start', 'leave', 'finish'].includes(action)) {
      args = {p_room_id: payload.room};
      if (action === 'ready') args.p_ready = payload.ready;
    } else {
      throw new Error('unsupported_operation');
    }

    const rpc = {
      create: 'math24_create_room', join: 'math24_join_room', ready: 'math24_set_ready',
      start: 'math24_start_room', leave: 'math24_leave_room', finish: 'math24_finish_room',
    }[action];
    if (['create', 'join'].includes(action) && await readRoom(identity)) {
      throw new Error('already_in_room');
    }
    const {data, error, status} = await client.rpc(rpc, args);
    if (status === 429) throw new Error('rate_limited');
    if (error && (!status || status >= 500)) throw new Error('request_unconfirmed');
    if (error || data === false) throw new Error(action === 'join' ? 'room_unavailable' : 'rpc_denied');

    if (['create', 'join'].includes(action)) {
      if (data?.ok === false) {
        if (data.error === 'rate_limited') throw new Error('rate_limited');
        if (data.error === 'auth_required') throw new Error('session_required');
        if (['invalid_settings', 'invalid_input'].includes(data.error)) throw new Error('invalid_input');
        throw new Error(action === 'join' ? 'room_unavailable' : 'rpc_denied');
      }
      if (data?.ok !== true || typeof data.room_id !== 'string') throw new Error('unexpected_contract');
    }
    // Fetch a fresh RLS-scoped snapshot instead of displaying RPC response data.
    const next = await readRoom(identity);
    if (action === 'create' && (!next?.owner || next.id !== data.room_id)) throw new Error('rpc_denied');
    if (action === 'join' && (next?.code !== payload.code || next.id !== data.room_id)) throw new Error('room_unavailable');
    if (action === 'finish' && next?.phase !== 'finished') throw new Error('request_unconfirmed');
    if (action === 'leave' && next?.id === payload.room) throw new Error('rpc_denied');
    if (['ready', 'start'].includes(action) && (
      next?.id !== payload.room || (action === 'ready'
        ? next.members.find(member => member.self)?.ready !== payload.ready
        : next.phase !== 'running')
    )) throw new Error('request_unconfirmed');
    return next;
  }

  return {
    async request(action, payload) {
      const identity = await session();
      if (action === 'session') {
        if (!identity) {
          const token = signupChallenge?.token();
          try {
            const {error} = await client.auth.signInAnonymously(token ? {options: {captchaToken: token}} : undefined);
            if (error) throw new Error(error.status === 429 ? 'auth_rate_limited' : 'auth_unavailable');
          } finally {
            signupChallenge?.reset();
          }
        }
        return null;
      }
      if (action === 'room') return readRoom(identity);
      if (action === 'invite' && admissions && identity) {
        const {data, error} = await client.rpc('math24_issue_invite', {p_room_id: payload.room});
        if (error || typeof data !== 'string') throw new Error('rpc_denied');
        return data;
      }
      if (action === 'invite-batch' && batchInvites && identity) {
        const {data, error} = await client.rpc('math24_issue_invites', {p_room_id: payload.room, p_count: payload.count});
        if (error) throw new Error('request_unconfirmed');
        if (!Array.isArray(data) || data.length !== payload.count || !data.every(code => /^[0-9a-f]{32}$/.test(code))) {
          throw new Error('invite_capacity');
        }
        return data;
      }
      if (action === 'match' && matchUrl && identity) {
        const result = await match(identity, payload);
        const room = await readRoom(identity, {room: payload.room, state: result.state});
        return {room, outcome: result.outcome, awarded: result.awarded};
      }
      if (action === 'finish' && !matchUrl) throw new Error('unsupported_operation');
      return mutate(action, payload, identity);
    },
  };
}

if (typeof module !== 'undefined') module.exports = {createSupabaseLobbyTransport};

'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const {createClient} = require('@supabase/supabase-js');
const {createSupabaseLobbyTransport} = require('./adapter');
const fields = require('./mapping.example.json');

const host = {id: 'actor-a', is_anonymous: true};
const member = {id: 'actor-b', is_anonymous: true};

function fixture(user = host, mapping = fields) {
  let rows = [];
  let rpcResult = {ok: true, room_id: 'room-a'};
  const requests = [];
  const session = {
    user, access_token: 'test-token', refresh_token: 'test-refresh', token_type: 'bearer',
    expires_at: Math.floor(Date.now() / 1000) + 3600,
  };
  const room = {
    id: 'room-a', ownerId: host.id, status: 'waiting', name: 'A', code: '000123',
    count: 10, duration: 10, mode: 'advanced', difficulty: 'mixed',
    mixEasy: 4, mixMedium: 3, mixHard: 3, ranking: 'final',
    members: [
      {actor: host.id, name: 'A', ready: true},
      {actor: member.id, name: 'B', ready: false},
    ],
  };
  const storage = new Map();
  if (user) storage.set('math24-preview-test', JSON.stringify(session));
  const client = createClient('http://127.0.0.1:54321', 'sb_publishable_for_tests', {
    auth: {
      autoRefreshToken: false, detectSessionInUrl: false, storageKey: 'math24-preview-test',
      storage: {
        getItem: key => storage.get(key) ?? null,
        setItem: (key, value) => storage.set(key, value),
        removeItem: key => storage.delete(key),
      },
    },
    db: {retry: false},
    global: {
      fetch: async (input, options) => {
        const url = new URL(input);
        const request = {
          path: url.pathname, query: url.searchParams,
          token: new Headers(options.headers).get('authorization'),
          body: options.body ? JSON.parse(options.body) : null,
        };
        requests.push(request);
        if (request.path === '/rest/v1/math24_rooms') return Response.json(rows);
        if (request.path.endsWith('/math24_create_room') && rpcResult.ok) {
          room.hostRole = request.body.p_host_role;
          rows = [room];
        }
        if (request.path.endsWith('/math24_join_room')) {
          if (request.body.p_code !== '000123') return Response.json({ok: false, error: 'room_unavailable'});
          rows = [room];
        }
        if (request.path.endsWith('/math24_set_ready') && rpcResult === true) {
          const caller = room.members.find(row => row.actor === user.id);
          caller.ready = request.body.p_ready;
        }
        if (request.path.endsWith('/math24_start_room') && rpcResult === true) room.status = 'started';
        if (request.path.endsWith('/math24_leave_room') && rpcResult === true) rows = [];
        if (request.path.startsWith('/rest/v1/rpc/')) return Response.json(rpcResult);
        throw new Error('Unexpected fixture path ' + request.path);
      },
    },
  });
  return {
    transport: createSupabaseLobbyTransport(client, mapping), room, requests,
    setRows: value => { rows = value; },
    setResult: value => { rpcResult = value; },
  };
}

const settings = {
  name: 'A', nickname: 'untrusted', hostRole: 'player', count: 10,
  duration: 15, mix: [4, 3, 3], mode: 'advanced', difficulty: 'mixed', ranking: 'final',
};

test('create sends the audited named args and reads the resulting room under the restored session', async () => {
  const app = fixture();
  assert.equal(await app.transport.request('session', {}), null);
  const room = await app.transport.request('create', settings);
  assert.equal(room.code, '000123');
  assert.equal(room.owner, true);
  assert.equal(room.canStart, false);
  assert.equal(room.results, null);
  assert.deepEqual(room.mix, [4, 3, 3]);
  assert.deepEqual(app.requests.map(r => r.path), [
    '/rest/v1/math24_rooms', '/rest/v1/rpc/math24_create_room', '/rest/v1/math24_rooms',
  ]);
  assert.deepEqual(app.requests[1].body, {
    p_name: 'A', p_question_count: 10, p_duration_minutes: 15,
    p_mode: 'advanced', p_difficulty: 'mixed', p_ranking_mode: 'final',
    p_mix_easy: 4, p_mix_medium: 3, p_mix_hard: 3,
  });
  assert.equal(app.requests[2].token, 'Bearer test-token');
  assert.equal(app.requests[2].query.get('mine.user_id'), 'eq.actor-a');
});

test('join preserves leading zeroes and a denied join returns no room', async () => {
  const app = fixture(member);
  await assert.rejects(app.transport.request('join', {code: '123456', nickname: 'B'}), {
    message: 'room_unavailable',
  });
  const room = await app.transport.request('join', {code: '000123', nickname: 'B'});
  assert.equal(room.owner, false);
  assert.deepEqual(room.members.find(row => row.self), {
    name: 'B', ready: false, owner: false, observer: false, self: true,
  });
  assert.equal(app.requests.at(-2).body.p_code, '000123');
});

test('ready sets a boolean and a rejected start leaves the existing room intact', async () => {
  const app = fixture(member);
  app.setRows([app.room]);
  app.setResult(true);
  const ready = await app.transport.request('ready', {room: 'room-a', ready: true, actor: host.id});
  assert.deepEqual(app.requests[0].body, {p_room_id: 'room-a', p_ready: true});
  assert.equal(ready.members.find(row => row.self).ready, true);
  app.setResult(false);
  await assert.rejects(app.transport.request('start', {room: 'room-a'}), {message: 'rpc_denied'});
  assert.equal((await app.transport.request('room')).phase, 'waiting');
});

test('start and leave re-read the room after RPC success', async () => {
  const app = fixture();
  app.setRows([app.room]);
  app.setResult(true);
  assert.equal((await app.transport.request('start', {room: 'room-a'})).phase, 'running');
  assert.equal(await app.transport.request('leave', {room: 'room-a'}), null);
});

test('uninitialized, revoked and ambiguous memberships fail closed', async () => {
  const fresh = fixture(null);
  assert.equal(await fresh.transport.request('room'), null);
  assert.deepEqual(fresh.requests, []);
  const app = fixture(member);
  app.setRows([{...app.room, members: [app.room.members[0]]}]);
  await assert.rejects(app.transport.request('room'), {message: 'unexpected_contract'});
  app.setRows([app.room, {...app.room, id: 'room-b'}]);
  await assert.rejects(app.transport.request('room'), {message: 'multiple_rooms'});
});

test('observer and finish are withheld until a server contract supports them', async () => {
  const app = fixture();
  await assert.rejects(app.transport.request('create', {...settings, hostRole: 'observer'}), {
    message: 'unsupported_operation',
  });
  await assert.rejects(app.transport.request('finish', {room: 'room-a'}), {
    message: 'unsupported_operation',
  });
  assert.deepEqual(app.requests, []);
});


test('observer mode is projected from the room column and sent only via the reviewed overload', async () => {
  const app = fixture(host, {...fields, rooms: {...fields.rooms, hostRole: 'host_role'}});
  const room = await app.transport.request('create', {...settings, hostRole: 'observer'});
  assert.equal(app.requests[1].body.p_host_role, 'observer');
  assert.equal(room.hostRole, 'observer');
  assert.equal(room.members.find(row => row.self).observer, true);
  assert.equal(room.canStart, false);
});

test('an application-level quota denial remains distinct from a network error', async () => {
  const app = fixture();
  app.setResult({ok: false, error: 'rate_limited'});
  await assert.rejects(app.transport.request('create', settings), {message: 'rate_limited'});
  assert.equal(app.requests.filter(r => r.path.includes('/rpc/')).length, 1);
});

test('the hosted lobby links players back to the original GitHub Pages origin and subpath', () => {
  const {hostedSite} = require('./hosted-site.cjs');
  const assets = hostedSite({
    origin: 'https://math24-advanced-online.onrender.com',
    supabaseUrl: 'https://navigation.supabase.invalid',
    publicKey: 'sb_publishable_navigation_fixture',
  });
  assert.match(assets.get('/').content,
    /<a href="https:\/\/kanison1111\.github\.io\/math24-advanced\/">← เล่นคนเดียว<\/a>/);
});

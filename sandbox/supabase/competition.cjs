'use strict';

const http = require('node:http');
const {createClient} = require('@supabase/supabase-js');
const {hostedSite} = require('./hosted-site.cjs');
const {calculateAnswer, is24, playablePool, findAdvancedSolution, operationHint, firstStepHint} =
  require('../../math24-rules');

const UUID = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const LOOPBACK = /^http:\/\/127\.0\.0\.1:[0-9]{1,5}$/;
const LEVELS = ['easy', 'medium', 'hard'];

function* supplements(mode, difficulty) {
  if (mode === 'basic' && difficulty === 'medium') {
    // Keep the original medium category: the division step has an integer result.
    for (let a = 2; a <= 9; a++) for (let b = 2; b < a; b++) {
      if (a % b) continue;
      for (let c = 1; c <= 9; c++) for (let d = 1; d < c; d++) {
        for (const [symbol, result] of [['-', c - d], ['+', c + d], ['*', c * d]]) {
          if ((a / b) * result === 24) yield {nums: [a, b, c, d], solution: `((${a}/${b})*(${c}${symbol}${d}))`};
        }
      }
    }
  }
  if (mode === 'advanced' && difficulty === 'easy') {
    // Keep four nonnegative cards and a solution with a special operator and no division.
    for (let a = 1; a <= 9; a++) for (let b = a; b <= 9; b++) {
      for (let c = b; c <= 9; c++) for (let d = c; d <= 9; d++) {
        const nums = [a, b, c, d];
        for (const op of ['!', '√', '^']) {
          const solution = findAdvancedSolution(nums, op);
          if (solution && !solution.includes('/')) {
            yield {nums, solution};
            break;
          }
        }
      }
    }
  }
}

function buildBank() {
  const bank = [];
  for (const mode of ['basic', 'advanced']) for (const difficulty of LEVELS) {
    const keys = new Set();
    const add = ({nums, solution}) => {
      const key = [...nums].sort((a, b) => a - b).join(',');
      if (keys.has(key)) return;
      if (!is24(calculateAnswer(solution, nums, mode))) throw new Error('Invalid puzzle bank answer');
      keys.add(key);
      bank.push({
        mode, difficulty, cards: nums, card_key: key,
        hint_one: operationHint(solution), hint_two: difficulty === 'easy' ? firstStepHint(solution) : '',
      });
    };
    for (const puzzle of playablePool(mode, difficulty)) add(puzzle);
    if (keys.size < 20) for (const puzzle of supplements(mode, difficulty)) {
      add(puzzle);
      if (keys.size >= 20) break;
    }
    if (keys.size < 20) throw new Error('Insufficient questions: ' + mode + '/' + difficulty);
  }
  return bank;
}

class RequestError extends Error {
  constructor(status, code) {
    super(code);
    this.status = status;
  }
}

async function bodyOf(request) {
  let size = 0;
  const chunks = [];
  for await (const chunk of request) {
    size += chunk.length;
    if (size > 2048) throw new RequestError(413, 'invalid_input');
    chunks.push(chunk);
  }
  try {
    const data = JSON.parse(Buffer.concat(chunks));
    if (!data || typeof data !== 'object' || Array.isArray(data)) throw new Error();
    return data;
  } catch {
    throw new RequestError(400, 'invalid_input');
  }
}

async function rpc(client, name, args) {
  const {data, error} = await client.rpc(name, args);
  if (error) throw new RequestError(503, 'snapshot_unavailable');
  return data;
}

function actionFor(input, state) {
  if (input.action !== 'answer') return input.action;
  try {
    return is24(calculateAnswer(input.expression, state.cards, state.mode)) ? 'correct' : 'incorrect';
  } catch {
    return 'incorrect';
  }
}

function serveMatch({admin, publicClient, port, origin: siteOrigin, assets}) {
  const server = http.createServer(async (req, res) => {
    const origin = req.headers.origin;
    const expectedHost = siteOrigin ? new URL(siteOrigin).host : '127.0.0.1:' + port;
    const safeHost = req.headers.host === expectedHost;
    const allowed = safeHost && origin && (siteOrigin ? origin === siteOrigin : LOOPBACK.test(origin));
    res.setHeader('Cache-Control', 'no-store');
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('Content-Security-Policy', "frame-ancestors 'none'");
    res.setHeader('Referrer-Policy', 'no-referrer');
    if (req.method === 'GET' && req.url === '/healthz') {
      res.setHeader('Content-Type', 'text/plain; charset=utf-8');
      res.end('ok');
      return;
    }
    if (safeHost && req.method === 'GET' && assets?.has(req.url)) {
      const {type, content} = assets.get(req.url);
      res.setHeader('Content-Type', type + '; charset=utf-8');
      res.end(content);
      return;
    }
    res.setHeader('Content-Type', 'application/json; charset=utf-8');
    res.setHeader('Vary', 'Origin');
    if (allowed) {
      res.setHeader('Access-Control-Allow-Origin', origin);
      res.setHeader('Access-Control-Allow-Headers', 'Authorization, Content-Type');
      res.setHeader('Access-Control-Allow-Methods', 'POST, OPTIONS');
    }
    const send = (status, data) => {
      res.statusCode = status;
      res.end(JSON.stringify(data));
    };
    if (!allowed || req.url !== '/match') return send(404, {error: 'not_found'});
    if (req.method === 'OPTIONS') { res.statusCode = 204; res.end(); return; }
    if (req.method !== 'POST') return send(405, {error: 'not_found'});
    try {
      const authorization = req.headers.authorization?.match(/^Bearer (\S{1,4096})$/);
      if (!authorization) throw new RequestError(401, 'session_required');
      const body = await bodyOf(req);
      if (typeof body.room !== 'string' || !UUID.test(body.room)
          || !['view', 'answer', 'hint', 'skip'].includes(body.action)
          || (body.action !== 'view' && (!Number.isInteger(body.revision)
              || body.revision < 0 || body.revision > 2147483647))
          || (body.action === 'answer' && (typeof body.expression !== 'string'
              || !body.expression.trim() || body.expression.length > 160))) {
        throw new RequestError(400, 'invalid_input');
      }

      // Only Supabase Auth supplies the actor. Client-provided identity or
      // points never reach the privileged RPC.
      const {data, error} = await publicClient.auth.getUser(authorization[1]);
      if (error || !data.user?.id) throw new RequestError(401, 'session_required');
      const actor = {p_room_id: body.room, p_actor: data.user.id};
      const state = await rpc(admin, 'math24_match_state', actor);
      if (!state) throw new RequestError(404, 'room_unavailable');
      if (body.action === 'view') return send(200, {state});
      if (!state.cards || state.revision !== body.revision) return send(200, {state, outcome: 'stale'});

      const result = await rpc(admin, 'math24_match_apply', {
        ...actor, p_revision: body.revision, p_action: actionFor(body, state),
      });
      return send(200, {...result, state: await rpc(admin, 'math24_match_state', actor)});
    } catch (error) {
      const known = error instanceof RequestError;
      if (!res.destroyed) send(known ? error.status : 503, {error: known ? error.message : 'snapshot_unavailable'});
    }
  });
  server.requestTimeout = 10000;
  return server;
}

function httpsOrigin(value) {
  if (!value) return false;
  const url = new URL(value);
  return url.protocol === 'https:' && url.origin === value;
}

function validKey(key, role) {
  if (!key) return false;
  const prefix = role === 'anon' ? 'sb_publishable_' : 'sb_secret_';
  if (key.startsWith(prefix)) return /^[A-Za-z0-9_-]+$/.test(key.slice(prefix.length));
  try {
    const parts = key.split('.');
    return parts.length === 3 && JSON.parse(Buffer.from(parts[1], 'base64url')).role === role;
  } catch {
    return false;
  }
}

async function main() {
  const onlineOrigin = process.env.MATH24_ONLINE_ORIGIN;
  const localSite = process.env.MATH24_LOCAL_SERVE_SITE === '1';
  const port = Number(process.env.PORT || process.env.MATH24_MATCH_PORT || 8767);
  const origin = onlineOrigin || (localSite ? 'http://127.0.0.1:' + port : null);
  const url = onlineOrigin
    ? process.env.MATH24_ONLINE_SUPABASE_URL
    : process.env.MATH24_LOCAL_SUPABASE_URL || 'http://127.0.0.1:54321';
  const prefix = onlineOrigin ? 'MATH24_ONLINE_SUPABASE_' : 'MATH24_LOCAL_SUPABASE_';
  const publicKey = process.env[prefix + 'PUBLISHABLE_KEY'];
  const serverKey = process.env[prefix + 'SERVER_KEY'];
  if ((onlineOrigin ? !httpsOrigin(onlineOrigin) || !httpsOrigin(url) : !LOOPBACK.test(url))
      || !Number.isInteger(port) || port < 1024 || port > 65535
      || !validKey(publicKey, 'anon') || !validKey(serverKey, 'service_role')) {
    throw new Error('Configure a project URL and distinct public and server role keys.');
  }
  const turnstileSiteKey = process.env.MATH24_TURNSTILE_SITE_KEY;
  if (turnstileSiteKey && !/^[A-Za-z0-9_-]{8,128}$/.test(turnstileSiteKey)) {
    throw new Error('Invalid Turnstile public site key.');
  }
  const assets = origin ? hostedSite({supabaseUrl: url, publicKey, origin, turnstileSiteKey}) : null;
  const config = {auth: {persistSession: false, autoRefreshToken: false}, db: {retry: false, timeout: 5000}};
  const admin = createClient(url, serverKey, config);
  const publicClient = createClient(url, publicKey, config);
  await rpc(admin, 'math24_seed_puzzles', {p_puzzles: buildBank()});
  serveMatch({admin, publicClient, port, origin, assets}).listen(port, onlineOrigin ? '0.0.0.0' : '127.0.0.1', () => {
    process.stdout.write('Math 24 match service is ready.\n');
  });
}

if (require.main === module) main().catch(() => {
  process.stderr.write('Could not initialize the Math 24 match service. Check the reviewed migration and service configuration.\n');
  process.exitCode = 1;
});
module.exports = {buildBank};

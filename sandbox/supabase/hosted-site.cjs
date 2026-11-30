'use strict';

const {readFileSync} = require('node:fs');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '../..');
const FIELDS = {
  rooms: {
    id: 'id', code: 'code', ownerId: 'owner_id', status: 'status', name: 'name',
    count: 'question_count', duration: 'duration_minutes', mode: 'mode', difficulty: 'difficulty',
    ranking: 'ranking_mode', mixEasy: 'mix_easy', mixMedium: 'mix_medium', mixHard: 'mix_hard',
    hostRole: 'host_role',
  },
  members: {actor: 'user_id', name: 'nickname', ready: 'is_ready'},
};

function hostedSite({supabaseUrl, publicKey, origin, turnstileSiteKey}) {
  const assets = new Map();
  const add = (route, type, content) => assets.set(route, {type, content});
  const file = (route, type, name) => add(route, type, readFileSync(path.resolve(ROOT, name)));
  const script = '<script defer src="./lobby.js">';
  const lobby = readFileSync(path.join(ROOT, 'sandbox/lobby.html'), 'utf8')
    .replace('<body>', '<body data-lobby-backend="supabase">')
    .replaceAll('ห้องทดสอบ Multiplayer', 'Multiplayer Online')
    .replace('เริ่มรอบทดสอบ', 'เริ่มการแข่งขัน')
    .replace('จบรอบทดสอบ', 'จบการแข่งขัน')
    .replace('href="./index.html"', 'href="https://kanison1111.github.io/math24-advanced/"')
    .replace(script, [
      '<script defer src="./supabase-sdk.js"></script>',
      '<script defer src="./supabase-config.js"></script>',
      '<script defer src="./supabase-adapter.js"></script>',
      script,
    ].join('\n  '));
  add('/', 'text/html', lobby);
  const config = {
    url: supabaseUrl, key: publicKey, fields: FIELDS, matchUrl: origin,
    admissions: true, batchInvites: true, snapshotRpc: true, turnstileSiteKey,
  };
  add('/supabase-config.js', 'text/javascript', 'globalThis.math24SupabaseConfig = ' + JSON.stringify(config) + ';');
  file('/supabase-sdk.js', 'text/javascript', 'sandbox/supabase/node_modules/@supabase/supabase-js/dist/umd/supabase.js');
  file('/supabase-adapter.js', 'text/javascript', 'sandbox/supabase/adapter.js');
  file('/lobby.js', 'text/javascript', 'sandbox/lobby.js');
  file('/theme.css', 'text/css', 'theme.css');
  file('/singleplayer.css', 'text/css', 'singleplayer.css');
  file('/multiplayer.css', 'text/css', 'multiplayer.css');
  file('/index.html', 'text/html', 'index.html');
  file('/math24-rules.js', 'text/javascript', 'math24-rules.js');
  file('/multiplayer.html', 'text/html', 'multiplayer.html');
  file('/multiplayer.js', 'text/javascript', 'multiplayer.js');
  return assets;
}

module.exports = {hostedSite};

const {test} = require('node:test');
const assert = require('node:assert/strict');
const {sections, rank, status, likely} = require('../public/cross-order.js');

const T = (ticker, regime, gap_pct, cross_prob, sessions_since_cross, extra = {}) =>
  ({ticker, regime, gap_pct, cross_prob, sessions_since_cross, est_sessions_to_cross: null, ...extra});
// Valores reales de la lista del 28-nov-2026
const LIST = [
  T('META', 'golden', 0.18, 0.568, 46), T('MSFT', 'golden', 7.96, 0.033, 73), T('AAPL', 'golden', 10.13, 0.0001, 320),
  T('QQQ', 'golden', 1.16, 0.681, 384), T('TSLA', 'death', -0.36, 0.796, 89), T('NEE', 'death', -1.16, 0.545, 60),
  T('AVGO', 'death', -4.47, 0.116, 28), T('NVDA', 'death', -4.54, 0.044, 6), T('HIMS', 'death', -16.73, 0.00003, 248),
  {ticker: 'ROTO', error: 'Sin datos de Yahoo'},
];
const names = sec => sec.items.map(d => d.ticker);

test('cruces: por cruzar a Golden, Golden firme por antigüedad, Golden en riesgo, Death menos lejos', () => {
  const [toGolden, golden, toDeath, death, err] = sections(LIST, 'cruces');
  assert.deepEqual(names(toGolden), ['TSLA', 'NEE']);
  assert.deepEqual(names(golden), ['MSFT', 'AAPL']);
  assert.deepEqual(names(toDeath), ['QQQ', 'META']);
  assert.deepEqual(names(death), ['AVGO', 'NVDA', 'HIMS']);
  assert.deepEqual(names(err), ['ROTO']);
});

test('riesgo: Golden por cruzar a Death primero, Death por antigüedad, Golden firme al final', () => {
  const [toDeath, death, golden] = sections(LIST, 'riesgo');
  assert.deepEqual(names(toDeath), ['QQQ', 'META']);
  assert.deepEqual(names(death), ['NVDA', 'AVGO', 'NEE', 'TSLA', 'HIMS']);
  assert.deepEqual(names(golden), ['MSFT', 'AAPL']);
});

test('ningún ticker se pierde ni se repite en ningún modo', () => {
  for (const mode of ['cruces', 'riesgo']) {
    const all = sections(LIST, mode).flatMap(names);
    assert.deepEqual([...all].sort(), LIST.map(d => d.ticker).sort());
  }
  assert.equal(rank(LIST).size, LIST.length);
  assert.equal(rank(LIST).get('TSLA'), 0);
});

test('las secciones vacías se devuelven igual (para mostrar "ninguno por ahora")', () => {
  const s = sections([T('AAPL', 'golden', 10, 0.001, 300)], 'cruces');
  assert.deepEqual(s.map(x => x.items.length), [0, 1, 0, 0]);
});

test('estado: probabilidad cuando es probable, brecha cuando no, y barra solo desde 5 %', () => {
  const tsla = status(LIST[4]);
  assert.equal(tsla.text, '▲ Golden: 80% en 20 ses');
  assert.equal(tsla.tone, 'golden');
  assert.equal(tsla.fill, 0.796);
  const meta = status(LIST[0]);                    // en Golden pero a punto de cruzar a Death
  assert.equal(meta.text, '▼ Death: 57% en 20 ses');
  assert.equal(meta.tone, 'death');
  const avgo = status(LIST[6]);                    // 11,6 %: no es "probable", pero la barra se dibuja
  assert.equal(avgo.text, 'sin giro · brecha -4.47%');
  assert.equal(avgo.tone, 'none');
  assert.equal(avgo.fill, 0.116);
  assert.equal(status(LIST[2]).text, 'firme · brecha +10.13%');
  assert.equal(status(LIST[2]).fill, null);
  assert.equal(status(LIST[9]).text, 'Sin datos de Yahoo');
});

test('sin probabilidad medida (SMA u otras medias) usa la estimación de sesiones', () => {
  const d = T('X', 'death', -0.5, null, 30, {est_sessions_to_cross: 8.4});
  assert.equal(likely(d), true);
  assert.equal(status(d).text, '▲ Golden en ~8–17 ses');
  assert.equal(status(d).fill, null);
  assert.equal(likely(T('Y', 'death', -3, null, 30, {est_sessions_to_cross: 45})), false);
  assert.equal(likely(T('Z', 'death', -3, undefined, 30)), false);
});

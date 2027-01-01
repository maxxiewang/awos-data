import test from 'node:test'
import {forecast} from '../server/momentum-forecast.mjs'
import assert from 'node:assert/strict'
import {analyze, change, median, minute, rate, state, windows} from '../server/momentum-model.mjs'

test('hourly slope across windows resists an isolated spike', () => {
  const values = Array.from({length:61},(_,i) => 21+i/50)
  values[59] = 35
  for (const w of windows) assert.equal(rate(values,60,w),1.2)
  assert.equal(rate(values,14,15),null)
  assert.equal(median([1,2,null,3,4]),2.5)
  assert.equal(median([null]),null)
})

test('missing current value or long gap is not flat weather', () => {
  const values = Array(61).fill(12)
  values[60] = null
  assert.equal(rate(values,60,15),null)
  assert.equal(rate(values,59,15),0)
  values.fill(null,40,44)
  assert.equal(rate(values,59,30),null)
})

test('state compares adjacent non-overlapping windows', () => {
  const r = Array(46).fill(null)
  r[15] = 1.5
  r[30] = 0.9
  assert.equal(change(r,30,15),-0.6)
  assert.equal(state(r,30,15),'升温减速')
  assert.equal(state(r,45,15),'数据不足')
  r[30] = 0
  r[45] = 0.6
  assert.equal(state(r,45,15),'二次升温')
})

test('reversed runway, stale data and asynchronous sensors across midnight', () => {
  const end = '2026-12-31T16:14:00Z'
  const rows = Array.from({length:20},(_,i) => ({
    observed_at:new Date(Date.parse(end)-(30-i)*minute).toISOString(),
    runway:'01/19',stations:{'01':{temperature_c:11-i/100},'19':{temperature_c:i===19?null:11}}
  }))
  const data = analyze({rows,settlement:['19/01','END'],end})
  assert.equal(data.stale,true)
  assert.equal(data.points.length,2)
  assert.equal(data.points[0].main,true)
  assert.equal(data.points[0].rates[15].at(-1),-0.6)
  assert.equal(data.points[1].rates[15].at(-1),null)
  assert.equal(analyze({rows:[],end}),null)
})

test('Qingdao 34 at 13:50 retains irregular 2–3 minute readings', () => {
  const readings = [[19,-2.15],[21,-2.15],[23,-1.85],[26,-1.95],[28,-1.95],
    [30,-2.25],[32,-1.85],[34,-1.65],[36,-1.75]]
  const values = Array(37).fill(null)
  for (const [i,v] of readings) values[i] = v
  assert.equal(rate(values,36,15),1.5)
  assert.equal(rate(values,35,15),null)
  assert.equal(rate(values,36,5),1.5)
})

test('two-minute reports support all windows, including odd comparison boundaries', () => {
  const values = Array.from({length:125},(_,i) => i%2 ? null : -3+i/60)
  for (const width of windows) {
    const rates = values.map((_,i) => rate(values,i,width))
    assert.equal(rates[124],1)
    assert.equal(change(rates,124,width),0)
  }
  values[118] = null
  assert.equal(rate(values,124,15),null)
})

test('previous window uses only observations at or before its boundary', () => {
  const rates = Array(31).fill(null)
  rates[14] = 1
  rates[16] = 3
  rates[30] = 2
  assert.equal(change(rates,30,15),1)
  rates[14] = null
  assert.equal(change(rates,30,15),null)
})

const sensor = {runway:'16/34', name:'34'}
function series(count=150, step=0.04) {
  const time = i => new Date(Date.UTC(2027,0,1)+i*minute).toISOString()
  return {end:time(count*2), rows:Array.from({length:count},(_,i) => ({
    runway:sensor.runway, observed_at:time(i*2), collected_at:time(i*2+1),
    received_at:time(i*2+2), stations:{34:{temperature_c:i*step}}
  }))}
}

test('forecast accounts for receipt delay and scores only matured outcomes', () => {
  const input = series()
  const {now,predictions,cases} = forecast(input,sensor)
  assert.deepEqual(predictions.map(p => p.lead),[10,20,30])
  for (const p of predictions) {
    assert.ok(p.useTrend)
    assert.equal(p.target, now+p.lead*minute)
    assert.ok(Math.abs(p.value-(149*0.04+1.2*0.6*(p.lead+2)/60))<1e-6)
    assert.ok(p.stats.trend<p.stats.hold)
  }
  assert.ok(cases.flat().every(c => c.target+10*minute<=now))
})

test('forecast holds during warmup and ties, suppresses stale or missing data', () => {
  for (const input of [series(24),series(150,0)]) {
    const {predictions} = forecast(input,sensor)
    assert.equal(predictions.length,3)
    assert.ok(predictions.every(p => !p.useTrend && p.value===p.hold))
  }
  const input = series()
  input.end = new Date(Date.parse(input.end)+9*minute).toISOString()
  assert.deepEqual(forecast(input,sensor).predictions,[])
  assert.deepEqual(forecast(series(10),sensor).predictions,[])
})

test('future arrivals and late backfills cannot change earlier forecasts', () => {
  const input = series()
  const row = input.rows.splice(100,1)[0]
  const before = forecast(input,sensor)
  row.stations[34].temperature_c = 45
  row.received_at = new Date(Date.parse(input.end)+minute).toISOString()
  input.rows.push(row)
  assert.deepEqual(forecast(input,sensor),before)
  row.received_at = input.end
  assert.deepEqual(forecast(input,sensor).cases,before.cases)
})

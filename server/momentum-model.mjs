// All indices are minutes relative to the latest observed minute, in ascending order.
export const windows = [5, 15, 30, 60]
export const minute = 60000
export const span = 180

export function median(values) {
  const sorted = values.filter(Number.isFinite).sort((a,b) => a-b)
  const n = sorted.length
  return n ? (sorted[Math.floor((n-1)/2)] + sorted[Math.floor(n/2)]) / 2 : null
}

// Use real observation times. A regular 2–3 minute cadence is normal.
export const maxInterval = 3
export function rate(values, end, width) {
  const start = end - width
  if (start < 0 || !Number.isFinite(values[end])) return null
  const samples = []
  for (let i = start; i <= end; i++) {
    if (!Number.isFinite(values[i])) continue
    if (samples.length && i - samples.at(-1) > maxInterval) return null
    samples.push(i)
  }
  if (samples[0] - start > 2 || samples.length < Math.ceil(width/3)) return null

  // Robust pairwise slope. Skip very short pairs to limit rounding noise.
  const slopes = []
  for (const i of samples) {
    for (const j of samples) {
      if (i-j < width/3) break
      slopes.push((values[i]-values[j])*60/(i-j))
    }
  }
  const result = median(slopes)
  return result == null ? null : Math.round(result*1e6)/1e6
}

// A window boundary may fall between reports. Never look past the boundary.
export function atOrBefore(values, target) {
  for (let i=target; i>=target-2; i--) {
    if (Number.isFinite(values[i])) return i
  }
  return target
}

export function analyze({rows, settlement, end}) {
  const last = rows.length ? Math.max(...rows.map(r => Date.parse(r.observed_at))) : null
  if (last == null) return null
  const [route, side] = settlement || []
  const target = route?.split('/')[side === 'END' ? 1 : 0]
  const reverse = route?.split('/').reverse().join('/')
  const size = span + Math.max(...windows) + 1
  const start = Math.floor(last/minute) - size + 1
  const sensors = new Map()
  for (const {runway, observed_at, stations} of rows) {
    const i = Math.floor(Date.parse(observed_at)/minute)-start
    if (i < 0) continue
    for (const name of [...runway.split('/'), 'MID']) {
      const value = stations[name]?.temperature_c
      const id = runway+' '+name
      if (!sensors.has(id)) {
        sensors.set(id, {id, name, runway, main:name === target && (runway === route || runway === reverse),
          latest:i, values:Array(size).fill(null)})
      }
      const sensor = sensors.get(id)
      sensor.latest = Math.max(sensor.latest,i)
      sensor.values[i] = Number.isFinite(value) ? value : null
    }
  }
  const points = [...sensors.values()].filter(p => p.name !== 'MID' || p.values.some(Number.isFinite))
  points.sort((a,b) => Number(b.main)-Number(a.main) || a.id.localeCompare(b.id))
  for (const p of points) {
    p.rates = Object.fromEntries(windows.map(w => [w, p.values.map((_,i) => rate(p.values,i,w))]))
  }
  const times = Array.from({length:size}, (_,i) => (start+i)*minute)
  return {points, times, last, stale:Date.parse(end)-last > 10*minute}
}

export function change(rates, i, width) {
  const previous = rates[atOrBefore(rates,i-width)]
  if (rates[i] == null || previous == null) return null
  return Math.round((rates[i]-previous)*1e6)/1e6
}

export function state(rates, i, width) {
  const v = rates[i], d = change(rates,i,width)
  if (v == null) return '数据不足'
  if (v < -0.2) return '降温'
  if (v <= 0.2) return '平稳'
  if (d == null) return '升温'
  const prev = atOrBefore(rates,i-width)
  if (rates[prev] <= 0.2 && rates[atOrBefore(rates,prev-width)] > 0.2) return '二次升温'
  if (d > 0.3) return '加速升温'
  if (d < -0.3) return '升温减速'
  return '稳定升温'
}

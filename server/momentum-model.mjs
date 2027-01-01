// All indices are minutes relative to the latest observed minute, in ascending order.
export const windows = [5, 15, 30, 60]
export const minute = 60000
export const span = 180

export function median(values) {
  const sorted = values.filter(Number.isFinite).sort((a,b) => a-b)
  const n = sorted.length
  return n ? (sorted[Math.floor((n-1)/2)] + sorted[Math.floor(n/2)]) / 2 : null
}

// Median of slopes separated by half a window. A single spike affects at most
// two pairs. Never interpolate gaps or estimate a current rate from old data.
export function rate(values, end, width) {
  const start = end - width
  if (start < 0 || !Number.isFinite(values[end])) return null
  const lag = Math.ceil(width/2)
  const slopes = []
  let missing = 0, gap = 0
  for (let i = start; i <= end; i++) {
    if (!Number.isFinite(values[i])) {
      missing++
      if (++gap > 3) return null
      continue
    }
    gap = 0
    if (i-lag >= start && Number.isFinite(values[i-lag]))
      slopes.push((values[i]-values[i-lag])*60/lag)
  }
  if (missing > width*0.25 || slopes.length < Math.ceil((width-lag+1)/2)) return null
  const result = median(slopes)
  return result == null ? null : Math.round(result*1e6)/1e6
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
          values:Array(size).fill(null)})
      }
      sensors.get(id).values[i] = Number.isFinite(value) ? value : null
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
  if (rates[i] == null || rates[i-width] == null) return null
  return Math.round((rates[i]-rates[i-width])*1e6)/1e6
}

export function state(rates, i, width) {
  const v = rates[i], d = change(rates,i,width)
  if (v == null) return '数据不足'
  if (v < -0.2) return '降温'
  if (v <= 0.2) return '平稳'
  if (d == null) return '升温'
  if (rates[i-width] <= 0.2 && rates[i-2*width] > 0.2) return '二次升温'
  if (d > 0.3) return '加速升温'
  if (d < -0.3) return '升温减速'
  return '稳定升温'
}

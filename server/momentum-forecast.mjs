import {median, minute, rate} from './momentum-model.mjs'

export const leads = [10,20,30]

// Results are only knowable once the target observation has arrived.
function errors(cases, now) {
  const recent = cases.filter(c => c.verified <= now && c.target >= now-180*minute)
  const mean = key => recent.length ? recent.reduce((sum,c) => sum+c[key],0)/recent.length : null
  return {n:recent.length, trend:mean('trend'), hold:mean('hold')}
}

function estimate(samples, now, index=samples.length-1) {
  const latest = samples[index]
  if (!latest || now-latest.time > 10*minute || latest.value == null) return null
  const values = Array(61).fill(null)
  for (let i=index; i>=0; i--) {
    const age = Math.round((latest.time-samples[i].time)/minute)
    if (age>60) break
    if (samples[i].available <= now) values[60-age] = samples[i].value
  }
  const slopes = [15,30,60].map(w => rate(values,60,w)).filter(Number.isFinite)
  if (slopes.length < 2) return null
  return {latest, slope:median(slopes)}
}

function predict({latest,slope}, now, lead, stats) {
  const target = now + lead*minute
  // Experimental damped trend. Include the observation delay in the horizon.
  const hold = latest.value
  const trend = hold + 0.6*slope*(target-latest.time)/(60*minute)
  const useTrend = stats.n >= 20 && stats.trend < stats.hold
  return {lead, target, hold, trend, stats, useTrend, value:useTrend ? trend : hold}
}

export function forecast(payload, point) {
  const now = Date.parse(payload.end)
  const samples = payload.rows.filter(r => r.runway===point.runway).map(r => {
    const time = Date.parse(r.observed_at)
    const available = Math.max(time, Date.parse(r.received_at), Date.parse(r.collected_at))
    const v = r.stations[point.name]?.temperature_c
    return {time, available, value:Number.isFinite(v) ? v : null}
  }).filter(s => s.available<=now).sort((a,b) => a.time-b.time)

  const cases = leads.map(() => [])
  // Replay at receipt time. Ignore late backfills as forecast origins.
  let nextArrival = Infinity
  const origins = []
  for (let i=samples.length-1; i>=0; i--) {
    if (samples[i].available < nextArrival) origins.push(i)
    nextArrival = Math.min(nextArrival,samples[i].available)
  }
  for (const i of origins.reverse()) {
    const issue = samples[i].available
    const model = estimate(samples,issue,i)
    if (!model) continue
    leads.forEach((lead,k) => {
      const target = issue+lead*minute
      // Freeze verification after a ten-minute delivery grace period.
      const verified = target+10*minute
      if (verified>now) return
      let truth = null
      for (let j=i+1; j<samples.length; j++) {
        const s = samples[j]
        if (s.time>target+1.5*minute) break
        if (s.available<=verified && s.value!=null && Math.abs(s.time-target)<=1.5*minute &&
            (!truth || Math.abs(s.time-target)<Math.abs(truth.time-target))) truth=s
      }
      if (!truth) return
      const stats = errors(cases[k],issue)
      const pred = predict(model,issue,lead,stats)
      const error = v => Math.abs(v-truth.value)
      cases[k].push({issue,target,verified,
        trend:error(pred.trend),hold:error(pred.hold),chosen:error(pred.value)})
    })
  }
  const model = estimate(samples,now)
  const predictions = model ? leads.map((lead,k) => predict(model,now,lead,errors(cases[k],now))) : []
  return {now, predictions, cases}
}

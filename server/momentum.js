import {forecast} from './momentum-forecast.mjs'
import {analyze, atOrBefore, maxInterval, change, median, minute, span, state, windows} from './momentum-model.mjs'

const $ = id => document.getElementById(id)
const cities = {ZSPD:'上海',ZSQD:'青岛',ZBAA:'北京',ZGGG:'广州',ZGSZ:'深圳',ZHHH:'武汉',ZUCK:'重庆',ZUUU:'成都'}
const colors = {5:'#b45b12',15:'#007673',30:'#326bc4',60:'#8654b6'}
const clock = t => new Date(t+8*3600000).toISOString().slice(11,16)
const num = v => v == null ? '—' : v.toFixed(2)
const signed = v => v > 0 ? '+'+num(v) : num(v)
const tone = v => v > 0.2 ? 'up' : v < -0.2 ? 'down' : ''
const label = p => (p.name === 'MID' ? p.id : p.name)+(p.main ? ' · 结算点' : '')
let city, token = '', request, data, selected, width = 15, cursor = null
let lines, point, last, readingIndex

$('cities').innerHTML = Object.entries(cities).map(([id,name]) =>
  `<button data-city="${id}">${name}</button>`).join('')
$('cities').onclick = e => {
  if (e.target.dataset.city) location.hash = e.target.dataset.city
}
$('windows').innerHTML = windows.map(w => `<button data-width="${w}">${w} 分</button>`).join('')
$('windows').onclick = e => {
  if (!e.target.dataset.width) return
  width = Number(e.target.dataset.width)
  render()
}
$('compare').onchange = render
$('sensor').onchange = () => { selected = $('sensor').value; render() }
$('field').onclick = e => {
  if (!e.target.dataset.id) return
  selected = e.target.dataset.id
  render()
}

function renderForecast() {
  const {now,predictions} = point.forecast
  const available = predictions.length > 0
  $('issued').textContent = available
    ? clock(now)+' 起报 · '+label(point)+' · 实测 '+num(predictions[0].hold)+'°C · 多窗口综合'
    : '观测过期、缺测或有效趋势窗口不足，暂停预估'
  $('verification').hidden = !available
  $('outlook').hidden = !available
  $('outlook').innerHTML = predictions.map(p => {
    const tomorrow = clock(p.target)<clock(now) ? '次日 ' : ''
    return `<div>+${p.lead} 分钟 <span>${tomorrow}${clock(p.target)}</span>
      <strong>${p.useTrend ? p.value.toFixed(1) : num(p.value)}°C</strong>
      <small>${p.useTrend?'趋势外推':p.stats.n<20?'样本少 · 维持原温':'维持原温'}</small></div>`
  }).join('')
  $('scores').innerHTML = predictions.map(({lead,stats}) =>
    `<tr><td>${lead} 分钟</td><td>${num(stats.trend)}</td><td>${num(stats.hold)}</td><td>${stats.n}</td></tr>`).join('')
}

function render() {
  if (!data) return
  const {points,times} = data
  last = times.length-1
  point = points.find(p => p.id === selected) || points[0]
  if (data.payload) {
    point.forecast ??= forecast(data.payload,point)
    renderForecast()
  }
  selected = point.id
  $('sensor').value = selected
  $('title').textContent = cities[city]+' · '+city
  for (const b of $('windows').children) b.setAttribute('aria-pressed', Number(b.dataset.width) === width)
  const rates = point.rates[width]
  readingIndex = last-point.latest <= 2 ? point.latest : last
  const valid = points.map(p => p.rates[width][readingIndex]).filter(Number.isFinite)
  const stats = [
    [(data.stale?'末次速率':'当前速率')+' · '+clock(times[readingIndex]),signed(rates[readingIndex]),'°C/h'],
    ['较前 '+width+' 分钟',signed(change(rates,readingIndex,width)),'°C/h'],
    ['动力状态',state(rates,readingIndex,width),''],
    ['全场升温 / 有效测点',valid.length ? valid.filter(v => v > 0.2).length+' / '+valid.length : '—','']
  ]
  $('stats').innerHTML = stats.map(([title,v,unit]) =>
    `<div><span class="muted">${title}</span><b>${v} <small>${unit}</small></b></div>`).join('')
  lines = [width,...($('compare').checked ? windows.filter(w => w !== width) : [])].map(w =>
    ({name:w+' 分',color:colors[w],values:point.rates[w]}))
  lines.push({name:'全场 '+width+' 分中位',field:true,color:'#61778c',
    values:times.map((_,i) => median(points.map(p => p.rates[width][i])))})
  $('field').innerHTML = points.map(p => `<tr class="${p===point?'active':''}">
    <td><button data-id="${p.id}">${label(p)}</button></td><td>${clock(times[p.latest])}</td><td>${num(p.values[p.latest])}</td>
    ${windows.map(w => cell(p.rates[w][p.latest])).join('')}</tr>`).join('')
  let history = ''
  const r = point.rates[15]
  // Follow the same comparison boundary as change() so adjacent rows agree.
  for (let i=readingIndex; i>last-span; i=atOrBefore(r,i-15)) {
    history += `<tr><td>${clock(times[i])}</td>${cell(r[i])}${cell(change(r,i,15))}
      ${cell(median(points.map(p => p.rates[15][i])))}<td>${state(r,i,15)}</td></tr>`
  }
  $('history').innerHTML = history
  draw()
}
function cell(v) {
  return `<td class="${tone(v)}">${signed(v)}</td>`
}

const left = 54, right = 22
function plot(canvas, series, index, zero) {
  const w = canvas.clientWidth, h = canvas.clientHeight
  const ratio = devicePixelRatio || 1
  canvas.width = w*ratio
  canvas.height = h*ratio
  const ctx = canvas.getContext('2d')
  ctx.scale(ratio,ratio)
  const first = last-span
  const values = series.flatMap(s => s.values.slice(first)).filter(Number.isFinite)
  ctx.font = '12px system-ui'
  ctx.fillStyle = '#567085'
  ctx.textAlign = 'center'
  if (!values.length) {
    ctx.fillText('暂无有效数据',w/2,h/2)
    return
  }
  if (zero) values.push(0)
  const low = Math.min(...values), high = Math.max(...values)
  const step = Math.max(0.1,Math.ceil((high-low)*10/4)/10)
  let min = Math.floor(low/step)*step
  if (high-low < 0.2) min -= step
  const ticks = Math.max(4,Math.ceil((high-min)/step))
  const x = i => left+(i-first)*(w-left-right)/span
  const y = v => h-27-(v-min)/(ticks*step)*(h-40)
  function rule(a,b,c,d,color) {
    ctx.strokeStyle = color
    ctx.beginPath()
    ctx.moveTo(a,b)
    ctx.lineTo(c,d)
    ctx.stroke()
  }
  ctx.textAlign = 'right'
  for (let j=0; j<=ticks; j++) {
    const v = min+j*step
    rule(left,y(v),w-right,y(v),Math.abs(v)<1e-6?'#8aa0b3':'#e4ebf1')
    ctx.fillText((Math.round(v*10)/10).toFixed(1),left-8,y(v)+4)
  }
  ctx.textAlign = 'center'
  for (let i=first; i<=last; i+=w<520?60:30)
    ctx.fillText(clock(data.times[i]),x(i),h-6)
  rule(x(index),10,x(index),h-27,'#93a9ba')
  for (const s of [...series].reverse()) {
    ctx.strokeStyle = ctx.fillStyle = s.color
    ctx.lineWidth = s===series[0] ? 2.3 : 1.5
    ctx.setLineDash(s.field ? [5,4] : [])
    ctx.beginPath()
    let previous = -Infinity
    for (let i=first; i<=last; i++) {
      const v = s.values[i]
      if (v == null) continue
      if (i-previous > maxInterval) ctx.moveTo(x(i),y(v))
      else ctx.lineTo(x(i),y(v))
      previous = i
    }
    ctx.stroke()
    if (s.values[index]!=null) {
      ctx.beginPath()
      ctx.arc(x(index),y(s.values[index]),4,0,2*Math.PI)
      ctx.fill()
    }
  }
}
function draw() {
  if (!data) return
  const i = cursor == null ? readingIndex : last-(data.times[last]-cursor)/minute
  $('legend').innerHTML = lines.map(s =>
    `<span class="${s.field?'field':''}" style="color:${s.color}">${s.name} ${signed(s.values[i])}</span>`).join('')
  $('reading').textContent = clock(data.times[i])+' · '+num(point.values[i])+' °C'
  plot($('speed'),lines,i,true)
  plot($('temp'),[{values:point.values,color:'#007673'}],i,false)
}
for (const canvas of [$('speed'),$('temp')]) {
  canvas.onpointermove = canvas.onpointerdown = e => {
    const f = (e.clientX-canvas.getBoundingClientRect().left-left)/(canvas.clientWidth-left-right)
    const index = last-span+Math.round(Math.max(0,Math.min(1,f))*span)
    const nearest = [index,index-1,index+1,index-2,index+2].find(i =>
      i >= last-span && point.values[i] != null)
    cursor = data.times[nearest ?? index]
    draw()
  }
  canvas.ondblclick = () => {cursor=null; draw()}
  canvas.onpointerleave = e => {if (e.pointerType==='mouse') canvas.ondblclick()}
  canvas.onkeydown = e => {
    if (e.key==='Escape') return canvas.ondblclick()
    if (!['ArrowLeft','ArrowRight'].includes(e.key)) return
    e.preventDefault()
    const step = e.key==='ArrowLeft' ? -1 : 1
    let next = cursor == null ? readingIndex : data.times.indexOf(cursor)
    for (next+=step; next>=last-span && next<=last; next+=step) {
      if (point.values[next] != null) {
        cursor = data.times[next]
        break
      }
    }
    draw()
  }
}
window.addEventListener('resize',draw)

async function load(interactive=false) {
  request?.abort()
  const current = request = new AbortController()
  const timeout = setTimeout(() => current.abort(), 12000)
  try {
    const res = await fetch('/v1/observations?city='+city+'&hours=5',{
      headers:token?{Authorization:'Bearer '+token}:{}, signal:current.signal})
    if (res.status===401 && interactive) {
      token = prompt('请输入 NAS_TOKEN，密钥仅在当前页面使用') || ''
      if (token) return load(true)
    }
    if (!res.ok) throw Error(res.status===401?'需要认证，请点击刷新':'读取失败 HTTP '+res.status)
    const payload = await res.json()
    if (current!==request) return
    data = analyze(payload)
    if (data) data.payload = payload
    $('content').hidden = !data
    $('status').className = data?.stale ? 'warn' : ''
    if (!data) {
      $('status').textContent = cities[city]+' · 最近 5 小时暂无观测'
      return
    }
    $('status').textContent = (data.stale?'观测已超过 10 分钟 · ':'')+
      '最新观测 '+clock(data.last)+' 北京时间 · 每 15 秒刷新'+
      (data.points.some(p => p.main)?'':' · 缺少结算点，显示其他测点')
    $('sensor').replaceChildren(...data.points.map(p => new Option(label(p),p.id)))
    if (cursor != null && (cursor > data.last || cursor < data.times[last-span])) cursor = null
    render()
  } catch (error) {
    if (current!==request) return
    $('verification').hidden = true
    $('outlook').innerHTML = ''
    $('issued').textContent = '更新失败，暂停预估'
    if (data) data.payload = null
    $('status').className = 'warn'
    $('status').textContent = (current.signal.aborted?'请求超时':error.message)+
      (data?' · 保留 '+clock(data.last)+' 的观测':'')
  } finally {
    clearTimeout(timeout)
    if (current===request) request=null
  }
}
function switchCity() {
  const hash = location.hash.slice(1)
  city = Object.hasOwn(cities,hash)?hash:'ZSPD'
  $('back').href = '/#'+city
  for (const b of $('cities').children) b.setAttribute('aria-pressed',b.dataset.city===city)
  selected = cursor = data = null
  $('content').hidden = true
  $('status').textContent = '正在读取观测…'
  load(true)
}
$('refresh').onclick = () => load(true)
window.onhashchange = switchCity
setInterval(() => {if (!document.hidden && !request) load()},15000)
switchCity()

// Replay owns its data, viewport and selection independently of the live chart.
;(()=>{
 const dialog=$('replay'),plot=$('detail'),mini=$('overviewPlot'),day=$('day')
 const MIN=60000,DAY=1440,hidden=new Set()
 let start,lines=[],peak,overview,left,width,selected,locked,request,visibleTimes=[]
 const clamp=(v,min,max)=>Math.max(min,Math.min(max,v))
 const clock=m=>m===DAY?'24:00':fmt(start+Math.round(m)*MIN,11,16)
 const minute=p=>(p.t-start)/MIN
 const valid=p=>p.v!=null&&p.t>=start&&p.t<start+DAY*MIN
 const todayText=()=>fmt(Date.now(),0,10)
 const peakOf=points=>points.reduce((best,p)=>valid(p)&&(!best||p.v>best.v)?p:best,null)
 const table=$('pastRows').parentNode
 table.prepend($('heat').tHead.cloneNode(true))
 $('openReplay').onclick=()=>{
   $('replayTitle').textContent=cities[city]+' · '+city+'　历史回放'
   dialog.showModal()
   loadDay(fmt(Date.now()-DAY*MIN,0,10))
 }
 $('exitReplay').onclick=()=>dialog.close()
 dialog.onclose=()=>{request?.abort(); lines=[]; pointers.clear()}
 day.onchange=()=>loadDay(day.value||todayText())
 $('dayBack').onclick=()=>loadDay(fmt(start-DAY*MIN,0,10))
 $('dayNext').onclick=()=>loadDay(fmt(start+DAY*MIN,0,10))
 $('yesterday').onclick=()=>loadDay(fmt(Date.now()-DAY*MIN,0,10))
 $('thisDay').onclick=()=>loadDay(todayText())
 async function loadDay(date){
   request?.abort()
   const c=request=new AbortController()
   const timeout=setTimeout(()=>c.abort(),15000)
   lines=[]
   pointers.clear()
   hidden.clear()
   day.max=todayText()
   day.value=date>day.max?day.max:date
   start=Date.parse(day.value+'T00:00:00+08:00')
   $('dayNext').disabled=day.value===day.max
   $('replayBody').hidden=true
   $('replayStatus').textContent='正在读取全天观测…'
   try{
     const res=await fetch('/v1/history?'+new URLSearchParams({city,date:day.value}),
       {signal:c.signal,headers:token?{Authorization:'Bearer '+token}:{}})
     if(!res.ok)throw Error()
     const data=await res.json()
     if(request!==c||!dialog.open)return
     lines=data.groups.map(runwayData).filter(r=>r.current).flatMap(r=>
       sensors(r).map(s=>({...s,rows:r.rows,points:s.points.filter(p=>p.t>=start)}))
     ).filter(s=>s.points.some(valid)).sort((a,b)=>b.main-a.main)
     if(!lines.length){
       $('replayStatus').textContent='当天暂无有效温度，请选择其他日期。'
       return
     }
     overview=lines.find(s=>s.main)
     peak=overview&&peakOf(overview.points)
     const high=peakOf(lines.flatMap(s=>s.points))
     const describe=p=>p?temperature(p.v)+' · '+fmt(p.t,11,16):'—'
     $('dayStats').innerHTML=`<span>结算点 ${overview?.name||''} 最高 <b>${describe(peak)}</b></span>
       <span>全场最高 <b>${describe(high)}</b></span><span>全天概览 · ${(overview||lines[0]).name}${overview?' 结算点':'（结算点缺测）'}</span>`
     $('jumpPeak').disabled=!peak
     $('dayKeys').replaceChildren(...lines.map(s=>{
       const b=document.createElement('button')
       b.innerHTML=swatch(s)+s.name+(s.main?' 结算':'')
       b.title=s.runway+' '+s.label
       b.setAttribute('aria-pressed','true')
       b.onclick=()=>{
         if(!hidden.delete(s.name))hidden.add(s.name)
         b.setAttribute('aria-pressed',!hidden.has(s.name))
         setWindow(left,width)
       }
       return b
     }))
     $('replayStatus').textContent=''
     $('replayBody').hidden=false
     dialog.scrollTop=0
     const noon=lines.some(s=>s.points.some(p=>valid(p)&&minute(p)>=720&&minute(p)<=840))
     setWindow(noon?720:minute(peak||high)-90,120)
   }catch{
     if(c===request&&dialog.open)$('replayStatus').textContent='读取失败，请重新选择日期或点击昨天重试。'
   }finally{clearTimeout(timeout)}
 }
 function setWindow(x,size){
   width=clamp(Math.round(size),30,DAY)
   left=clamp(Math.round(x),0,DAY-width)
   locked=false
   $('windowTime').textContent=clock(left)+' – '+clock(left+width)
   $('back30').disabled=left===0
   $('next30').disabled=left+width===DAY
   for(const b of $('durations').children)b.setAttribute('aria-pressed',+b.value===width)
   const times=new Set()
   for(const s of lines)if(!hidden.has(s.name)){
     for(const p of s.points)if(valid(p)&&minute(p)>=left&&minute(p)<=left+width)times.add(p.t)
   }
   visibleTimes=[...times].sort((a,b)=>a-b)
   select(visibleTimes.at(-1))
   paint(mini,true)
 }
 $('back30').onclick=()=>setWindow(left-30,width)
 $('next30').onclick=()=>setWindow(left+30,width)
 $('jumpPeak').onclick=()=>{
   if(hidden.delete(overview.name))$('dayKeys').children[lines.indexOf(overview)].setAttribute('aria-pressed','true')
   setWindow(minute(peak)-90,120)
   locked=true
   select(peak.t)
 }
 for(const b of $('durations').children)b.onclick=()=>setWindow(left+(width-b.value)/2,+b.value)
 for(let h=9;h<=14;h++){
   const b=document.createElement('button')
   b.textContent=clockLabel(h)+'–'+clockLabel(h+2)
   b.onclick=()=>setWindow(h*60,120)
   $('quick').insertBefore(b,$('jumpPeak'))
 }
 function clockLabel(h){return String(h).padStart(2,'0')+':00'}
 dialog.onkeydown=e=>{
   if(!lines.length||e.target===day||!['ArrowLeft','ArrowRight'].includes(e.key))return
   e.preventDefault()
   setWindow(left+(e.key==='ArrowLeft'?-1:1)*(e.shiftKey?60:15),width)
 }
 // Never use a later observation to fill an earlier cursor position.
 function select(t,show=false){
   selected=t
   const tip=$('readout')
   tip.hidden=true
   $('atTime').textContent=t?fmt(t,11)+(locked?' · 已锁定':''):'暂无观测'
   if(!t){
     $('pastRows').replaceChildren()
     paint(plot,false)
     return
   }
   const current=lines.map(s=>{
     const row=s.rows.find(r=>r.t<=t&&r.t>=start)
     const v=row&&t-row.t<=10*MIN?row.values[s.index]:null
     const bases=periods.map(m=>row&&reference(s.rows,s.index,row.t-m*MIN))
     const changes=bases.map(base=>difference(v,base?.values[s.index]))
     const info=bases.map(base=>base&&v!=null?fmt(base.t,5)+' · '+temperature(base.values[s.index]):'缺测')
     return {...s,t:row?.t,v,changes,info}
   })
   $('pastRows').innerHTML=temperatureRows(current,stamp=>t-stamp>10*MIN?'已过期':'')
   if(show||locked){
     tip.textContent=[fmt(t,11)+(locked?' · 已锁定':''),...current.filter(s=>!hidden.has(s.name))
       .map(s=>s.name+'  '+temperature(s.v)+(s.t!==t&&s.v!=null?' · '+fmt(s.t,11,16):''))].join('\n')
     tip.hidden=false
     tip.style.cssText=((t-start)/MIN-left)/width>.5?'left:12px':'right:56px'
   }
   paint(plot,false)
 }
 function paint(canvas,small){
   if(!lines.length||!canvas.clientWidth)return
   const w=canvas.clientWidth,h=canvas.clientHeight,dpr=window.devicePixelRatio||1
   if(canvas.width!==Math.round(w*dpr)||canvas.height!==Math.round(h*dpr)){
     canvas.width=Math.round(w*dpr);canvas.height=Math.round(h*dpr)
   }
   const ctx=canvas.getContext('2d')
   ctx.setTransform(dpr,0,0,dpr,0,0)
   ctx.clearRect(0,0,w,h)
   const from=small?0:left,span=small?DAY:width,end=w-(small?22:55),bottom=h-24
   const x=m=>22+(m-from)/span*(end-22)
   const active=small?[overview||lines[0]]:lines.filter(s=>!hidden.has(s.name)).reverse()
   const parts=active.map(s=>s.points.filter(p=>minute(p)>=from&&minute(p)<=from+span))
   const values=parts.flat().filter(valid).map(p=>p.v)
   const min=values.length?Math.min(...values):0,max=values.length?Math.max(...values):1
   const tick=[.05,.1,.2,.25,.5,1,2,5,10,20,50].find(v=>v*7>=max-min)||100
   const low=Math.floor((min-.2*tick)/tick)*tick,high=Math.ceil((max+.2*tick)/tick)*tick
   const y=v=>10+(high-v)/(high-low)*(bottom-10)
   function stroke(x1,y1,x2,y2,color,size=1){
     ctx.beginPath();ctx.moveTo(x1,y1);ctx.lineTo(x2,y2)
     ctx.strokeStyle=color;ctx.lineWidth=size;ctx.stroke()
   }
   ctx.textAlign='left';ctx.font='11px Menlo,monospace';ctx.fillStyle='#536788'
   ctx.setLineDash([3,3])
   if(!small&&values.length){
     for(let j=0;j<=Math.round((high-low)/tick);j++){
       const v=low+j*tick
       stroke(22,y(v),end,y(v),'#dce6f0')
       ctx.fillText(+v.toFixed(2)+'°C',end+6,y(v)+4)
     }
   }
   ctx.textAlign='center'
   const count=Math.max(2,Math.floor((end-22)/90))
   const divisions=small?(w>650?8:4):[12,8,6,4,3,2].find(n=>n<=count&&span%n===0)||2
   for(let i=0;i<=divisions;i++){
     const m=from+span*i/divisions
     stroke(x(m),8,x(m),bottom,'#dce6f0')
     ctx.fillText(clock(m),x(m),h-6)
   }
   if(!values.length)ctx.fillText(active.length?'这段时间没有观测，请拖动下方选区':'请点击图例显示测点',w/2,h/2)
   active.forEach((s,i)=>{
     ctx.strokeStyle=ctx.fillStyle=s.color
     ctx.lineWidth=small?1.6:s.main?2.8:1.5
     ctx.setLineDash(small||s.dash==='none'?[]:s.dash.split(' ').map(Number))
     ctx.beginPath()
     let prev
     for(const p of parts[i]){
       if(p.v==null){prev=null;continue}
       const a=x(minute(p)),b=y(p.v)
       if(prev&&p.t-prev<=10*MIN)ctx.lineTo(a,b)
       else ctx.moveTo(a,b)
       ctx.fillRect(a-1,b-1,2,2)
       prev=p.t
     }
     ctx.stroke()
     for(const p of parts[i]){
       if(!valid(p))continue
       const picked=!small&&p.t===selected
       if(!picked&&!(s.main&&!small&&parts[i].length<=140))continue
       ctx.beginPath();ctx.arc(x(minute(p)),y(p.v),picked?4:2.4,0,2*Math.PI);ctx.fill()
     }
   })
   ctx.setLineDash([])
   if(small){
     const a=x(left),b=x(left+width)
     ctx.fillStyle='#2964f522';ctx.fillRect(a,2,b-a,bottom)
     ctx.strokeStyle='#2964f5';ctx.lineWidth=1;ctx.strokeRect(a,2,b-a,bottom)
     for(const edge of [a,b])stroke(edge,10,edge,bottom-6,'#2964f5',5)
   }else if(selected){
     const a=x((selected-start)/MIN)
     stroke(a,5,a,bottom,locked?'#2563eb':'#8398ad')
   }
   if(peak&&minute(peak)>=from&&minute(peak)<=from+span&&active.includes(overview)){
     ctx.fillStyle='#dc6900';ctx.beginPath()
     ctx.arc(x(minute(peak)),y(peak.v),4,0,Math.PI*2);ctx.fill()
   }
 }
 const pointers=new Map()
 let drag
 function fraction(canvas,e){
   const box=canvas.getBoundingClientRect()
   return clamp((e.clientX-box.left-22)/(box.width-(canvas===mini?44:77)),0,1)
 }
 function pick(e,freeze){
   if(!visibleTimes.length)return
   const target=start+(left+fraction(plot,e)*width)*MIN
   const t=visibleTimes.reduce((a,b)=>Math.abs(a-target)<=Math.abs(b-target)?a:b)
   if(freeze)locked=!locked
   if(t!==selected||freeze||$('readout').hidden)select(t,true)
 }
 function pinch(){
   const [a,b]=pointers.values()
   return {distance:Math.max(.01,Math.abs(a-b)),center:(a+b)/2}
 }
 for(const canvas of [plot,mini]){
   canvas.onpointerdown=e=>{
     if(e.button!==0||!lines.length||pointers.size>=2||(pointers.size&&canvas!==drag.canvas))return
     canvas.setPointerCapture(e.pointerId)
     const pos=fraction(canvas,e)
     pointers.set(e.pointerId,pos)
     drag={canvas,pos,left,width,moved:false}
     if(pointers.size===2){
       drag.zoom=pinch()
       drag.moved=true
     }else if(canvas===mini){
       const a=pos*DAY-left,b=pos*DAY-left-width
       const margin=12*DAY/(canvas.clientWidth-44)
       if(Math.min(Math.abs(a),Math.abs(b))<margin&&Math.min(Math.abs(a),Math.abs(b))<width*.35)
         drag.edge=Math.abs(a)<Math.abs(b)?'left':'right'
       else if(a<0||b>0){
         setWindow(pos*DAY-width/2,width)
         drag.left=left
       }
     }
   }
   canvas.onpointermove=e=>{
     if(!lines.length)return
     const pos=fraction(canvas,e)
     if(!pointers.has(e.pointerId)){
       if(canvas===plot&&!locked&&!pointers.size&&e.pointerType!=='touch')pick(e,false)
       return
     }
     pointers.set(e.pointerId,pos)
     if(pointers.size===2){
       const now=pinch()
       const size=clamp(drag.width*drag.zoom.distance/now.distance,30,DAY)
       setWindow(drag.left+drag.width*drag.zoom.center-size*now.center,size)
       return
     }
     if(!drag.moved&&Math.abs(pos-drag.pos)*canvas.clientWidth<4)return
     drag.moved=true
     const delta=(pos-drag.pos)*(canvas===mini?DAY:-drag.width)
     if(drag.edge==='left'){
       const right=drag.left+drag.width
       const x=clamp(drag.left+delta,0,right-30)
       setWindow(x,right-x)
     }else if(drag.edge==='right'){
       setWindow(drag.left,clamp(drag.width+delta,30,DAY-drag.left))
     }else setWindow(drag.left+delta,drag.width)
   }
   canvas.onpointerup=canvas.onpointercancel=canvas.onlostpointercapture=e=>{
     if(!pointers.delete(e.pointerId))return
     if(pointers.size)drag={canvas,pos:[...pointers.values()][0],left,width,moved:true}
     else if(!drag.moved&&canvas===plot&&e.type==='pointerup')pick(e,true)
   }
 }
 plot.onpointerleave=()=>{if(!locked)$('readout').hidden=true}
 let wheel=0
 plot.addEventListener('wheel',e=>{
   if(!lines.length)return
   if(e.ctrlKey||e.metaKey){
     const size=clamp(width*Math.exp(e.deltaY*.01),30,DAY)
     setWindow(left+(width-size)*fraction(plot,e),size)
   }else if(Math.abs(e.deltaX)>Math.abs(e.deltaY)){
     wheel+=e.deltaX*width/plot.clientWidth
     const shift=Math.trunc(wheel)
     wheel-=shift
     if(shift)setWindow(left+shift,width)
   }else return
   e.preventDefault()
 },{passive:false})
 new ResizeObserver(()=>{
   if(dialog.open&&lines.length){paint(plot,false);paint(mini,true)}
 }).observe(plot)
})()

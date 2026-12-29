'use strict';

// 所有统计量来自本机接口。页面只做显示、分组切换和单位转换。
const $ = selector => document.querySelector(selector);
const $$ = selector => Array.from(document.querySelectorAll(selector));
const esc = s => String(s).replace(/[&<>"']/g, c =>
  ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
const ok = Number.isFinite;
const fmt = (x, d = 2) => ok(x) ? x.toLocaleString('zh-CN', {
  minimumFractionDigits:d, maximumFractionDigits:d
}) : '—';
const num = x => fmt(x, 0);
const pct = (x, d = 2) => ok(x) ? fmt(100*x, d)+'%' : '—';
const sign = (x, d = 2) => (x > 0 ? '+' : '') + fmt(x, d);
const ci = (r, d = 2) => `[${fmt(r.low,d)}, ${fmt(r.high,d)}]`;
const pad = n => String(n).padStart(2,'0');
const colors = {green:'#087b70', mint:'#65b7aa', light:'#b0dbd3', orange:'#e4873b', blue:'#6374ae'};
const paths = {
  overview:'M3 3h7v8H3z M14 3h7v5h-7z M3 15h7v6H3z M14 12h7v9h-7z',
  segments:'M3 5h18M3 12h14M3 19h11M6 3v4m5 3v4m-4 3v4',
  matched:'M10 8a3 3 0 1 1-6 0 3 3 0 0 1 6 0ZM2 19v-1a5 5 0 1 1 10 0v1M14 6h7l-2-2m-4 8h7m-5 6h5l-2 2',
  models:'M3 3v18h18M7 16v-5m6 5V6m6 10V9',
  predict:'M4 19l4-4m-4 4h4m-4 0v-4M7 8a4 4 0 1 0 0-.1M17 20a3 3 0 1 0 0-.1M11 8h6a3 3 0 0 1 0 6h-3a3 3 0 0 0-3 3v2',
  source:'M4 6a8 3 0 1 0 16 0 8 3 0 1 0-16 0m0 0v12a8 3 0 0 0 16 0V6M4 12a8 3 0 0 0 16 0',
  calendar:'M4 5h16v16H4z M4 10h16M8 3v4m8-4v4M8 15h1m3 0h1',
  export:'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',
  reset:'M3 4v6h6M3 10a9 9 0 1 1 1 7',
  arrow:'M4 12h16m-6-6 6 6-6 6',
  down:'m6 9 6 6 6-6',
  order:'M6 4h12v17l-3-2-3 2-3-2-3 2z M9 9h6m-6 4h4',
  clock:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 7v5l4 2',
  timer:'M20 14a8 8 0 1 1-16 0 8 8 0 1 1 16 0ZM9 2h6m-3 0v4m6 2 2-2m-8 8 3-4',
  tail:'M4 18a10 10 0 1 1 16 0M12 15l5-5M7 11l1 1m4-5v2m-1 7h2',
  info:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 11v5m0-9v.5',
  link:'M14 4h6v6m0-6L10 14M10 5H4v15h15v-6',
  save:'M6 3h12v18l-6-4-6 4z',
  check:'m5 12 4 4L19 6'
};
const icon = name => `<svg class="ico" aria-hidden="true" viewBox="0 0 24 24"><path d="${paths[name]}"/></svg>`;
const pages = {
  overview:['配送概览','按接单时刻查看非预约订单从接单到送达的时长。'],
  segments:['分组分析','比较不同条件下，接单至取餐与取餐至送达各占多长时间。'],
  matched:['同骑手对照','在同一骑手、接单时段与相近距离下，对照两组订单的平均时长。'],
  models:['模型评估','使用 10 月 23 日和 24 日的订单检验模型，测试数据未参与训练和选参。'],
  predict:['情景预测','用接单时可知的信息估计配送时长，可保存一次结果作对照。'],
  source:['数据溯源','从原始运单到非预约订单，核对样本筛选、指标定义和使用范围。']
};
const dimensions = {day:'接单日期', period:'接单时段', dist_bin:'商客距离', load_bin:'在手单量'};
const outcomes = {total:'总时长', before:'接单至取餐', after:'取餐至送达'};
const state = {
  page:'overview', metric:'time', dimension:'load_bin', mode:'active', outcome:'total',
  experiment:'scores', boost:'staged', contribution:'total', saved:null, result:null,
  inputs:null, dirty:false
};
let meta, cube, options, query='', revision=0, predictionRevision=0;
const section = (title, body, controls='', more='') =>
  `<section class="panel ${more}"><div class="panel-head"><h2>${title}</h2>${controls}</div>${body}</section>`;
const note = (s, warning=false) =>
  `<p class="notice ${warning?'warning':''}">${icon('info')}<span>${s}</span></p>`;
const buttons = (key, labels, title) =>
  `<div role="group" aria-label="${title}" class="switch">${Object.entries(labels).map(([value,label]) =>
    `<button type="button" data-key="${key}" data-val="${value}" aria-pressed="${state[key]===value}">${esc(label)}</button>`
  ).join('')}</div>`;
const card = (id,title,val,unit,sub,symbol,tone='') =>
  `<div class="kpi ${tone}"><div class="k-head">${title}<span>${icon(symbol)}</span></div>
    <div class="k-main"><strong id="${id}">${val}</strong><span>${val==='—'?'':unit}</span></div>
    <p>${sub}</p></div>`;
const legend = items => `<div class="legend">${items.map(([label,col]) =>
  `<span><i style="background:${col}"></i>${label}</span>`).join('')}</div>`;
const stageLegend = () => legend([[outcomes.before,colors.green],[outcomes.after,colors.mint]]);
const blank = (text='当前条件下没有订单') => `<div class="empty">${icon('info')}${text}</div>`;
const table = (heading, rows, name, active=-1) =>
  `<div class="tablebox" tabindex="0" role="region" aria-label="${name}"><table>
    <thead><tr>${heading.map(v=>`<th scope="col">${v}</th>`).join('')}</tr></thead>
    <tbody>${rows.map((row,i)=>`<tr class="${i===active?'selected':''}">${row.map((v,j)=>
      j?`<td>${v}</td>`:`<th scope="row">${v}</th>`).join('')}</tr>`).join('')}</tbody></table></div>`;
const details = (title,content) => `<details><summary>${title}</summary>${content}</details>`;
const readFilters = () => Object.fromEntries(Object.keys(dimensions).map(k=>[k, Number($('#'+k).value)]));
const exploratory = () => ['overview','segments'].includes(state.page);

async function api(path, init={}) {
  const res=await fetch(path,{cache:'no-store',...init});
  const obj=await res.json();
  if (!res.ok) throw new Error(obj.error||'服务器无法完成请求');
  return obj;
}
function errorBox(err){
  return `<div class="panel failure" role="alert">暂时无法读取结果，请检查本地服务。<small>${esc(err.message)}</small>
   <button class="btn primary" data-action="retry">重试</button></div>`;
}
function buildFilters(){
  options={
    day:meta.days.map(n=>[n,`10 月 ${n} 日`]),
    period:meta.periods.map((v,i)=>[i,v+' '+meta.ranges[i]]),
    dist_bin:meta.bands.map((v,i)=>[i,v]),
    load_bin:meta.loads.map((v,i)=>[i,v])
  };
  $('#filters').innerHTML=Object.entries(dimensions).map(([k,title])=>
    `<label class="filter"><span>${title}</span><select id="${k}" name="${k}" aria-label="${title}">
      <option value="-1">全部</option>${options[k].map(([id,text])=>`<option value="${id}">${esc(text)}</option>`).join('')}
    </select>${icon('down')}</label>`
  ).join('')+`<button class="btn ghost" id="reset" data-action="reset">${icon('reset')}重置</button>`;
}
async function explore(){
  if (!meta||!exploratory()) return;
  const rev=++revision, params=new URLSearchParams(readFilters()).toString();
  const link=$('#export');
  $$('#filters select').forEach(el=>el.parentElement.classList.toggle('chosen',el.value!=='-1'));
  if (cube&&params===query) { $('#view').removeAttribute('aria-busy'); link.href='/api/export.csv?'+query; link.removeAttribute('aria-disabled'); render(); return; }
  link.setAttribute('aria-disabled','true');
  link.removeAttribute('href');
  $('#view').setAttribute('aria-busy','true');
  try {
    const next=await api('/api/explore?'+params);
    if(rev!==revision) return;
    cube=next; query=params;
    link.href='/api/export.csv?'+query;
    link.removeAttribute('aria-disabled');
    $('#status').textContent=`已筛选 ${num(cube.summary.n)} 单`;
    render();
  } catch(err) {
    if(rev===revision) {
      cube=null; query=''; $('#view').innerHTML=errorBox(err);
    }
  } finally{
    if(rev===revision) $('#view').removeAttribute('aria-busy');
  }
}
function route(){
  if(!meta) return;
  const key=location.hash.slice(1);
  if(key==='content'&&$('#nav [aria-current]')){ $('#content').focus(); return; }
  state.page=Object.hasOwn(pages,key)?key:'overview';
  revision++; predictionRevision++;
  hideTip();
  $('#view').removeAttribute('aria-busy');
  $('#title').textContent=pages[state.page][0];
  $('#subtitle').textContent=pages[state.page][1];
  document.title=pages[state.page][0]+' · 城市外卖配送时长分析';
  $$('#nav a').forEach(a=>{
    if(a.hash==='#'+state.page) {
      a.setAttribute('aria-current','page');
      if(innerWidth<=740) a.scrollIntoView({block:'nearest',inline:'center'});
    } else a.removeAttribute('aria-current');
  });
  $('#filters').hidden=$('#export').hidden=!exploratory();
  $('#view').innerHTML='<p class="loading">正在读取统计结果…</p>';
  window.scrollTo(0,0);
  if(exploratory()) explore();
  else {
    render();
    if(state.page==='predict' && !state.result && !state.dirty) predict();
  }
}
function render(){
  hideTip();
  const make={overview,segments,matched,models,predict:predictionPage,source};
  $('#view').innerHTML=make[state.page]();
  drawCharts();
}
async function start(){
  try {
    meta=await api('/api/meta');
    $('#backend').innerHTML=`<i></i>${esc(meta.backend)} · 本地连接`;
    $('#date').innerHTML=icon('calendar')+esc(meta.source.period.replaceAll('-','.').replace(' 至 2022.',' – '));
    $('#export').innerHTML=icon('export')+'导出统计';
    $('#nav').innerHTML=Object.entries(pages).map(([k,[label]],i)=>
      (i===0?'<small>数据分析</small>':i===3?'<small>实验与应用</small>':'')+
      `<a href="#${k}">${icon(k)}${label}</a>`).join('');
    buildFilters(); route();
  } catch(err) {
    $('#view').innerHTML=errorBox(err);
    $('#backend').textContent='页面加载失败';
  }
}

// SVG 图按实际容器宽度布局。缺少时长的小时断开折线，真实零单独显示。
function hideTip(){ $('#tooltip').hidden=true; }
function tipFor(el,x,y){
  const tip=$('#tooltip');
  tip.innerHTML=esc(el.dataset.tip).replaceAll('\n','<br>');
  tip.hidden=false;
  const r=tip.getBoundingClientRect();
  tip.style.left=Math.max(8,Math.min(innerWidth-r.width-8,x+14))+'px';
  tip.style.top=Math.max(8,Math.min(innerHeight-r.height-8,y+15))+'px';
}
function plot(id, entries, series, unit, type='bars'){
  const el=$('#'+id);
  if(!el)return;
  const values=series.flatMap(s=>entries.map(d=>d[s.key])).filter(ok);
  if(!values.length){el.innerHTML=blank('没有达到展示门槛的分组');return;}
  const peak=Math.max(...values,1), rough=peak/4;
  const radix=10**Math.floor(Math.log10(rough));
  const step=([1,1.5,2,2.5,3,4,5,6,8,10].find(x=>x*radix>=rough)||10)*radix;
  const cap=step*Math.ceil(peak/step);
  const W=Math.max(220,Math.floor(el.clientWidth)), H=el.clientHeight||222;
  const left=unit==='单'?49:32, top=22, right=9;
  const dx=(W-left-right)/entries.length;
  const rotate=type==='bars'&&dx<(id==='errors-chart'?54:34);
  const bottom=rotate?(id==='errors-chart'?55:43):29;
  const x=i=>left+dx*(i+.5);
  const y=value=>H-bottom-(H-bottom-top)*value/cap;
  const showEvery=Math.max(1,Math.ceil((type==='line'?26:34)/dx));
  let svg=`<svg viewBox="0 0 ${W} ${H}" aria-label="${el.getAttribute('aria-label')}" role="group">
    <defs><linearGradient id="fill-${id}" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="${colors.green}" stop-opacity=".16"/>
      <stop offset="100%" stop-color="${colors.green}" stop-opacity=".01"/>
    </linearGradient></defs>`;
  for(let i=0;i<=Math.round(cap/step);i++){
    const v=i*step, Y=y(v);
    svg+=`<line x1="${left}" y1="${Y}" x2="${W-right}" y2="${Y}" class="gridline"/>
    <text x="${left-8}" y="${Y+4}" text-anchor="end">${v.toLocaleString('zh-CN')}${unit==='%'?'%':''}</text>`;
  }
  if(type==='line'){
    for(const s of series){
      let line=[];
      function stroke(){
        if(line.length>1){
          const coords=line.map(i=>`${x(i)},${y(entries[i][s.key])}`).join(' ');
          if(s.color===colors.green) svg+=`<polygon fill="url(#fill-${id})" points="${x(line[0])},${y(0)} ${coords} ${x(line.at(-1))},${y(0)}"/>`;
          svg+=`<polyline points="${coords}" fill="none" stroke="${s.color}" stroke-width="2.25" stroke-linejoin="round"/>`;
        }
        line=[];
      }
      entries.forEach((e,i)=>{if(ok(e[s.key]))line.push(i);else stroke();}); stroke();
      entries.forEach((e,i)=>{if(ok(e[s.key]))svg+=`<circle cx="${x(i)}" cy="${y(e[s.key])}" fill="white" stroke="${s.color}" r="2.6" stroke-width="1.6"/>`;});
    }
  }
  entries.forEach((e,i)=>{
    const X=x(i), bw=Math.min(44,dx*.67), value=e[series[0].key];
    const show=type!=='line'||i%showEvery===0;
    if(type==='bars'&&ok(value)){
      const color=e.color||colors.green;
      svg+=`<rect fill="${color}" x="${X-bw/2}" y="${y(value)}" width="${bw}" height="${Math.max(0,y(0)-y(value))}" rx="3"/>`;
      if(dx>36&&value>0)svg+=`<text text-anchor="middle" class="barlabel" x="${X}" y="${y(value)-7}">${unit==='%'?fmt(value,1)+'%':num(value)}</text>`;
    }
    if(rotate) svg+=`<text text-anchor="end" transform="translate(${X+5} ${H-bottom+15}) rotate(-43)">${esc(e.label)}</text>`;
    else if(show) svg+=`<text text-anchor="middle" x="${X}" y="${H-7}">${esc(e.label)}</text>`;
    svg+=`<g class="hit" tabindex="0" role="img" data-tip="${esc(e.tip)}" aria-label="${esc(e.tip)}">
      <rect x="${left+dx*i}" y="2" width="${dx}" height="${H-4}" rx="4"/></g>`;
  });
  el.innerHTML=svg+'</svg>';
}
const histogram=['<10','10–15','15–20','20–25','25–30','30–35','35–40','40–50','≥50'];
const residual=['<−20','−20至−15','−15至−10','−10至−5','−5至0','0至5','5至10','10至15','15至20','≥20'];
function annotateTables(){
  $$('.tablebox').forEach(box=>{
    box.classList.toggle('scrollable',box.scrollWidth>box.clientWidth+1);
  });
}
function drawCharts(){
  annotateTables();
  if(state.page==='overview'&&cube){
    const s=cube.summary;
    if(!ok(s.mean))return;
    const hours=readFilters().period;
    const [lo,hi]=hours===-1?[0,24]:meta.ranges[hours].split('–').map(Number);
    const h=Array.from({length:hi-lo},(_,i)=>{
      const id=lo+i, r=cube.hour.find(x=>x.hour===id)||{n:0};
      return {...r,label:pad(id),tip:`${pad(id)}:00 – ${pad(id+1)}:00\n${num(r.n)} 单\n`+
        (ok(r.mean)?`平均 ${fmt(r.mean)} 分钟\nP90　${fmt(r.p90)} 分钟`:'少于 30 单，时长未展示')};
    });
    const volume=state.metric==='n';
    plot('hour-chart',h,volume?[{key:'n',color:colors.green}]:
      [{key:'mean',color:colors.green},{key:'p90',color:colors.orange}],volume?'单':'分钟','line');
    plot('hist-chart',s.hist.map((n,i)=>({n:n/s.n*100,label:histogram[i],
      color:i>=7?colors.orange:i===s.hist.indexOf(Math.max(...s.hist))?colors.green:colors.mint,
      tip:`${histogram[i]} 分钟\n${num(n)} 单 · ${pct(n/s.n)}`})),[{key:'n'}],'%');
  }
  if($('#errors-chart')){
    const e=meta.evaluation;
    plot('errors-chart',e.residual_n.map((n,i)=>({n:n/e.models.staged.n*100,
      label:residual[i].replace('至','~'),color:i<5?colors.orange:colors.green,
      tip:`${residual[i]} 分钟\n${num(n)} 单 · ${pct(n/e.models.staged.n)}`})),[{key:'n'}],'%');
  }
}
function stacked(r,cap){
  if(!ok(r.mean)) return `<div class="stack none">${r.n?'少于 30 单':'暂无订单'}</div>`;
  return `<div class="stack" aria-label="接单至取餐 ${fmt(r.before)} 分钟，取餐至送达 ${fmt(r.after)} 分钟">
    ${['before','after'].map(k=>`<span style="width:${100*r[k]/cap}%"><em>${fmt(r[k])}</em></span>`).join('')}</div>`;
}
function cuts(key){
  return options[key].map(([id,title])=>{
    const r=cube[key].find(x=>x[key]===id)||{n:0};
    return {...r,id,title:key==='day'?'10 月 '+id+' 日':key==='period'?meta.periods[id]:title};
  });
}
function segmentBars(key){
  const rows=cuts(key), max=Math.max(...rows.map(r=>r.mean||0),1);
  const selected=readFilters()[key];
  return `<div class="segment-bars">${rows.map(r=>{
    const tip=`${r.title} · ${num(r.n)} 单\n`+(ok(r.mean)?
      `接单至取餐 ${fmt(r.before)} 分钟\n取餐至送达 ${fmt(r.after)} 分钟\n总均值 ${fmt(r.mean)} 分钟`:'样本不足');
    return `<button type="button" class="bar-row" data-cut="${key}" data-id="${r.id}" aria-pressed="${r.id===selected}"
     aria-label="${esc(tip)}，点击切换筛选" data-tip="${esc(tip)}">
      <span>${esc(r.title)}</span>${stacked(r,max)}<b>${fmt(r.mean)}</b></button>`;
  }).join('')}</div>`;
}
function overview(){
  const s=cube.summary, valid=ok(s.mean), q=meta.quality;
  const foot=valid?'':'样本不足';
  const cards=`<div class="kpis">
    ${card('k-n','非预约订单',num(s.n),'单','占主样本 '+pct(s.n/q.main),'order')}
    ${card('k-mean','平均配送时长',fmt(s.mean),'分钟',valid?'中位数 '+fmt(s.p50)+' 分钟':foot,'clock')}
    ${card('k-p90','配送时长 P90',fmt(s.p90),'分钟',valid?'约九成订单用时不超过此值':foot,'timer','blue')}
    ${card('k-tail','超过 40 分钟',ok(s.tail)?fmt(100*s.tail/s.n):'—','%',valid?'共 '+num(s.tail)+' 单':foot,'tail','orange')}
  </div>`;
  if(!valid) return cards+`<section class="panel">${blank(s.n?'不足 30 单，仅展示订单数量。请放宽筛选条件。':'当前组合没有订单，请调整筛选条件。')}
    <div class="center"><button data-action="reset" class="btn primary">查看全部订单</button></div></section>`;
  const hours=cube.hour.filter(h=>ok(h.mean));
  const peak=[...hours].sort((a,b)=>b.mean-a.mean)[0];
  const busiest=[...cube.hour].sort((a,b)=>b.n-a.n)[0];
  const byCount=state.metric==='n';
  const insight=byCount&&busiest?`${pad(busiest.hour)} 时接单量最高，共 ${num(busiest.n)} 单。`:
    peak?`已展示的小时中，${pad(peak.hour)} 时接单的平均配送时长最长，为 ${fmt(peak.mean)} 分钟。`:'每小时均少于 30 单，仅可查看单量。';
  const hourly=section('按接单小时查看',
    (byCount?legend([['订单量（单）',colors.green]]):legend([['均值（分钟）',colors.green],['P90（分钟）',colors.orange]]))+
    `<div id="hour-chart" class="plot" aria-label="接单小时趋势"></div><p class="caption">${insight}</p>`,
    buttons('metric',{time:'时长',n:'单量'},'小时趋势指标'));
  const hist=section('配送时长分布',
    `<p class="axis-note">订单占比 · 横轴为分钟</p><div id="hist-chart" class="plot" aria-label="配送时长分组占比"></div>
      <p class="caption">区间含左端点。橙色含恰好 40 分钟的订单。</p>`);
  return cards+`<div class="grid chart-grid">${hourly}${hist}</div>
    <div class="grid">${['load_bin','dist_bin'].map(k=>section(dimensions[k]+'与平均配送时长',stageLegend()+segmentBars(k),
      '<span class="unit">分钟</span>')).join('')}</div>
    <div class="bottom-line"><p>点击分组条形可切换筛选。每张分组图保留其他筛选条件，展开本维度的所有组。</p>
      <a href="#segments">查看分组明细 ${icon('arrow')}</a></div>`;
}
function segments(){
  const k=state.dimension, rows=cuts(k), selected=readFilters()[k], idx=rows.findIndex(r=>r.id===selected);
  const ratio=r=>ok(r.tail)?pct(r.tail/r.n):'—';
  const all=rows.filter(r=>ok(r.mean)).sort((a,b)=>b.mean-a.mean);
  const text=all.length?`在有时长统计的组中，${esc(all[0].title)}组均值最高，为 ${fmt(all[0].mean)} 分钟，取餐后占 ${pct(all[0].after/all[0].mean,1)}。`:'各组样本均不足 30 单。';
  return section('分段均值（分钟）',
    stageLegend()+segmentBars(k)+`<p class="caption">${text}</p>`,
    buttons('dimension',dimensions,'分组维度'))+
    section('分组明细',
      table([dimensions[k],'单量','取餐前','取餐后','均值','中位数','P90','超过 40 分钟'],
        rows.map(r=>[esc(k==='period'?r.title+' '+meta.ranges[r.id]:r.title),num(r.n),fmt(r.before),fmt(r.after),fmt(r.mean),fmt(r.p50),fmt(r.p90),ratio(r)]),
        '配送分组明细',idx)+
      `<p class="caption">时长以分钟计。少于 30 单的组仅显示单量。取餐前包含到店、等餐等环节，取餐后也可能包含其他订单的取送。</p>`,
      '<span class="unit">时间单位为分钟</span>')+
    note(`当前按${dimensions[k]}展开各组，仅保留其余三项筛选条件。点击条形可选中或取消选中一组。商客距离按球面最短距离分组，区间含左端点。在手订单指本单接单前已接、此刻仍未送达的订单。`);
}


// 补充实验随可选的 extended.json 发布，缺失时仍可查看主分析。
function coverage(){
  const rows=meta.extra?.balance;
  if(state.mode!=='active'||!Array.isArray(rows)||!rows.length)return '';
  const n=rows[0].low_all+rows[0].high_all;
  return section('附加限制与样本覆盖',
    table(['分层条件','共同层数','保留单量','两组覆盖率','占主样本','总时长差','95% 区间'],
      rows.map(r=>[esc(r.scope),num(r.strata),num(r.covered_n),pct(r.coverage),pct(r.share_main),sign(r.delta,3),ci(r,3)]),
      '附加限制下的样本覆盖率',0)+
    `<p class="caption">覆盖率以在手 0 单和在手至少 3 单的 ${num(n)} 单为分母。同日与同商户限制分别加在原共同层上。条件更严时纳入的订单也在改变，不能把差值的变化完全归于日期或商户。</p>`,
    '<span class="unit">时长差以分钟计</span>','coverage');
}
function progressSplit(){
  const rows=meta.extra?.progress;
  if(state.mode!=='picked'||!Array.isArray(rows)||!rows.length)return '';
  return section('按在手单量分解取餐进度差异',
    table(['在手单量','保留单量','覆盖率','合并权重占比','取餐前差','取餐后差','总时长差'],
      rows.map(r=>[num(r.在手单数)+' 单',num(r.保留单数),pct(r.覆盖率),pct(r.权重占比),sign(r.取餐前差,3),sign(r.取餐后差,3),sign(r.总差,3)]),
      '已全部取餐减去均未取餐',0)+
    `<p class="caption">每行只比较已有订单数相同的两组。覆盖率按本行两组候选单量计算，权重占比按共同层权重之和计算。在手 1 单贡献了 ${pct(rows[0].权重占比)} 的合并权重，整体差值不能直接套用到每种单量。</p>`,
    '<span class="unit">全部已取 − 全部未取 · 分钟</span>','progress-split');
}
function contextChecks(){
  const rows=meta.extra?.context;
  if(!Array.isArray(rows)||rows.length!==6)return '';
  const scope=state.mode==='picked'?rows.slice(3):rows.slice(0,3);
  return section('进一步对齐接单条件',
    table(['比较条件','保留单量','覆盖率','取餐前差','取餐后差','总时长差','总差 95% 区间'],
      scope.map((r,i)=>[['原共同层','同秒单数相同','再限定接单量同档'][i],num(r.保留单数),pct(r.覆盖率),sign(r.取餐前差,3),sign(r.取餐后差,3),
        sign(r.总差,3),ci({low:r.总差区间下限,high:r.总差区间上限},3)]),'接单环境附加分层',0)+
    `<p class="caption">先要求同秒新接的其他订单数相同，再按此前 15 分钟商户和业务区的接单量分别以 2 单、50 单为宽度分档。覆盖率的分母为 ${num(scope[0].候选订单数)} 单。限制越多，留下的订单越少，结果只适用于各自的可比样本。</p>`,
    '<span class="unit">时长差以分钟计</span>','context-checks');
}
function rolling(){
  const r=meta.extra?.rolling;
  if(!Array.isArray(r)||!r.length)return '';
  const rows=r.filter(v=>v.code==='staged').map(v=>[v,r.find(a=>a.code==='direct'&&a.scope===v.scope&&a.test_date===v.test_date)]).filter(pair=>pair[1]);
  if(!rows.length)return '';
  return section('逐日滚动验证',
    table(['测试日','验证日','训练单量','测试单量','直接 MAE','分段 MAE','分段 − 直接'],
      rows.map(([s,d])=>[s.test_date?esc(s.test_date.slice(5)):esc(s.scope),s.valid_date?esc(s.valid_date.slice(5)):'—',num(s.fit_n),num(s.n),
        fmt(d.mae,4),fmt(s.mae,4),sign(s.mae-d.mae,4)]),'两种提升树的逐日验证',rows.findIndex(([s])=>!s.test_date))+
    '<p class="caption">每次用测试日前一天验证选参，随后用测试日之前已送达的订单重新训练。10 月 23、24 日与主测试集重叠，五日合并结果按订单计，不能与主测试样本量相加。</p>',
    '<span class="unit">平均绝对误差 · 分钟</span>','rolling');
}
function calibration(){
  const rows=meta.extra?.calibration;
  if(!Array.isArray(rows)||!rows.length)return '';
  const m=meta.extra?.diagnostics;
  return section('按分段模型的预测时长分组',
    table(['预测区间','单量','预测均值','实际均值','平均偏差','MAE','实际超过 40 分钟'],
      rows.map(r=>[ok(r.预测分钟上界)?`[${r.预测分钟下界}, ${r.预测分钟上界})`:'≥ '+r.预测分钟下界,
        num(r.单数),fmt(r.预测均值),fmt(r.实际均值),sign(r.平均偏差),fmt(r.MAE),pct(r.实际超过40分钟比例)]),'分段提升树预测分箱')+
    (m?`<p class="caption">测试集有 ${num(m.实际超过40单数)} 单实际超过 40 分钟，${num(m.分段点估计超过40单数)} 单预测超过 40 分钟，其中 ${num(m.两者均超过40单数)} 单同时满足两个条件。40 分钟只用作研究中的分布诊断界线。</p>`:''),
    '<span class="unit">时长以分钟计</span>','calibration');
}

function matched(){
  const picked=state.mode==='picked';
  const labels=picked?['全部未取','全部已取']:['在手 0 单','在手至少 3 单'];
  const rows=meta.analysis.contrasts.filter(r=>r.mode===state.mode);
  const main=rows.filter(r=>r.scope==='全部'&&r.width===.5);
  const [t,pre,post]=['total','before','after'].map(k=>main.find(r=>r.outcome===k));
  const sample=rows.filter(r=>r.outcome===state.outcome);
  const criterion=picked?'只比较在手 1 至 4 单且在手数量相同的订单。':'只比较没有在手订单与在手至少 3 单的订单。';
  const body=`<div class="compare-grid">
    <div class="contrast">
      <h3>${labels[1]} − ${labels[0]}</h3>
      <div class="big" id="delta">${sign(t.delta)} <small>分钟</small></div>
      <p>分层后总时长差 · 95% 区间 ${ci(t)}</p>
      <p>分层前的均值差为 ${sign(t.raw)} 分钟。</p>
    </div>
    <div class="compare-bars">${stageLegend()}
    ${['adjusted_low','adjusted_high'].map((k,i)=>
      `<div class="comp-row"><div><b>${labels[i]}</b><span>${fmt(t[k])} 分钟</span></div>
       ${stacked({mean:t[k],before:pre[k],after:post[k]}, Math.max(t.adjusted_low,t.adjusted_high))}</div>`
    ).join('')}</div>
  </div>
  <p class="caption">${criterion}主分析按 0.5 km 分箱，匹配到 ${num(t.riders)} 名骑手、${num(t.strata)} 个共同层，合计 ${num(t.low_n+t.high_n)} 单。</p>`;
  return section('分层后的时长差',body,buttons('mode',{active:'在手单量',picked:'取餐状态'},'对照方式'))+
    section('时长差来自哪一段',
      table(['指标',labels[0],labels[1],'原始差','分层后差','95% 区间'],
        [pre,post,t].map(r=>[outcomes[r.outcome],fmt(r.adjusted_low),fmt(r.adjusted_high),sign(r.raw),sign(r.delta),ci(r)]),
        '分层时长差',2)+
      `<p class="caption">共同层内，${labels[0]}组保留 ${num(t.low_n)} / ${num(t.low_all)} 单，${labels[1]}组保留 ${num(t.high_n)} / ${num(t.high_all)} 单。表中两组均值已加权，原始差使用分层前的完整两组。</p>`,
      '<span class="unit">分钟</span>')+
    coverage()+progressSplit()+contextChecks()+
    section('敏感性分析',
      table(['样本范围','分箱宽度','骑手数','共同层数','对照单量','分层后差','95% 区间'],
        sample.map(r=>[r.scope==='全部'?(r.width===.5?'全部 · 主分析':'全部'):esc(r.scope),r.width+' km',num(r.riders),num(r.strata),num(r.low_n+r.high_n),sign(r.delta),ci(r)]),
        '不同分层设置的结果',sample.findIndex(r=>r.scope==='全部'&&r.width===.5))+
      `<p class="caption">差值单位为分钟。每个共同层要求骑手、接单时段、到店距离箱与商客距离箱相同，两组都至少有一单。层内样本数为 a 和 b 时，合并权重为 a × b ÷ (a + b)。按骑手整簇有放回重抽样 ${num(t.reps)} 次估计区间。</p>`,
      buttons('outcome',outcomes,'敏感性指标'))+
    note('对照采用固定研究样本。天气、备餐进度、真实路径等未观测因素仍可能不同。这些差异反映统计关联，不能解释为调整接单策略会带来的因果效果。');
}
function meter(rows, digits, highlight=0){
  const cap=Math.max(.001,...rows.map(r=>Math.abs(r.value)));
  return `<div class="meter-list">${rows.map((r,i)=>
    `<div class="meter-row ${i===highlight?'strong':''}"><span>${esc(r.label)}</span><div class="track">
      <i style="width:${Math.abs(r.value)*100/cap}%"></i></div><b>${fmt(r.value,digits)}</b></div>`).join('')}</div>`;
}
function scores(){
  const e=meta.evaluation,q=meta.quality,d=e.staged_minus_direct;
  const entries=Object.entries(e.models);
  const metrics=r=>[fmt(r.mae,4),fmt(r.rmse,4),fmt(r.r2,4),fmt(r.p90_abs,3),sign(r.bias,3)];
  const stages=[['训练选参','10 月 17–21 日',q.valid_train],['验证','10 月 22 日',q.valid_eval],['最终训练','10 月 17–22 日',q.fit],['按日期留出的测试集','10 月 23–24 日',q.test]];
  return `<div class="timeline">${stages.map(([label,time,n])=>
    `<div><h3>${label}</h3><b>${num(n)} <small>单</small></b><p>${time}</p></div>`).join('')}</div>`+
    section('测试集平均绝对误差',
      meter(entries.map(([k,v])=>({label:e.model_names[k],value:v.mae})),4,3)+
      note(`分段提升树与直接提升树的 MAE 差为 ${sign(d.mean,5)} 分钟，按 ${num(d.clusters)} 名骑手重抽样的 95% 区间为 ${ci(d,5)} 分钟。两者平均相差约 ${fmt(Math.abs(d.mean)*60)} 秒，实际差异很小。`),
      '<span class="unit">分钟 · 越低越好</span>')+
    section('模型与分段误差',
      table(['预测方式','MAE','RMSE','R²','绝对误差 P90','平均偏差'],
        [...entries.map(([k,r])=>[esc(e.model_names[k]),...metrics(r)]),...Object.entries(e.segments).map(([k,r])=>[outcomes[k],...metrics(r)])],
        '模型测试结果',3)+
      `<p class="caption">MAE 为平均绝对误差，RMSE 为均方根误差，偏差为预测减实际。除决定系数 R² 外，单位均为分钟。分段提升树分别拟合两段再相加，两段误差相关系数为 ${fmt(e.error_correlation,3)}，两段 MAE 不能直接相加。</p>`+
      details('训练边界与迭代轮次',
        `<p>最终训练前剔除 ${num(q.fit_purge)} 单在测试起点尚未送达的订单。验证前同理剔除 ${num(q.valid_purge)} 单。按验证集 MAE 分别选择各目标的轮次。LightGBM 版本 ${esc(e.environment.lightgbm)}，学习率 ${e.params.learning_rate}，叶节点上限 ${e.params.num_leaves}，随机种子 ${e.params.seed}。</p>`+
        table(['目标','迭代轮次','验证 MAE','验证 RMSE','是否入选'],e.validation.map(r=>
          [outcomes[r.target],r.rounds,fmt(r.mae,4),fmt(r.rmse,4),r.rounds===e.chosen[r.target]?'入选':'—']),'验证集选参')))+rolling();
}
function ablation(){
  const e=meta.evaluation, staged=state.boost==='staged';
  const rows=e.ablation.filter(r=>r.model===state.boost).sort((a,b)=>b.delta_mae-a.delta_mae);
  return section('移除特征后的 MAE 增量',
      meter(rows.map(r=>({label:r.group,value:r.delta_mae})),4)+
      `<p class="caption">单位为分钟。每次移除一组特征，沿用完整模型的迭代轮次重新训练，与同一批测试订单上的完整模型比较。增量越大，说明模型越依赖这组信息。</p>`,
      buttons('boost',{staged:'分段提升树',direct:'直接提升树'},'消融模型'))+
    section('分组消融明细',
      table(['移除特征组','重训 MAE','Δ MAE','95% 区间','Δ RMSE',...(staged?['取餐前 Δ MAE','取餐后 Δ MAE']:[])],
        rows.map(r=>[esc(r.group),fmt(r.mae,4),sign(r.delta_mae,4),ci(r,4),sign(r.delta_rmse,4),
          ...(staged?[sign(r.delta_before,4),sign(r.delta_after,4)]:[])]),'消融误差变化')+
      `<p class="caption">区间基于骑手整簇配对重抽样 ${num(e.staged_minus_direct.reps)} 次，描述总时长 MAE 增量的不确定性。</p>`,
      '<span class="unit">分钟</span>');
}
function contribution(){
  const e=meta.evaluation, key=state.contribution;
  const rows=[...e.contributions].sort((a,b)=>b[key]-a[key]);
  return section('分段提升树的平均绝对贡献',
    meter(rows.map(r=>({label:r.group,value:r[key]})),3)+
    `<p class="caption">从测试集随机无放回抽取 ${num(e.contribution_rows)} 单。先在每单内合并同组变量的带符号贡献值，再取绝对值求平均。总时长还需先合并两段的带符号贡献，单位为分钟。</p>`,
    buttons('contribution',outcomes,'贡献目标'))+
    section('特征组明细',table(['特征组','接单至取餐','取餐至送达','总时长'],rows.map(r=>
      [esc(r.group),fmt(r.before,3),fmt(r.after,3),fmt(r.total,3)]),'分段特征贡献')+
    note('贡献值反映给定模型如何利用特征。绝对值不揭示影响方向，也无法证明因果关系。消融实验衡量的是移除特征并重训后误差的变化。'));
}
function errors(){
  const e=meta.evaluation, rows=e.groups.filter(r=>r.model===state.boost);
  const i=rows.findIndex(r=>r.group.includes('超过40')), tail=rows[i];
  return section('分段提升树的预测误差分布',
    legend([['负值 · 低估',colors.orange],['非负值',colors.green]])+
    `<div class="scrollplot"><div class="plot" id="errors-chart" aria-label="分段提升树误差占比"></div></div>
      <p class="caption">横轴为预测值减实际值，区间含左端点，纵轴为测试订单占比。</p>`,'<span class="unit">分钟</span>')+
    section('分组误差与长时订单',
      note(`${num(tail.n)} 单实际用时超过 40 分钟，${e.model_names[state.boost]}在该组平均偏差为 ${sign(tail.bias)} 分钟。此分组使用送达后的真实结果，只用于回顾误差，无法在接单时识别。`,true)+
      table(['样本组','单量','MAE','RMSE','绝对误差 P90','平均偏差'],
        rows.map(r=>[esc(r.group),num(r.n),fmt(r.mae),fmt(r.rmse),fmt(r.p90_abs),sign(r.bias)]),'模型分组误差',i)+
      '<p class="caption">各组存在重叠，单量不能相加。误差指标均以分钟计，负偏差表示整体低估。</p>',
      buttons('boost',{staged:'分段提升树',direct:'直接提升树'},'分组误差模型'))+calibration();
}
function models(){
  return `<div class="tabs">${buttons('experiment',{scores:'模型对比',ablation:'特征消融',contribution:'分段贡献',errors:'长尾误差'},'实验类型')}</div>`+
    ({scores,ablation,contribution,errors})[state.experiment]();
}

const inputSpec={
  shop_km:['接单点到商户','km',4],drop_km:['商户到顾客','km',8],
  active:['在手订单','单',8],picked:['其中已取未送','单',8],
  simultaneous:['同秒另接','单',3],age_min:['下单到接单','分钟',45],
  hour:['接单时间','',null],weekend:['接单日类型','',null],
  merchant_15:['商户近 15 分钟接单','单',20],area_15:['片区近 15 分钟接单','单',800]
};
function defaultInputs(){
  return Object.fromEntries(Object.keys(inputSpec).map(k=>[k,k==='hour'?'12:00':
    String(Number(meta.quality.feature_quantiles[k][2].toFixed(2)))]));
}
const asTime=h=>pad(Math.floor(h))+':'+pad(Math.round(60*(h%1)));
function predictionPage(){
  state.inputs??=defaultInputs();
  const controls=Object.entries(inputSpec).map(([k,[title,unit,max]])=>{
    const value=esc(state.inputs[k]);
    let field=`<input type="number" min="0" max="${max}" step="${unit==='单'?'1':'any'}" value="${value}" required name="${k}" id="in-${k}" aria-label="${title}（${unit}）">`;
    if(k==='hour')field=`<input type="time" name="hour" id="in-hour" value="${value}" required aria-label="接单时间">`;
    if(k==='weekend')field=`<select name="weekend" id="in-weekend" aria-label="接单日类型">
       <option value="0">工作日</option><option value="1" ${value==='1'?'selected':''}>周末</option></select>`;
    return `<label>${title}<span class="input-box">${field}${unit?`<small>${unit}</small>`:''}</span></label>`;
  }).join('');
  const body=`<form id="predict-form"><div class="fields">${controls}</div>
    <p class="caption">两段距离均为球面最短距离。近期单量只计算接单前 15 分钟，不包括同秒接单。示例取各特征中位数并设为午间 12 点，属于假设组合。</p>
    <p id="predict-error" role="alert"></p>
    <button type="submit" class="btn primary" id="calculate">预测配送时长 ${icon('arrow')}</button></form>`;
  return `<div class="grid forecast">${section('接单情景',body,
    `<button class="btn ghost" data-action="example">${icon('reset')}恢复示例</button>`)}
    <div id="prediction" aria-live="polite">${resultMarkup()}</div></div>`;
}
function resultMarkup(){
  if(state.dirty) return section('预测结果',blank('参数已修改，请重新预测。')+
    (state.saved?'<p class="caption">已保存的对照情景仍然有效。</p>':''));
  if(!state.result)return section('预测结果',blank('等待计算…'));
  const {pred:r,values:v}=state.result, saved=state.saved;
  const unusual=Object.keys(v).filter(k=>{
    const a=meta.quality.feature_quantiles[k];
    return a&&(v[k]<a[1]||v[k]>a[3]);
  });
  const body=`<div class="predict-total"><p>接单至送达 · 分段提升树</p>
    <div class="big"><span id="pred-total">${fmt(r.total)}</span> <small>分钟</small></div>
    <p>直接提升树预测为 ${fmt(r.direct)} 分钟</p></div>
    <div class="pred-bar">${stageLegend()}${stacked({...r,mean:r.total},r.total||1)}</div>
    <div class="result-parts"><span>接单至取餐 <b>${fmt(r.before)}</b> 分钟</span><span>取餐至送达 <b>${fmt(r.after)}</b> 分钟</span></div>
    ${unusual.length?note(esc(unusual.map(k=>inputSpec[k][0]).join('、'))+'超出主样本第 1 至第 99 百分位范围，预测需谨慎。',true):''}
    <div class="save-row"><button class="btn" id="save-case" data-action="save">${icon('save')}${saved?'更新对照情景':'保存为对照'}</button>
      ${saved?'<button class="btn ghost" data-action="clear">清除对照</button>':''}</div>`;
  let comparison='';
  if(saved){
    const changes=Object.keys(inputSpec).filter(k=>v[k]!==saved.values[k]);
    const display=(k,v)=>k==='hour'?asTime(v):k==='weekend'?(v?'周末':'工作日'):v+' '+inputSpec[k][1];
    const desc=changes.length?changes.map(k=>inputSpec[k][0]+' '+display(k,saved.values[k])+' → '+display(k,v[k])).join('，'):'修改参数后再次预测，即可比较两种情景。';
    comparison=section('与已保存情景比较',
      table(['分钟','对照','当前','变化'],['before','after','total'].map(k=>
        [outcomes[k],fmt(saved.pred[k]),fmt(r[k]),sign(r[k]-saved.pred[k])]),'两次预测对比',2)+
      `<p class="caption">${esc(desc)}</p><p class="caption">各项先按完整精度计算再分别取两位小数，显示值相减可能相差 0.01 分钟。</p>`);
  }
  return section('预测结果',body)+comparison+
    note(`在按日期留出的测试集上，分段模型平均绝对误差为 ${fmt(meta.evaluation.models.staged.mae)} 分钟。情景差值仅反映模型输出，不能作为送达承诺或调度依据。`);
}
async function predict(){
  const form=$('#predict-form');
  if(!form||!form.reportValidity())return;
  const rev=++predictionRevision;
  state.inputs=Object.fromEntries(new FormData(form));
  const values=Object.fromEntries(Object.entries(state.inputs).map(([k,v])=>
    [k,k==='hour'?Number(v.slice(0,2))+Number(v.slice(3,5))/60:Number(v)]));
  const error=$('#predict-error');
  error.textContent='';
  if(values.picked>values.active){
    error.textContent='已取未送单数不能大于在手单数。'; $('#in-picked').focus(); return;
  }
  $('#calculate').disabled=true;
  try{
    const pred=await api('/api/predict',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(values)});
    if(rev!==predictionRevision)return;
    state.result={values,pred};state.dirty=false;
    $('#prediction').innerHTML=resultMarkup();
    annotateTables();
    if(innerWidth<=740&&document.activeElement?.id==='calculate')$('#prediction').scrollIntoView({block:'start'});
  }catch(err){
    if(rev===predictionRevision){
      error.textContent='无法完成预测。'+err.message;
      $('#prediction').innerHTML=section('预测结果',blank('计算失败，请检查输入后重新提交。'));
    }
  }finally{if(rev===predictionRevision)$('#calculate').disabled=false;}
}
function source(){
  const s=meta.source,q=meta.quality;
  const external=(label,addr)=>/^https:\/\//.test(addr)?
    `<a class="btn" href="${esc(addr)}" target="_blank" rel="noopener noreferrer">${label}${icon('link')}</a>`:'';
  const rows=[['原始运单',q.waybills],['保留已接单运单',q.accepted],['保留时序有效订单',q.valid],
    ['剔除预约订单',q.valid-q.valid_prebook],['保留研究期内接单',q.main]];
  return section('数据来源',
    `<h3>${esc(s.name)}</h3><p class="copy">${esc(s.terms)}</p><p class="credit">${esc(s.acknowledgement)}</p>
    <div class="source-links">${external('数据仓库',s.repository)}${external('许可条款',s.license)}${external('勘误报告',s.corrections)}${external('数据集说明',s.paper)}</div>`+
    details('核验原始文件与版本',
      `<dl class="hashes">${[['下载日期（UTC）',s.accessed_utc],['仓库提交',s.commit],['压缩包字节数',num(s.archive_bytes)],
        ['压缩包 SHA-256',s.sha256],['原始文件',s.member],['原始文件字节数',num(s.member_bytes)],['原始文件 SHA-256',s.member_sha256]]
        .map(([k,v])=>`<dt>${k}</dt><dd>${esc(v)}</dd>`).join('')}</dl>`),
    '<span class="unit">访问外部来源需要联网</span>')+
    `<div class="grid">${section('清洗过程',
      table(['处理步骤','排除量','保留量'],rows.map(([label,n],i)=>[label,i?num(rows[i-1][1]-n):'—',num(n)]),'数据清洗步骤',4)+
      `<p class="caption">原始运单涉及 ${num(q.orders)} 个不同订单，其中 ${num(q.multiple_waybills)} 个订单对应多条运单。每单仅有一条已接单运单。最终 ${num(q.unique_ids_in_main)} 个订单编号全部唯一。</p>`)}
    ${section('样本与时间边界',
      `<dl class="facts"><dt>接单日期</dt><dd>${esc(s.period)}</dd>
      <dt>覆盖骑手</dt><dd>${num(q.riders)} 人</dd><dt>覆盖商户</dt><dd>${num(q.merchants)} 家</dd>
      <dt>覆盖片区</dt><dd>${num(q.areas)} 个</dd><dt>存在同秒另接订单</dt><dd>${num(q.same_second_main)} 单</dd>
      <dt>用时超过 120 分钟</dt><dd>${num(q.extreme_120)} 单</dd></dl>
      <p class="caption">按北京时间从接单时间戳重建日期、时段和周末标记。原表日期与重建日期不同的有 ${num(q.date_mismatch_valid)} 条，周末标记不同的有 ${num(q.weekend_mismatch_valid)} 条，均按时序有效订单统计。</p>`)}</div>`+
    section('统计口径与限制',
      `<dl class="definitions">
      <dt>配送时长</dt><dd>送达时间减去骑手接单时间。P90 是第 90 百分位数。长时单按严格超过 40 分钟统计，不能据此判定平台违约或骑手超时。</dd>
      <dt>在手单量</dt><dd>使用全部时序有效订单重建，仅计算此前接单且此时尚未送达的订单。同一秒另接的订单独立计数。采集起点之前的在手状态可能不完整。</dd>
      <dt>到店与商客距离</dt><dd>前者为接单点到商户，后者为商户到顾客，均使用坐标计算球面最短距离。距离分箱包含左端点，无法还原实际路网路径。</dd>
      <dt>适用范围</dt><dd>样本覆盖八个自然日。未记录的天气、交通与备餐进度可能影响结果，不能据此推断其他城市、季度或调度策略下的表现。</dd>
      <dt>本地展示</dt><dd>${esc(meta.backend)} 保存汇总统计。少于 30 单的组合只显示单量，导出同样遵循该限制。展示页不含商户、骑手、订单标识或坐标。${esc(meta.note||'')}</dd>
      </dl>`);
}

document.addEventListener('toggle',annotateTables,true);
document.addEventListener('change',event=>{if(event.target.matches('#filters select'))explore();});
document.addEventListener('input',event=>{
  if(!event.target.closest('#predict-form'))return;
  predictionRevision++; state.dirty=true;
  state.inputs=Object.fromEntries(new FormData($('#predict-form')));
  $('#calculate').disabled=false;
  $('#predict-error').textContent='';
  $('#prediction').innerHTML=resultMarkup();
});
document.addEventListener('submit',event=>{
  if(event.target.id==='predict-form'){event.preventDefault();predict();}
});
document.addEventListener('click',event=>{
  const btn=event.target.closest('button');
  if(!btn)return;
  const {key,val,action,cut,id}=btn.dataset;
  hideTip();
  if(key){
    state[key]=val; render();
    $(`button[data-key="${key}"][data-val="${val}"]`)?.focus({preventScroll:true});
  }else if(cut){
    const el=$('#'+cut); el.value=el.value===id?'-1':id; explore();
  }else if(action==='retry') {if(meta)route();else start();}
  else if(action==='reset') {$$('#filters select').forEach(el=>el.value='-1');explore();}
  else if(action==='example') {
    state.inputs=defaultInputs();state.result=null;state.dirty=false;render();predict();
  }else if(action==='save'||action==='clear'){
    state.saved=action==='save'?state.result:null;
    $('#prediction').innerHTML=resultMarkup();
    annotateTables();
  }
});
document.addEventListener('pointermove',e=>{
  const el=e.target.closest('[data-tip]');if(el)tipFor(el,e.clientX,e.clientY);else hideTip();
});
document.addEventListener('pointerdown',e=>{
  const el=e.target.closest('.hit');if(el)tipFor(el,e.clientX,e.clientY);else hideTip();
});
document.addEventListener('focusin',e=>{
  const el=e.target.closest('[data-tip]');if(!el)return hideTip();
  const r=el.getBoundingClientRect();tipFor(el,r.left+r.width/2,r.top+r.height*.3);
});
document.addEventListener('keydown',e=>{if(e.key==='Escape')hideTip();});
document.addEventListener('scroll',hideTip,true);
document.addEventListener('pointerleave',hideTip);
window.addEventListener('hashchange',route);
let resizeFrame;
window.addEventListener('resize',()=>{
  cancelAnimationFrame(resizeFrame);resizeFrame=requestAnimationFrame(drawCharts);
});
start();

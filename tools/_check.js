
const $ = id => document.getElementById(id);

// ---------- 主题：黑色（默认） / 白色 ----------
function currentTheme(){ return document.documentElement.getAttribute('data-theme')==='dark' ? 'dark' : 'light'; }
function applyTheme(t, save){
  const light = t==='light';
  document.documentElement.setAttribute('data-theme', light?'light':'dark');
  document.documentElement.style.colorScheme = light?'light':'dark';
  if(save!==false){ try{ localStorage.setItem('cw_theme', light?'light':'dark'); }catch(e){} }
  document.querySelectorAll('[data-theme-ic]').forEach(el=>{ el.textContent = light?'☾':'☀'; });
  document.querySelectorAll('[data-theme-tx]').forEach(el=>{ el.textContent = light?'黑色':'白色'; });
  document.querySelectorAll('[data-theme-tip]').forEach(el=>{ el.setAttribute('title', light?'切换到黑色主题':'切换到白色主题'); });
  const meta=document.querySelector('meta[name="theme-color"]');
  if(meta) meta.setAttribute('content', light?'#f4f6fa':'#000000');
  postThemeToEmbeds();
}
function postThemeToEmbeds(){
  const t=currentTheme();
  ['shareFrame','aiFrame'].forEach(id=>{
    const f=$(id); if(!f || !f.contentWindow) return;
    try{ f.contentWindow.postMessage({cwTheme:t}, '*'); }catch(e){}
  });
}
function toggleTheme(){ applyTheme(currentTheme()==='light' ? 'dark' : 'light'); }
applyTheme(currentTheme(), false);

// ---------- 后端地址 / 会话 token（线上版直连远程后端用） ----------
// 默认空 = 同源（本地 python server.py 直接跑）。
// 线上部署时用 ?api=https://xxx.yyy 或 localStorage.cw_api 指定后端地址。
const CW_API=(function(){
  let v='';
  try{
    const q=new URLSearchParams(location.search).get('api');
    if(q){ v=q.trim(); localStorage.setItem('cw_api', v); }
    else { v=(localStorage.getItem('cw_api')||'').trim(); }
    if(!v) v=(window.CW_DEFAULT_API||'').trim();
    if(!v){
      // 没显式配置：页面由本机 server.py 提供（端口 8787）→ 走同源；
      // 由别的静态服务/端口提供 → 指向同一台主机的 8787
      const host=location.hostname;
      if(location.protocol==='http:' && host && host!=='127.0.0.1' && host!=='localhost' && location.port!=='8787'){
        v='http://'+host+':8787';
      }
    }
    // 别的电脑上用 127.0.0.1 只会打到它自己 → 自动换成本页所在主机
    if(v && location.protocol==='http:' && (location.hostname||'')!=='127.0.0.1' && (location.hostname||'')!=='localhost'){
      const u=new URL(v);
      if(u.hostname==='127.0.0.1' || u.hostname==='localhost'){ u.hostname=location.hostname; v=u.toString(); }
    }
  }catch(e){}
  return v.replace(/\/+$/,'');
})();
let CW_TOKEN='';
try{ CW_TOKEN = localStorage.getItem('cw_token')||''; }catch(e){}
function setToken(t){
  CW_TOKEN=t||'';
  try{ CW_TOKEN?localStorage.setItem('cw_token',CW_TOKEN):localStorage.removeItem('cw_token'); }catch(e){}
}
function apiUrl(p){
  if(/^http(s)?:/i.test(p)) return p;
  return (CW_API && p.indexOf('/api/')===0) ? CW_API+p : p;
}
function withToken(url){
  if(!CW_TOKEN) return url;
  return url + (url.indexOf('?')>=0?'&':'?') + 't=' + encodeURIComponent(CW_TOKEN);
}
const _nativeFetch = window.fetch.bind(window);
window.fetch = function(u,opt){
  let url = typeof u==='string' ? apiUrl(u) : u;
  const cross = typeof url==='string' && !!CW_API && url.indexOf(CW_API)===0;
  opt = opt ? Object.assign({}, opt) : {};
  opt.headers = Object.assign({}, opt.headers||{});
  if(CW_TOKEN) opt.headers['X-CW-Token'] = CW_TOKEN;
  if(cross) opt.credentials = 'include';
  return _nativeFetch(url, opt);
};
// 画幅比例：7 项（1:1 替代原先的 2:3，保留 21:9）
const RATIOS = [
  ['1:1 (Square)','1:1'],['3:2 (Photo)','3:2'],
  ['3:4 (Portrait Standard)','3:4'],['4:3 (Standard)','4:3'],
  ['9:16 (Portrait Widescreen)','9:16'],['16:9 (Widescreen)','16:9'],
  ['21:9 (Ultrawide)','21:9']
];
// 像素档位：8 档 1.0–16.0 MP（multiple = 32），三处滑块共用同一档位索引
const MP_STEPS=[1.0,2.0,3.0,4.0,5.0,10.0,12.0,16.0];
const MP_MAX = MP_STEPS[MP_STEPS.length-1];
let STATE={items:[],favorites:[],jobs:{},workflows:[],default_workflow:''};
let filter='all', ratioFilter='all', mode='single', current=null, pollTimer=null;
// 参考图：最多 5 张，refImages 存 ComfyUI input 里的文件名，refUrls 存本地预览用的 objectURL
const REF_MAX = 5;
let refImages = [];
let refUrls = [];
let curRatio='16:9 (Widescreen)';
let WF_NAME='';
// 输出模式：image / video。视频模式下换彩色主题、只列视频流程
let OUT_MODE='image';
try{ OUT_MODE = (localStorage.getItem('cw_out_mode')==='video') ? 'video' : 'image'; }catch(e){}

// 比例按钮（抽屉里的 chip 行）
RATIOS.forEach(([val,label])=>{
  const b=document.createElement('button');
  b.className='chip'+(val===curRatio?' on':''); b.textContent=label; b.dataset.v=val;
  b.onclick=()=>setRatioFrom(val);
  ratioRow.appendChild(b);
});

// 比例下拉（首页 / 生成页）：自绘可搜索面板，选中项打勾
const ratioShort=v=>(v||'').split(' ')[0];
function ratioName(v){ const m=/\(([^)]*)\)/.exec(v||''); return m? m[1] : ''; }
function fillRatioSelects(){
  const txt = ratioShort(curRatio)||'自动';
  ['homeRatioText','gcRatioText'].forEach(id=>{ const el=$(id); if(el) el.textContent=txt; });
  [...ratioRow.children].forEach(c=>c.classList.toggle('on', c.dataset.v===curRatio));
}
function renderRatioList(q){
  const box=$('ratioList'); if(!box) return;
  const kw=(q||'').trim().toLowerCase();
  const rows=RATIOS.filter(([v,l])=> !kw || v.toLowerCase().includes(kw) || l.includes(kw));
  if(!rows.length){ box.innerHTML='<div class="rp-empty">没有匹配的比例</div>'; return; }
  box.innerHTML=rows.map(([v,l])=>{
    const on = (v===curRatio);
    return `<div class="rp-item" onclick="pickRatio('${v}')">
      <span><b>${l}</b> <small>${ratioName(v)}</small></span>
      <span class="rp-ck">${on?'✓':''}</span></div>`;
  }).join('');
}
function openRatioPicker(btn){
  const pop=$('ratioPop'); if(!pop) return;
  if(pop.classList.contains('show')){ closeRatioPicker(); return; }
  if(!btn) btn=$('homeRatioBtn');
  const r=btn.getBoundingClientRect();
  pop.classList.add('show');
  const w=pop.offsetWidth||230, h=pop.offsetHeight||200;
  let left=r.left, top=r.bottom+6;
  if(left+w>innerWidth-8) left=Math.max(8, innerWidth-w-8);
  if(top+h>innerHeight-8) top=Math.max(8, r.top-h-6);
  pop.style.left=left+'px'; pop.style.top=top+'px';
  const s=$('ratioSearch'); if(s){ s.value=''; renderRatioList(''); setTimeout(()=>s.focus(),30); }
}
function closeRatioPicker(){ const p=$('ratioPop'); if(p) p.classList.remove('show'); }
function pickRatio(v){ setRatioFrom(v); closeRatioPicker(); }
document.addEventListener('click', e=>{
  const p=$('ratioPop');
  if(p && p.classList.contains('show') && !e.target.closest('#ratioPop') && !e.target.closest('.qratio-wrap')) closeRatioPicker();
});
document.addEventListener('keydown', e=>{ if(e.key==='Escape') closeRatioPicker(); });
fillRatioSelects();

function toast(msg,isErr){const t=$('toast');t.textContent=msg;t.classList.toggle('err',!!isErr);t.classList.add('show');clearTimeout(t._h);t._h=setTimeout(()=>t.classList.remove('show'),2800)}
function fmtTime(ts){const d=new Date(ts*1000),diff=Date.now()/1000-ts;
  if(diff<60)return '刚刚'; if(diff<3600)return Math.floor(diff/60)+' 分钟前';
  if(diff<86400)return Math.floor(diff/3600)+' 小时前';
  return `${d.getMonth()+1}/${d.getDate()} ${String(d.getHours()).padStart(2,'0')}:${String(d.getMinutes()).padStart(2,'0')}`}
function imgUrl(f, thumb){const q=new URLSearchParams({filename:f.filename,subfolder:f.subfolder||'',type:f.type||'output'});if(CW_TOKEN)q.set('t',CW_TOKEN);if(thumb)q.set('thumb','1');return apiUrl('/api/img?'+q.toString())}
// 结果文件是图还是视频：ComfyUI 的 outputs 里 videos/gifs 才算视频，文件名再兜一层
function isVideoFile(f){
  if(!f) return false;
  if((f.kind||'')==='videos'||(f.kind||'')==='gifs') return true;
  return /\.(mp4|webm|mov|mkv|m4v|gif)$/i.test(f.filename||'');
}
function mediaThumb(f, cls, attrs){
  const video=isVideoFile(f);
  const url=imgUrl(f, !video);
  if(video) return `<video class="${cls||''}" src="${url}" ${attrs||'muted loop playsinline preload="metadata"'}></video>`;
  return `<img class="${cls||''}" src="${url}" alt="" loading="lazy" decoding="async">`;
}
function shareDl(id){return withToken(apiUrl('/api/share/download?id='+encodeURIComponent(id)))}
function shortWf(n){return (n||'—').replace('.json','').replace(/^[【▶▷\s]+/,'').slice(0,14)}

// ---------- 登录 ----------
let lgPoll=null;

function paintProbe(st){
  const p=(st&&st.probe)||{};
  const dot=$('lgDot'), ms=$('lgMs');
  $('lgServer').textContent = (st&&st.server) || ('连不上 ' + (CW_API || location.origin));
  if(p.online){
    dot.className='pdot ok'; ms.textContent = (p.ms||0)+' ms';
  }else{
    dot.className='pdot bad'; ms.textContent = '无法连接';
  }
}

async function fetchLoginStatus(){
  try{
    const r=await fetch('/api/login/status');
    if(!r.ok) return null;
    return await r.json();
  }catch(e){ return null; }
}

function showLogin(st){
  const v=$('loginView'); if(!v) return;
  v.classList.add('show');
  const logo=$('loginLogo');
  if(logo&&!logo.src){ const s=document.querySelector('.logo img'); if(s) logo.src=s.src; }
  paintProbe(st);
  if(location.protocol==='https:' && !CW_API && $('lgErr')){
    $('lgErr').textContent='当前是 https 页面，浏览器禁止它直连 http 后端。请直接用 http://<后端电脑IP>:8787 打开工作台。';
  }
  clearInterval(lgPoll);
  lgPoll=setInterval(async()=>{
    const s=await fetchLoginStatus();
    paintProbe(s||{probe:{online:false}});
  },3000);
}

function hideLogin(){
  const v=$('loginView'); if(v) v.classList.remove('show');
  clearInterval(lgPoll); lgPoll=null;
}

async function doLogin(){
  const u=($('lgUser').value||'').trim();
  const p=$('lgPass').value||'';
  const btn=$('lgBtn'), err=$('lgErr');
  if(!u||!p){ err.textContent='用户名和密码都要填'; return; }
  btn.disabled=true; btn.textContent='正在验证凭据…'; err.textContent='';
  try{
    const r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({username:u,password:p})});
    const j=await r.json();
    if(!r.ok||j.error){ err.textContent=j.error||('登录失败 HTTP '+r.status); return; }
    setToken(j.token||'');
    if($('lgRemember').checked) localStorage.setItem('cw_user',u); else localStorage.removeItem('cw_user');
    hideLogin();
    toast(`已登录 · ${j.meta&&j.meta.gpu?j.meta.gpu:'ComfyUI'} · ${j.meta&&j.meta.version?('v'+j.meta.version):''}`);
    await load(); openHome();
    setUpdateDot(true); resetUpdateEditor();
    health(); setInterval(health,12000);
  }catch(e){
    err.textContent='请求失败：'+e.message;
  }finally{
    btn.disabled=false; btn.textContent='连接并登录';
  }
}

async function logout(){
  if(!confirm('退出登录？本机凭据仍保留在 data/auth.json，下次打开需重新登录。')) return;
  await fetch('/api/logout',{method:'POST',body:'{}'});
  setToken('');
  toast('已退出');
  showLogin(null);
}

async function boot(){
  initBrandFX();
  initCursorFX();
  const st=await fetchLoginStatus();
  if(!st || !st.authed){ showLogin(st||null); return; }
  hideLogin();
  if(st.default_user && $('lgUser')) $('lgUser').value=st.default_user;
  await load(); openHome(); health(); setInterval(health,12000); startAutoSync();
  loadPresets();
  setUpdateDot(true); resetUpdateEditor();
  // 后端把端口先起来、工作流在后台同步：列表为空就自动等它同步完
  if(!((STATE && STATE.workflows) || []).length) waitWorkflows();
  // 公告：打开就拉一次（有新内容自动弹窗），之后每 5 秒同步一次
  loadNotice();
  clearInterval(noticeTimer);
  noticeTimer = setInterval(loadNotice, 5000);
}

// ---------- 加载 ----------
let wfWaitTimer=null, wfWaitN=0;
function waitWorkflows(){
  clearInterval(wfWaitTimer); wfWaitN=0;
  toast('正在同步工作流，稍候…');
  wfWaitTimer=setInterval(async ()=>{
    wfWaitN++;
    try{ await fetch('/api/refresh-workflows',{method:'POST',body:'{}'}); }catch(e){}
    try{ await load(); }catch(e){}
    const n=((STATE && STATE.workflows) || []).length;
    if(n){
      clearInterval(wfWaitTimer); wfWaitTimer=null;
      toast(`工作流已同步（${n} 个）`);
    }else if(wfWaitN>=30){
      clearInterval(wfWaitTimer); wfWaitTimer=null;
      toast('工作流还没同步到，可点「↻ 刷新」重试',true);
    }
  }, 6000);
}
async function load(){
  const r=await fetch('/api/state');
  if(r.status===401){ showLogin(null); return; }
  STATE=await r.json();
  // 恢复上次的 图像/视频 模式；视频模式下若当前流程不是视频流程就换到指定的视频流程
  applyModeUI(true);
  if(OUT_MODE==='video'){
    const vids=modeWfs().filter(w=>w.ok).map(w=>w.name);
    if(vids.length && vids.indexOf(WF_NAME)<0) WF_NAME=vids[0];
  }else if(WF_NAME && (!capsOf(WF_NAME).name || isVideoWf(WF_NAME)) && STATE.default_workflow){
    // 图像模式不列视频流程：当前若是视频流程就换回默认图像流程
    WF_NAME=STATE.default_workflow;
  }
  if(!WF_NAME) WF_NAME = localStorage.getItem('wf') || STATE.default_workflow || '';
  renderWorkflowSelect();
  onWorkflowChange(true);
  render();
  health();
}

// 视频模式优先用后端给的 video_workflows（用户指定的三个），没配就按探测到的「视频」流程兜底
function videoWfList(){
  const known=[];
  ((STATE&&STATE.video_workflows)||[]).forEach(n=>{ const c=capsOf(n); if(c && c.ok!==false) known.push(n); });
  if(known.length) return known;
  return ((STATE&&STATE.workflows)||[]).filter(w=>w.ok && (w.kind==='视频'||w.video)).map(w=>w.name);
}
function isVideoWf(n){ return videoWfList().indexOf(n)>=0; }
function modeWfs(){
  const all=(STATE&&STATE.workflows)||[];
  const names=videoWfList();
  if(OUT_MODE==='video') return all.filter(w=>names.indexOf(w.name)>=0);
  // 图像模式：视频类流程一律不列（避免误选）
  return all.filter(w=>names.indexOf(w.name)<0 && !(w.kind==='视频'));
}

function renderWorkflowSelect(){
  const sel=$('wf'); if(!sel) return;
  const list=modeWfs();
  const html = list.map(w=>{
    const dis = w.ok? '' : ' disabled';
    return `<option value="${w.name}"${dis}>${w.label}${w.ok?'':'（不可用）'}</option>`;
  }).join('');
  ['wf','homeWf','drawerWf','gcWf'].forEach(id=>{
    const el=$(id); if(!el) return;
    el.innerHTML = html;
    if([...el.options].some(o=>o.value===WF_NAME)) el.value=WF_NAME;
  });
  if(![...sel.options].some(o=>o.value===WF_NAME) && sel.options.length){
    WF_NAME=sel.options[0].value;
    ['wf','homeWf','drawerWf','gcWf'].forEach(id=>{ const el=$(id); if(el) el.value=WF_NAME; });
  }
  const okN=STATE.workflows.filter(w=>w.ok).length;
  $('wfCount').textContent = `${STATE.workflows.length} 个工作流可用 ${okN}` + (OUT_MODE==='video'?` · 视频 ${list.length}`:'');
  const badge=$('drawerWfBadge'); if(badge) badge.textContent=`${STATE.workflows.length} 个，可用 ${okN}`;
  const hc=$('heroWfCount'); if(hc) hc.textContent=`${okN} 个可用`;
}

// 任意入口切换工作流（首页卡片 / 生成抽屉 / 顶部下拉）
function setWfFrom(name){
  if(!name) return;
  const sel=$('wf');
  if(sel && ![...sel.options].some(o=>o.value===name)){ toast('该工作流不存在或未同步',true); return; }
  WF_NAME=name;
  if(sel) sel.value=name;
  onWorkflowChange();
}

function capsOf(name){return STATE.workflows.find(w=>w.name===name)||{}}

/* ---------- 视频时长（秒） ---------- */
// 档位由 MiniMax H3 决定（后端 video_duration 配置，默认 5/10/15 秒）
function durCfg(){
  const cfg=(STATE&&STATE.video_duration)||{};
  const presets=(cfg.presets&&cfg.presets.length)?cfg.presets.slice():[5,10,15];
  return {min:(cfg.min!=null?+cfg.min:5), max:(cfg.max!=null?+cfg.max:15), presets};
}
let curDuration=null, durForWf='';
function syncDurUI(){
  const c=capsOf(WF_NAME);
  const vid=(OUT_MODE==='video');
  const supported = vid && !!c.can_duration;
  ['homeDurWrap','gcDurWrap'].forEach(id=>{ const el=$(id); if(el) el.style.display = vid?'inline-flex':'none'; });
  ['homeDur','gcDur'].forEach(id=>{ const el=$(id); if(el) el.style.display = supported?'':'none'; });
  ['homeDurNote','gcDurNote'].forEach(id=>{ const el=$(id); if(el) el.style.display = (vid&&!supported)?'':'none'; });
  // 抽屉「新建生成」里的时长：只在视频模式出现
  const dF=$('durField');
  if(dF) dF.style.display = vid?'':'none';
  const dRow=$('durRow'), dNote=$('durFieldNote'), dBadge=$('durFieldBadge');
  if(dRow) dRow.style.display = supported?'flex':'none';
  if(dNote) dNote.style.display = (vid&&!supported)?'block':'none';
  const cfg0=durCfg();
  if(dBadge) dBadge.textContent = cfg0.presets.map(s=>(+s).toFixed(0)).join(' / ')+' 秒';
  if(!supported) return;
  if(durForWf!==WF_NAME){                       // 换流程就回到它自己的工作流默认秒数
    const dv=(c.duration_default!=null)? +c.duration_default : durCfg().presets[0];
    curDuration=dv; durForWf=WF_NAME;
  }
  fillDurOptions();
  ['homeDur','gcDur'].forEach(id=>{ const el=$(id); if(el) el.value=String(curDuration); });
  renderDurChips();
}
/* 抽屉里的时长按钮：按 video_duration 的档位生成，选中高亮 */
function renderDurChips(){
  const row=$('durRow'); if(!row) return;
  const cfg=durCfg();
  const want=cfg.presets.map(s=>`${(+s).toFixed(0)}s`).join(',');
  if(row.dataset.p!==want){
    row.dataset.p=want;
    row.innerHTML=cfg.presets.map(s=>{
      const v=(+s).toFixed(0);
      return `<button type="button" class="chip" data-d="${v}" onclick="setDurationFrom(${v})">${v} 秒</button>`;
    }).join('');
  }
  [...row.querySelectorAll('[data-d]')].forEach(b=>{
    b.classList.toggle('on', +b.dataset.d === +(curDuration||0));
  });
}
function fillDurOptions(){
  const cfg=durCfg();
  const html=cfg.presets.map(s=>`<option value="${s}">${(+s).toFixed(0)} 秒</option>`).join('');
  ['homeDur','gcDur'].forEach(id=>{
    const el=$(id); if(!el) return;
    if(el.innerHTML!==html) el.innerHTML=html;
    const c=capsOf(WF_NAME);
    el.title=`可选 ${cfg.presets.map(s=>(+s).toFixed(0)).join(' / ')} 秒（${Math.round(cfg.min)}–${Math.round(cfg.max)} 秒，受 MiniMax H3 限制）`;
  });
}
function setDurationFrom(v){
  const cfg=durCfg();
  let s=+v;
  if(!s) return;
  s=Math.max(cfg.min, Math.min(cfg.max, s));
  curDuration=s;
  ['homeDur','gcDur'].forEach(id=>{ const el=$(id); if(el) el.value=String(s); });
  renderDurChips();
  toast(`视频时长 ${s.toFixed(0)} 秒`);
}

/* ---------- 图像 / 视频 模式 ---------- */
function applyModeUI(light){
  document.body.classList.toggle('vmode', OUT_MODE==='video');
  ['homeMode','gcMode'].forEach(id=>{
    const b=$(id); if(!b) return;
    [...b.querySelectorAll('.ms')].forEach(x=>x.classList.toggle('on', x.dataset.m===OUT_MODE));
  });
  const g=$('homeGen'); if(g) g.textContent = OUT_MODE==='video' ? '🎬 生成视频' : '✦ 生成';
  const g2=$('gcGen'); if(g2) g2.textContent = OUT_MODE==='video' ? '🎬 生成视频' : '✦ 生成';
  const sub=$('homeBrandSub');
  if(sub && OUT_MODE==='video') sub.textContent = sub.textContent.replace(' · 视频模式','') + ' · 视频模式';
  if(sub && OUT_MODE!=='video') sub.textContent = sub.textContent.replace(' · 视频模式','');
  const tip=$('homeTip');
  if(tip) tip.textContent = OUT_MODE==='video'
    ? '视频模式 · Enter 提交 · 画幅与时长由所选视频流程决定'
    : '按 Enter 直接提交 · Shift+Enter 换行';
  if(!light) renderWorkflowSelect();
  renderHomeWfChips();
  updateHomeRef();
  syncDurUI();
  syncSizeUI();
}
function setOutMode(m){
  m = (m==='video') ? 'video' : 'image';
  if(OUT_MODE===m){ applyModeUI(); return; }
  OUT_MODE=m;
  try{ localStorage.setItem('cw_out_mode', m); }catch(e){}
  const vids=modeWfs().filter(w=>w.ok).map(w=>w.name);
  if(m==='video' && vids.length && vids.indexOf(WF_NAME)<0){ WF_NAME=vids[0]; }
  // 回图像模式时，如果当前是视频流程就换回默认图像流程
  if(m!=='video' && isVideoWf(WF_NAME)){
    const imgs=modeWfs().filter(w=>w.ok).map(w=>w.name);
    const def=STATE.default_workflow;
    WF_NAME = (def && imgs.indexOf(def)>=0) ? def : (imgs[0]||'');
  }
  // 灵感广场跟着切筛选：视频模式只看视频作品
  homeKind = (m==='video') ? '视频' : '全部';
  [...document.querySelectorAll('.filters .chip')].forEach(c=>{
    if(c.dataset && c.dataset.k) c.classList.toggle('on', c.dataset.k===homeKind);
  });
  applyModeUI();
  if(m==='video' && needsImage(WF_NAME) && !refImages.length){
    toast('这个视频流程要参考图，点「参考图」加上首帧',true);
  }else{
    toast(m==='video'?'已切到视频模式 · 只列可用的视频流程':'已切回图像模式');
  }
  if(WF_NAME) onWorkflowChange(true);
}

// ---------- 预设提示词 ----------
let PP_ITEMS=[], PP_TAB='official', PP_MEDIA='all', PP_EDIT_ID=null, PP_LOADED=false;
function presetMediaLabel(m){ return m==='image'?'🖼 图片':(m==='video'?'🎬 视频':'✦ 通用'); }
function presetMatchesMedia(m){
  if(PP_MEDIA==='all') return true;
  return m===PP_MEDIA || m==='both';
}
function updatePresetCounts(){
  const mine=PP_ITEMS.filter(i=>i.source==='custom').length;
  const off=PP_ITEMS.filter(i=>i.source==='official').length;
  if($('homePresetCount')) $('homePresetCount').textContent = off+mine;
  if($('ppMineCount')) $('ppMineCount').textContent = mine;
  if($('ppOfficialCount')) $('ppOfficialCount').textContent = off;
}
async function loadPresets(){
  try{
    const r=await fetch('/api/presets');
    if(!r.ok) throw new Error('HTTP '+r.status);
    const d=await r.json();
    PP_ITEMS=(d.items||[]).filter(i=>i && i.id && i.content);
    PP_LOADED=true;
    updatePresetCounts();
    if($('ppMask') && $('ppMask').classList.contains('show')) renderPresetList();
  }catch(e){
    if($('ppMask') && $('ppMask').classList.contains('show')) toast('预设提示词加载失败：'+e.message,true);
  }
}
function openPresets(){
  const mask=$('ppMask'); if(!mask) return;
  mask.classList.add('show');
  if(!PP_LOADED) loadPresets();
  PP_MEDIA = (OUT_MODE==='video') ? 'video' : 'image';
  setPresetTab(PP_TAB || 'official');
  setPresetMedia(PP_MEDIA);
  updatePresetCounts();
  setTimeout(()=>{ const s=$('ppSearch'); if(s) s.focus(); },120);
}
function closePresets(){
  const mask=$('ppMask'); if(mask) mask.classList.remove('show');
  closePresetEditor();
}
function setPresetTab(t){
  PP_TAB = (t==='mine'||t==='recent') ? t : 'official';
  document.querySelectorAll('#ppTabs .pp-tab').forEach(b=>b.classList.toggle('on', b.dataset.tab===PP_TAB));
  showPresetList();
  renderPresetList();
}
function setPresetMedia(m){
  PP_MEDIA = (m==='image'||m==='video') ? m : 'all';
  document.querySelectorAll('#ppMediaSeg button').forEach(b=>b.classList.toggle('on', b.dataset.f===PP_MEDIA));
  renderPresetList();
}
function showPresetList(){
  const list=$('ppListPane'), edit=$('ppEditPane'), tools=$('ppTools');
  if(list) list.style.display='';
  if(edit) edit.classList.remove('show');
  if(tools) tools.style.display='';
  PP_EDIT_ID=null;
}
function renderPresetList(){
  if(!$('ppGrid')) return;
  if(!PP_LOADED){
    $('ppGrid').innerHTML='';
    $('ppEmpty').style.display='none';
    if($('ppCount')) $('ppCount').textContent='正在加载预设…';
    return;
  }
  const q=($('ppSearch') && $('ppSearch').value || '').trim().toLowerCase();
  let list=PP_ITEMS.slice();
  if(PP_TAB==='mine') list=list.filter(i=>i.source==='custom');
  else if(PP_TAB==='official') list=list.filter(i=>i.source==='official');
  else list=list.filter(i=>i.last_used>0).sort((a,b)=>b.last_used-a.last_used);
  list=list.filter(i=>presetMatchesMedia(i.media));
  if(q) list=list.filter(i=>((i.name||'')+' '+(i.content||'')).toLowerCase().indexOf(q)>=0);
  if(PP_TAB==='mine') list.sort((a,b)=>(b.updated||0)-(a.updated||0));
  else if(PP_TAB==='recent') list.sort((a,b)=>(b.last_used||0)-(a.last_used||0));

  $('ppGrid').innerHTML=list.map(i=>{
    const badge=i.media==='image'?'img':(i.media==='video'?'video':'both');
    const isMine=i.source==='custom';
    return `<div class="pp-card" data-id="${escapeHtml(i.id)}" onclick="applyPreset('${escapeHtml(i.id)}')" title="点击填入首页输入框">
      <div class="pp-card-top">
        <div class="pp-card-name">${escapeHtml(i.name)}</div>
        <span class="pp-badge ${badge}">${presetMediaLabel(i.media)}</span>
      </div>
      <div class="pp-card-text">${escapeHtml(i.content)}</div>
      <div class="pp-card-foot">
        <span class="src">${isMine?'我的':'官方'}</span>
        <span class="uses">${i.uses?('使用 '+i.uses):'未使用'}</span>
        <div class="pp-card-acts">${isMine?`<button class="pp-act" onclick="event.stopPropagation();openPresetEditor('${escapeHtml(i.id)}')">编辑</button><button class="pp-act del" onclick="event.stopPropagation();deletePreset('${escapeHtml(i.id)}')">删除</button>`:''}</div>
      </div>
    </div>`;
  }).join('');

  const empty=list.length===0;
  $('ppEmpty').style.display=empty?'flex':'none';
  $('ppGrid').style.display=empty?'none':'grid';
  const title=$('ppEmptyTitle'), hint=$('ppEmptyHint'), create=$('ppEmptyCreate');
  if(empty){
    if(PP_TAB==='mine'){ title.textContent='暂无我的提示词预设'; hint.textContent='把常用的画面描述、镜头语言或负面词存成预设，下次一键填入。'; if(create) create.style.display=''; }
    else if(PP_TAB==='official'){ title.textContent='没有匹配的官方预设'; hint.textContent='换个关键词，或把筛选切到「全部」。'; if(create) create.style.display='none'; }
    else { title.textContent='还没有最近使用记录'; hint.textContent='点击任意提示词预设填入首页后，这里会按最近使用排序。'; if(create) create.style.display='none'; }
  }
  const total=PP_ITEMS.length;
  const mine=PP_ITEMS.filter(i=>i.source==='custom').length;
  if($('ppCount')) $('ppCount').textContent = `共 ${total} 个 · 我的 ${mine} · 官方 ${total-mine}`;
}
function applyPreset(id){
  const item=PP_ITEMS.find(i=>i.id===id); if(!item) return;
  if(item.media!=='both' && OUT_MODE!==item.media){ try{ setOutMode(item.media); }catch(e){} }
  const p=$('homePrompt'); if(!p){ toast('首页输入框未就绪',true); return; }
  p.value=item.content;
  p.classList.remove('flash'); void p.offsetWidth; p.classList.add('flash');
  item.uses=(item.uses||0)+1; item.last_used=Date.now()/1000;
  fetch('/api/presets/use',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:item.id})}).catch(()=>{});
  closePresets();
  openHome();
  setTimeout(()=>{ try{ p.focus(); p.setSelectionRange(p.value.length,p.value.length); }catch(e){} },80);
  toast(`已填入「${item.name}」`);
}
function openPresetEditor(id){
  let item=id?PP_ITEMS.find(i=>i.id===id):null;
  PP_EDIT_ID=item && item.source==='custom' ? item.id : null;
  $('ppEditTitle').textContent = PP_EDIT_ID ? '编辑提示词预设' : '新建提示词预设';
  $('ppName').value = item ? (PP_EDIT_ID?item.name:(item.name+' · 副本')) : '';
  $('ppContent').value = item ? item.content : '';
  const m=item && item.media ? item.media : (OUT_MODE==='video'?'video':'image');
  $('ppMedia').value=m;
  $('ppEditState').textContent='';
  $('ppEditState').style.color='';
  $('ppSaveBtn').disabled=false; $('ppSaveBtn').textContent='保存预设';
  $('ppListPane').style.display='none';
  $('ppTools').style.display='none';
  $('ppEditPane').classList.add('show');
  setTimeout(()=>{ const n=$('ppName'); if(n){ n.focus(); n.select(); } },80);
}
function closePresetEditor(){
  const edit=$('ppEditPane'); if(!edit) return;
  edit.classList.remove('show');
  if($('ppListPane')) $('ppListPane').style.display='';
  if($('ppTools')) $('ppTools').style.display='';
  PP_EDIT_ID=null;
  renderPresetList();
}
async function savePreset(){
  const name=($('ppName').value||'').trim();
  const content=($('ppContent').value||'').trim();
  const media=$('ppMedia').value||'both';
  const state=$('ppEditState');
  if(!name){ state.textContent='请填写预设名称'; state.style.color='#ec8884'; $('ppName').focus(); return; }
  if(!content){ state.textContent='请填写提示词内容'; state.style.color='#ec8884'; $('ppContent').focus(); return; }
  const btn=$('ppSaveBtn'); btn.disabled=true; btn.textContent='保存中…'; state.textContent='正在保存'; state.style.color='';
  try{
    const r=await fetch('/api/presets/save',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:PP_EDIT_ID,name,content,media})});
    const d=await r.json().catch(()=>({}));
    if(!r.ok) throw new Error(d.error||('HTTP '+r.status));
    const item=d.item;
    if(item){
      const idx=PP_ITEMS.findIndex(i=>i.id===item.id);
      if(idx>=0) PP_ITEMS[idx]=item; else PP_ITEMS.push(item);
    }
    PP_TAB='mine'; PP_MEDIA='all';
    updatePresetCounts(); showPresetList();
    document.querySelectorAll('#ppTabs .pp-tab').forEach(b=>b.classList.toggle('on',b.dataset.tab==='mine'));
    document.querySelectorAll('#ppMediaSeg button').forEach(b=>b.classList.toggle('on',b.dataset.f==='all'));
    renderPresetList();
    toast(PP_EDIT_ID?'预设已更新':'预设已创建');
    PP_EDIT_ID=null;
  }catch(e){
    state.textContent=e.message; state.style.color='#ec8884';
  }finally{
    btn.disabled=false; btn.textContent='保存预设';
  }
}
async function deletePreset(id){
  const item=PP_ITEMS.find(i=>i.id===id); if(!item) return;
  if(!confirm(`确定删除「${item.name}」？删除后不会影响已填入的提示词。`)) return;
  try{
    const r=await fetch('/api/presets/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id})});
    const d=await r.json().catch(()=>({}));
    if(!r.ok) throw new Error(d.error||('HTTP '+r.status));
    PP_ITEMS=PP_ITEMS.filter(i=>i.id!==id);
    updatePresetCounts(); renderPresetList();
    toast('预设已删除');
  }catch(e){ toast('删除失败：'+e.message,true); }
}

function onWorkflowChange(silent){
  WF_NAME = $('wf').value || WF_NAME;
  try{ localStorage.setItem('wf', WF_NAME); }catch(e){}
  const c = capsOf(WF_NAME);
  $('wfKind').textContent = c.kind || '—';
  $('caps').innerHTML = [
    ['提示词', c.has_prompt],
    ['参考图', c.can_image],
    ['尺寸', c.size_mode!=='none'],
    ['种子', c.can_seed],
    ['LoRA', c.can_lora]
  ].map(([k,on])=>`<span class="cap ${on?'on':'off'}">${k}</span>`).join('');

  // 按能力禁用控件
  const imgOn = !!c.can_image;
  $('drop').classList.toggle('disabled', !imgOn);
  $('fileInput').disabled = !imgOn;
  if(!imgOn){ $('dropName').textContent='该工作流没有图片输入'; $('dropHint').textContent='纯文生图 / 视频流程'; }
  $('ratioField').style.display = c.size_mode==='none' ? 'none' : '';
  $('mpField').style.display = c.size_mode==='none' ? 'none' : '';
  $('seed').disabled = !c.can_seed;
  $('loraField').style.display = c.can_lora ? '' : 'none';
  ['homeWf','drawerWf'].forEach(id=>{ const el=$(id); if(el && el.value!==WF_NAME) el.value=WF_NAME; });
  if(typeof syncHomeWfUI==='function') syncHomeWfUI();
  if(typeof syncDurUI==='function') syncDurUI();
  if(typeof syncSizeUI==='function') syncSizeUI();
  if(!silent) toast('已切到 · '+(c.label||WF_NAME));
}

// ---------- 渲染 ----------
function itemState(it){
  if(it.status==='done') return 'done';
  if(it.status==='error') return 'error';
  const j=STATE.jobs[it.prompt_id]; return (j&&j.status)||'queued';
}
let viewMode = localStorage.getItem('viewMode') || 'grid';
let homeKind = '全部';

function dateLabel(ts){
  const d=new Date((ts||0)*1000), now=new Date();
  const k=x=>`${x.getFullYear()}-${x.getMonth()}-${x.getDate()}`;
  if(k(d)===k(now)) return '今天';
  if(k(d)===k(new Date(now.getTime()-86400000))) return '昨天';
  return `${d.getMonth()+1} 月 ${d.getDate()} 日`;
}
function groupByDate(items){
  const order=[], map=new Map();
  items.forEach(it=>{
    const g=dateLabel(it.created);
    if(!map.has(g)){ map.set(g,[]); order.push(g); }
    map.get(g).push(it);
  });
  return order.map(g=>({label:g, items:map.get(g)}));
}

let renderCap = 60;
function favIds(){ return new Set((STATE.favorites||[]).map(x=>x.prompt_id)); }
function isFav(pid){ return (STATE.favorites||[]).some(x=>x.prompt_id===pid); }
function favItem(pid){ return (STATE.favorites||[]).find(x=>x.prompt_id===pid); }
function findItem(pid){ return STATE.items.find(x=>x.prompt_id===pid) || favItem(pid); }

function cardHtml(it, favView){
  const st=itemState(it), file=(it.files||[])[0];
  let media;
  const vid = st==='done'&&file&&isVideoFile(file);
  if(st==='done'&&file) media=vid
    ? `${mediaThumb(file,'thumb','muted loop playsinline preload="metadata"')}<div class="vtag">🎬 视频</div>`
    : mediaThumb(file,'thumb');
  else if(st==='error') media=`<div class="skeleton" style="aspect-ratio:4/3;display:grid;place-items:center;animation:none;color:#ff9c85">生成失败<br><span style="font-size:11px;color:#77777f">点开看原因</span></div>`;
  else media=`<div class="skeleton" style="aspect-ratio:4/3;display:grid;place-items:center;color:#8f8f98;font-size:12px">排队 / 生成中…</div>`;
  const badge = st==='done'? '' : `<div class="state ${st==='error'?'error':'running'}">${st==='error'?'失败':(st==='running'?'生成中':'排队中')}</div>`;
  const favd = isFav(it.prompt_id);
  return `<div class="card${favView?' fav-card':''}" onclick="openViewer('${it.prompt_id}')">
    <div class="imgwrap">
      ${media}
      <div class="mtag" title="${escapeHtml(it.workflow||'')}">${escapeHtml(shortWf(it.workflow))}</div>
      ${st==='done'?`<span class="fav-btn ${favd?'on':''}" title="${favd?'取消收藏':'收藏这张'}" onclick="event.stopPropagation();toggleFav('${it.prompt_id}')">★</span>`:''}
      ${badge}
    </div>
    <div class="pbody">
      <div class="ptext">${escapeHtml(it.prompt||'(无提示词)')}</div>
      <div class="acts">
        <span class="act-same" onclick="event.stopPropagation();actSame('${it.prompt_id}')">✦ 做同款</span>
        <span class="act-ico" title="复制提示词" onclick="event.stopPropagation();copyPromptOf('${it.prompt_id}')">⧉</span>
        <span class="act-ico" title="下载" onclick="event.stopPropagation();downloadOf('${it.prompt_id}')">↓</span>
        <span class="act-more" onclick="event.stopPropagation();openViewer('${it.prompt_id}')">详情 ›</span>
      </div>
      <div class="meta" style="padding:9px 0 0">
        ${it.aspect?`<span class="tag">${ratioShort(it.aspect)}</span>`:''}
        ${it.megapixels?`<span class="tag">${(+it.megapixels).toFixed(1)}MP</span>`:''}
        ${it.origin?`<span class="tag" title="发起生成的设备">${escapeHtml(it.origin)}</span>`:''}
        <span class="grow"></span><span>${fmtTime(it.created)}</span>
      </div>
    </div></div>`;
}

function copyPromptOf(id){
  const it=findItem(id); if(!it) return;
  const t=it.prompt||'';
  if(navigator.clipboard) navigator.clipboard.writeText(t).then(()=>toast('提示词已复制'),()=>toast('复制失败，请手动选中',true));
  else toast('当前浏览器不支持自动复制',true);
}
function downloadOf(id){
  const it=findItem(id); const f=((it&&it.files)||[])[0]; if(!f) return toast('这张还没有图',true);
  const a=document.createElement('a'); a.href=imgUrl(f); a.download=f.filename||'image.png'; a.click();
}
async function actSame(id){
  if(!findItem(id)) return;
  toast('正在用同参数重新生成…');
  const j=await (await fetch('/api/rerun',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({prompt_id:id, seed:null})})).json();
  if(j.error) return toast('失败：'+j.error,true);
  await load(); openGenView(j.prompt_id);
}

function rowHtml(it){
  const st=itemState(it), file=(it.files||[])[0];
  const thumb=(st==='done'&&file)
    ? `<div class="thumbbox"><img src="${imgUrl(file,true)}"  alt=""></div>`
    : `<div class="thumbbox">${st==='error'?'失败':'…'}</div>`;
  const t=(it.created||0)*1000;
  const full=new Date(t).toLocaleString('zh-CN',{hour12:false});
  return `<div class="li" onclick="openViewer('${it.prompt_id}')">
    ${thumb}
    <div class="txt">
      <div class="t1">${escapeHtml(it.prompt||'(无提示词)')}</div>
      <div class="t2">${escapeHtml(shortWf(it.workflow))} · ${full}${it.seed?` · seed ${it.seed}`:''}</div>
    </div>
    <div class="rt">
      ${it.aspect?`<span class="tag">${ratioShort(it.aspect)}</span>`:''}
      ${it.megapixels?`<span class="tag">${(+it.megapixels).toFixed(1)}MP</span>`:''}
      <span class="tag">${st==='done'?'已完成':(st==='error'?'失败':'进行中')}</span>
    </div></div>`;
}

function render(){
  const kw=($('q').value||'').trim().toLowerCase();
  let items;
  if(filter==='fav'){
    items=(STATE.favorites||[]).filter(it=>{
      if(ratioFilter!=='all'&&!(it.aspect||'').startsWith(ratioFilter))return false;
      if(kw&&!(it.prompt||'').toLowerCase().includes(kw))return false;
      return true;
    });
  }else{
    items=STATE.items.filter(it=>{
      const st=itemState(it);
      if(filter==='running'&&!(st==='queued'||st==='running'))return false;
      if(filter==='done'&&st!=='done')return false;
      if(ratioFilter!=='all'&&!(it.aspect||'').startsWith(ratioFilter))return false;
      if(kw&&!(it.prompt||'').toLowerCase().includes(kw))return false;
      return true;
    });
  }
  const shown=(filter==='fav'||kw)?items:items.slice(0,renderCap);
  $('empty').style.display=items.length?'none':'block';
  $('empty').innerHTML = filter==='fav'
    ? '<b>还没有收藏</b>在作品卡片右上角点 ★，收藏会一直保留'
    : '<b>还没有作品</b>点右上角「新建生成」，用工作流跑第一张图';
  const fc=$('favCount'); if(fc) fc.textContent=String((STATE.favorites||[]).length);
  const hint=$('libHint');
  if(hint){
    const p=STATE.library_policy||{};
    hint.textContent = p.enabled===false ? '自动清理已关闭' : '每周清理 · 只保留今天和收藏';
    hint.title = p.enabled===false ? '自动清理已在 config.local.json 关闭' : '清理今天之前的所有非收藏卡片；只改工作台记录，不动 ComfyUI 原文件';
  }
  const groups=groupByDate(shown);
  const more=items.length-shown.length;
  $('grid').innerHTML = groups.map(g=>{
    const head=`<div class="group-head"><b>${g.label}</b><span>${g.items.length} ${viewMode==='grid'?'张':'条'}</span><span class="ln"></span></div>`;
    return head + (viewMode==='grid'
      ? `<div class="grid${filter==='fav'?' fav-grid':''}">${g.items.map(it=>cardHtml(it,filter==='fav')).join('')}</div>`
      : `<div class="list-wrap">${g.items.map(rowHtml).join('')}</div>`);
  }).join('') + (more>0?`<div class="more-cards"><button class="btn" onclick="moreCards()">加载更多（还剩 ${more} 条）</button></div>`:'');
  pollManage();
  if($('homeView').classList.contains('show')) renderHome();
}
function moreCards(){ renderCap+=60; render(); }

function pollManage(){
  const busy=STATE.items.some(it=>{const s=itemState(it);return s==='queued'||s==='running';});
  if(busy&&!pollTimer) pollTimer=setInterval(load,2500);
  if(!busy&&pollTimer){clearInterval(pollTimer);pollTimer=null;}
}

function escapeHtml(s){return String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function setFilter(el){document.querySelectorAll('[data-f]').forEach(c=>c.classList.remove('on'));el.classList.add('on');filter=el.dataset.f;renderCap=60;render()}
function setRatio(el){document.querySelectorAll('[data-r]').forEach(c=>c.classList.remove('on'));el.classList.add('on');ratioFilter=el.dataset.r;renderCap=60;render()}

async function toggleFav(pid){
  const it=findItem(pid);
  if(!it) return toast('找不到这张作品',true);
  const on=isFav(pid);
  try{
    const r=await fetch('/api/favorites/toggle',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({prompt_id:pid,item:it})});
    const j=await r.json();
    if(!r.ok||j.error) throw new Error(j.error||('HTTP '+r.status));
    STATE.favorites=j.items||[];
    render();
    if(current && current.prompt_id===pid){
      const fv=$('vFavBtn'); if(fv) fv.textContent=isFav(pid)?'★ 取消收藏':'★ 收藏';
    }
    toast(on?'已取消收藏':'已收藏，清理历史也会保留');
  }catch(e){ toast('收藏失败：'+(e.message||e),true); }
}
async function toggleCurrentFav(){
  if(!current) return;
  const pid=current.prompt_id;
  await toggleFav(pid);
  if(!isFav(pid) && !STATE.items.some(x=>x.prompt_id===pid)) closeViewer();
}
async function cleanupLibrary(){
  if(!confirm('清除今天之前的所有非收藏卡片？\n\n· 今天生成的作品全部保留\n· 收藏夹内容全部保留\n· 不会删除 ComfyUI 上的任何原文件')) return;
  try{
    const r=await fetch('/api/library/cleanup',{method:'POST'});
    const j=await r.json();
    if(!r.ok||j.error) throw new Error(j.error||('HTTP '+r.status));
    toast(`已清理 ${j.removed} 条今天之前的记录，保留今天 ${j.kept} 条 / 收藏 ${j.favorites} 条`);
    renderCap=60; await load();
  }catch(e){ toast('清理失败：'+(e.message||e),true); }
}

function setView(el){
  document.querySelectorAll('[data-v]').forEach(c=>c.classList.remove('on'));
  el.classList.add('on');
  viewMode = el.dataset.v;
  localStorage.setItem('viewMode', viewMode);
  render();
}
function toggleView(){
  viewMode = viewMode==='grid' ? 'list' : 'grid';
  localStorage.setItem('viewMode', viewMode);
  applyViewMode();
  render();
}
function applyViewMode(){
  document.querySelectorAll('[data-v]').forEach(c=>c.classList.toggle('on', c.dataset.v===viewMode));
  const t=$('viewToggle');
  if(t){
    t.textContent = viewMode==='grid' ? '▦ 图像' : '☰ 列表';
    t.classList.add('on');
  }
}

// ---------- 首页 / 导航 ----------
function updateQuickEst(){
  const txt=mpValueText(currentMp());
  if($('homeMpText')) $('homeMpText').textContent = txt;
  if($('gcMpText')) $('gcMpText').textContent = txt;
}
function quickGen(){
  const t=(($('homePrompt')&&$('homePrompt').value)||'').trim();
  if(t) homeGenerate(); else { const p=$('homePrompt'); if(p) p.focus(); }
}

const NAV_VIEW={navHome:'homeView',navGen:'genView',navFlow:'flowView',navDocs:'docsView',navUpdates:'updatesView',navShare:'shareView',navAI:'aiView'};
function hideAllPages(keepId){
  ['homeView','genView','flowView','docsView','updatesView','shareView','aiView'].forEach(id=>{
    const e=$(id); if(e && id!==keepId) e.classList.remove('show');
  });
}
function setNav(id){
  ['navHome','navLib','navShare','navGen','navFlow','navDocs','navUpdates','navAI','navCanvas'].forEach(k=>{ const e=$(k); if(e) e.classList.remove('active'); });
  const e=$(id); if(e) e.classList.add('active');
  // 页面互斥：一次只允许一个全屏页出现，避免切换时旧页（含资产库）闪一下再回来
  hideAllPages(NAV_VIEW[id] || null);
}

/* ---------- 文档库 ---------- */
let docList=[], docCur=null, docSheetIdx=0, docQuery='', docRowsView=[];
const DOC_ICON={'.xlsx':'▦','.xlsm':'▦','.csv':'▦','.tsv':'▦','.docx':'▤','.pdf':'▣','.md':'✎','.txt':'✎','.json':'{}'};
const docIcon=e=>DOC_ICON[(e||'').toLowerCase()]||'▢';
function docSize(n){
  n=n||0;
  if(n>=1048576) return (n/1048576).toFixed(1)+' MB';
  return Math.max(1,Math.round(n/1024))+' KB';
}

async function openDocs(){
  if(typeof setSplit==='function') setSplit(false);
  ['homeView','genView','shareView','flowView'].forEach(id=>{ const e=$(id); if(e) e.classList.remove('show'); });
  if(genTimer){ clearInterval(genTimer); genTimer=null; }
  if(typeof shareTimer!=='undefined' && shareTimer){ clearInterval(shareTimer); shareTimer=null; }
  if($('composer')) $('composer').style.display='none';
  $('docsView').classList.add('show');
  setNav('navDocs');
  bindDocDrop();
  await loadDocs();
  animView($('docsView'));
}
function closeDocs(){ $('docsView').classList.remove('show'); showLibrary(); }

/* ---------- 更新日志：软件 Release Notes 风格 ---------- */
let UPDATES_STATE=[], upDraft=[], upEditId=null, upSig='', upPoll=null, upLoadedOnce=false, upUnread=true, upBound=false;
const WEEK_CN=['周日','周一','周二','周三','周四','周五','周六'];
const UP_TAG_CLASS={'新增':'new','优化':'opt','修复':'fix','调整':'adj','文档':'doc'};

function setUpdateDot(on){
  upUnread=!!on;
  const d=$('navUpdateDot'); if(d) d.classList.toggle('show',upUnread);
}
function updateDateToday(){
  const d=new Date(); return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;
}
function updateWeekday(date){
  if(!date) return '';
  const d=new Date(date+'T00:00:00');
  return isNaN(d.getTime())?'':WEEK_CN[d.getDay()];
}
function updateTime(ts){
  if(!ts) return '—';
  const d=new Date(ts*1000);
  return `${d.getMonth()+1}/${d.getDate()} ${String(d.getHours()).padStart(2,'0')}:${String(d.getMinutes()).padStart(2,'0')}`;
}
function updateFileUrl(a){
  return withToken(apiUrl('/api/update-file?name='+encodeURIComponent(a.file)));
}
function updateKindIcon(kind){
  return kind==='video'?'🎬':kind==='image'?'🖼':'📎';
}
function updateTagHtml(tags){
  return (tags||[]).map(t=>`<span class="up-tag ${UP_TAG_CLASS[t]||'other'}">${escapeHtml(t)}</span>`).join('');
}
function updateNotes(content){
  return String(content||'').split(/\r?\n/).map(s=>s.trim()).filter(Boolean)
    .map(s=>s.replace(/^[-•·]\s*/,'')).filter(Boolean);
}

function openUpdates(){
  if(typeof setSplit==='function') setSplit(false);
  ['homeView','genView','flowView','docsView','shareView','aiView'].forEach(id=>{ const e=$(id); if(e) e.classList.remove('show'); });
  if(genTimer){ clearInterval(genTimer); genTimer=null; }
  if(typeof shareTimer!=='undefined' && shareTimer){ clearInterval(shareTimer); shareTimer=null; }
  if($('composer')) $('composer').style.display='none';
  $('updatesView').classList.add('show');
  setNav('navUpdates');
  setUpdateDot(false);                 // 看过更新页后红点消失
  bindUpdateDrop();
  if(!upLoadedOnce) resetUpdateEditor();
  loadUpdates(true);
  if(!upPoll) upPoll=setInterval(()=>{ if($('updatesView').classList.contains('show')) loadUpdates(false); }, 5000);
  animView($('updatesView'));
}
function closeUpdates(){ $('updatesView').classList.remove('show'); showLibrary(); }

function openUpdateEditor(){
  resetUpdateEditor();
  const mask=$('upEditMask'); if(mask) mask.classList.add('show');
  setTimeout(()=>{ const v=$('upVersion'); if(v) v.focus(); },120);
}
function closeUpdateEditor(){
  const mask=$('upEditMask'); if(mask) mask.classList.remove('show');
}
function scrollToUpdateEditor(){ openUpdateEditor(); }
function cancelUpdateEdit(){ closeUpdateEditor(); }

function setUpdateTags(tags){
  document.querySelectorAll('[data-uptag]').forEach(el=>{ el.checked=(tags||[]).includes(el.dataset.uptag); });
}
function readUpdateTags(){
  return [...document.querySelectorAll('[data-uptag]:checked')].map(el=>el.dataset.uptag);
}

function resetUpdateEditor(){
  upEditId=null; upDraft=[];
  if($('upVersion')) $('upVersion').value='';
  if($('upDate')) $('upDate').value=updateDateToday();
  if($('upTitle')) $('upTitle').value='';
  if($('upContent')) $('upContent').value='';
  setUpdateTags([]);
  if($('upEditorTitle')) $('upEditorTitle').textContent='新增版本';
  if($('upEditorHint')) $('upEditorHint').textContent='像写 Release Notes 一样填写版本、日期和更新条目';
  if($('upEditState')) $('upEditState').textContent='未保存';
  if($('upSaveBtn')) $('upSaveBtn').textContent='发布更新';
  renderUpDraft();
}

function editUpdate(id){
  const it=UPDATES_STATE.find(x=>x.id===id);
  if(!it) return;
  upEditId=id; upDraft=(it.attachments||[]).map(a=>({...a}));
  if($('upVersion')) $('upVersion').value=it.version||'';
  if($('upDate')) $('upDate').value=it.date||updateDateToday();
  if($('upTitle')) $('upTitle').value=it.title||'';
  if($('upContent')) $('upContent').value=(it.content||'');
  setUpdateTags(it.tags||[]);
  if($('upEditorTitle')) $('upEditorTitle').textContent='编辑版本';
  if($('upEditorHint')) $('upEditorHint').textContent='修改后可覆盖保存，列表会实时更新';
  if($('upEditState')) $('upEditState').textContent='正在编辑 '+(it.version||it.date||'');
  if($('upSaveBtn')) $('upSaveBtn').textContent='保存修改';
  renderUpDraft();
  const mask=$('upEditMask'); if(mask) mask.classList.add('show');
}

function removeUpDraft(i){ upDraft.splice(i,1); renderUpDraft(); }
function renderUpDraft(){
  const list=$('upAttachList'); if(!list) return;
  list.innerHTML=upDraft.map((a,i)=>`
    <div class="up-attach">
      ${a.kind==='image'?`<img src="${updateFileUrl(a)}" alt="" loading="lazy">`:`<div class="ico">${updateKindIcon(a.kind)}</div>`}
      <div class="nm" title="${escapeHtml(a.name)}">${escapeHtml(a.name)}</div>
      <span class="rm" onclick="removeUpDraft(${i})" title="移除附件">×</span>
    </div>`).join('');
}

async function uploadUpdateFiles(files){
  const arr=[...files];
  if(!arr.length) return;
  const st=$('upEditState');
  for(const f of arr){
    if(f.size>300*1024*1024){ toast(`「${f.name}」超过 300MB`,true); continue; }
    if(st) st.textContent='上传中 · '+f.name;
    try{
      const r=await fetch('/api/updates/upload?name='+encodeURIComponent(f.name),{
        method:'POST', body:f, headers:{'Content-Type':f.type||'application/octet-stream'}
      });
      const j=await r.json();
      if(!r.ok||j.error) throw new Error(j.error||('HTTP '+r.status));
      upDraft.push(j.attachment);
      renderUpDraft();
    }catch(e){
      toast('上传失败：'+(e.message||e),true);
    }
  }
  if(st) st.textContent=upEditId?'已修改，未保存':`已添加 ${upDraft.length} 个附件`;
}

async function saveUpdate(){
  const date=$('upDate')?$('upDate').value:'';
  const version=$('upVersion')?$('upVersion').value.trim():'';
  const title=$('upTitle')?$('upTitle').value.trim():'';
  const content=$('upContent')?$('upContent').value.trim():'';
  if(!date){ toast('请选择发布日期',true); return; }
  if(!title && !content){ toast('版本标题和更新内容至少填一项',true); return; }
  const tags=readUpdateTags();
  const btn=$('upSaveBtn'); if(btn) btn.disabled=true;
  if($('upEditState')) $('upEditState').textContent='保存中…';
  try{
    const r=await fetch('/api/updates/save',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:upEditId,date,version,title,tags,content,attachments:upDraft})});
    const j=await r.json();
    if(!r.ok||j.error) throw new Error(j.error||('HTTP '+r.status));
    toast('更新已发布');
    closeUpdateEditor();
    resetUpdateEditor();
    await loadUpdates(true);
  }catch(e){
    toast('保存失败：'+(e.message||e),true);
    if($('upEditState')) $('upEditState').textContent='未保存';
  }finally{ if(btn) btn.disabled=false; }
}

async function deleteUpdate(id){
  const it=UPDATES_STATE.find(x=>x.id===id);
  if(!it) return;
  if(!confirm(`删除 ${it.version||it.date} 的更新记录？\n\n附件文件也会一并删除。`)) return;
  try{
    const r=await fetch('/api/updates/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id})});
    const j=await r.json();
    if(!r.ok||j.error) throw new Error(j.error||('HTTP '+r.status));
    if(upEditId===id) resetUpdateEditor();
    toast('已删除');
    await loadUpdates(true);
  }catch(e){ toast('删除失败：'+(e.message||e),true); }
}

async function loadUpdates(force){
  if(!$('updatesView')) return;
  try{
    const r=await fetch('/api/updates');
    if(r.status===401){ showLogin(null); return; }
    const j=await r.json();
    if(!r.ok||j.error) throw new Error(j.error||('HTTP '+r.status));
    const items=j.items||[];
    const sig=items.map(x=>x.id+':'+x.updated).join('|');
    if(!force && sig===upSig) return;
    UPDATES_STATE=items; upSig=sig; upLoadedOnce=true;
    if(upEditId && !items.some(x=>x.id===upEditId)) resetUpdateEditor();
    renderUpdates();
    if($('upSync')) $('upSync').textContent='刚刚同步';
  }catch(e){
    if($('upSync')) $('upSync').textContent='同步失败';
  }
}

function updateAttachmentTiles(atts){
  if(!atts||!atts.length) return '';
  return `<div class="up-files">${atts.map(a=>`
    <div class="up-file ${a.kind==='video'?'video':''}" data-file="${escapeHtml(a.file)}" data-kind="${escapeHtml(a.kind)}" data-name="${escapeHtml(a.name)}" title="点击预览 ${escapeHtml(a.name)}">
      <div class="tile">${a.kind==='image'?`<img src="${updateFileUrl(a)}" alt="" loading="lazy">`:`<span class="ticon">${updateKindIcon(a.kind)}</span>`}</div>
      <div class="fn">${escapeHtml(a.name)}</div>
    </div>`).join('')}</div>`;
}

function renderUpdates(){
  const tl=$('upTimeline'); if(!tl) return;
  const items=[...UPDATES_STATE].sort((a,b)=>(b.date||'').localeCompare(a.date||'')||((b.updated||0)-(a.updated||0)));
  if($('upCount')) $('upCount').textContent=`${items.length} 个版本`;
  if($('upTotal')) $('upTotal').textContent=items.length;
  if($('upEmpty')) $('upEmpty').style.display=items.length?'none':'block';

  const latest=items[0];
  if(latest){
    if($('upLatestVer')) $('upLatestVer').textContent=latest.version||latest.date||'最新版本';
    if($('upLatestDate')) $('upLatestDate').textContent=`${latest.date||''} · ${updateWeekday(latest.date)}`;
    if($('upLatestTitle')) $('upLatestTitle').textContent=latest.title||'版本更新';
    if($('upLatestTags')) $('upLatestTags').innerHTML=updateTagHtml(latest.tags);
    if($('upLatestWhen')) $('upLatestWhen').textContent='最后编辑 '+updateTime(latest.updated);
  }else{
    if($('upLatestVer')) $('upLatestVer').textContent='v—';
    if($('upLatestDate')) $('upLatestDate').textContent='—';
    if($('upLatestTitle')) $('upLatestTitle').textContent='还没有更新记录';
    if($('upLatestTags')) $('upLatestTags').innerHTML='';
    if($('upLatestWhen')) $('upLatestWhen').textContent='—';
  }

  tl.innerHTML=items.map((it,i)=>{
    const notes=updateNotes(it.content);
    const atts=it.attachments||[];
    return `<article class="up-release ${i===0?'latest':''}">
      <div class="up-rel-head">
        <span class="up-rel-ver">${escapeHtml(it.version||it.date||'未命名版本')}</span>
        ${i===0?'<span class="up-rel-latest">最新</span>':''}
        <span class="up-rel-date">${escapeHtml(it.date||'')} · ${updateWeekday(it.date)}</span>
        <div class="up-rel-actions">
          <button class="btn" data-act="edit" data-id="${escapeHtml(it.id)}">编辑</button>
          <button class="btn del" data-act="delete" data-id="${escapeHtml(it.id)}">删除</button>
        </div>
      </div>
      <div class="up-rel-title">${escapeHtml(it.title||'版本更新')}</div>
      ${it.tags&&it.tags.length?`<div class="up-tagrow">${updateTagHtml(it.tags)}</div>`:''}
      ${notes.length?`<ul class="up-notes">${notes.map(n=>`<li>${escapeHtml(n)}</li>`).join('')}</ul>`:''}
      ${updateAttachmentTiles(atts)}
      <div class="up-rel-foot"><span>最后编辑 ${updateTime(it.updated)}</span>${atts.length?`<span>· ${atts.length} 个附件</span>`:''}</div>
    </article>`;
  }).join('');
}

function openUpdateMedia(file,kind,name){
  const url=withToken(apiUrl('/api/update-file?name='+encodeURIComponent(file)));
  const mask=$('upMediaMask'), img=$('upMediaImg'), vid=$('upMediaVideo');
  if(!mask||!img||!vid) return;
  img.style.display='none'; vid.style.display='none';
  try{ vid.pause(); vid.removeAttribute('src'); vid.load(); }catch(e){}
  if(kind==='image'){ img.src=url; img.style.display='block'; }
  else if(kind==='video'){ vid.src=url; vid.style.display='block'; vid.play().catch(()=>{}); }
  else { window.open(url,'_blank'); return; }
  const nm=$('upMediaName'); if(nm) nm.textContent=name||'';
  mask.classList.add('show');
}
function closeUpdateMedia(){
  const mask=$('upMediaMask'), img=$('upMediaImg'), vid=$('upMediaVideo');
  if(mask) mask.classList.remove('show');
  if(img){ img.removeAttribute('src'); img.style.display='none'; }
  if(vid){ try{ vid.pause(); vid.removeAttribute('src'); vid.load(); }catch(e){} vid.style.display='none'; }
}

let upDropBound=false;
function bindUpdateDrop(){
  if(upDropBound) return; upDropBound=true;
  const drop=$('upDrop'), input=$('upFiles');
  if(drop&&input){
    drop.addEventListener('click',e=>{ if(e.target!==input) input.click(); });
    input.addEventListener('change',()=>{ uploadUpdateFiles(input.files); input.value=''; });
    ['dragenter','dragover'].forEach(t=>drop.addEventListener(t,e=>{ e.preventDefault(); drop.classList.add('over'); }));
    drop.addEventListener('dragleave',e=>{ if(!drop.contains(e.relatedTarget)) drop.classList.remove('over'); });
    drop.addEventListener('drop',e=>{ e.preventDefault(); drop.classList.remove('over'); if(e.dataTransfer&&e.dataTransfer.files) uploadUpdateFiles(e.dataTransfer.files); });
  }
  const tl=$('upTimeline');
  if(tl && !tl.dataset.bound){
    tl.dataset.bound='1';
    tl.addEventListener('click',e=>{
      const f=e.target.closest('.up-file');
      if(f){ openUpdateMedia(f.dataset.file,f.dataset.kind,f.dataset.name); return; }
      const b=e.target.closest('[data-act]');
      if(!b) return;
      if(b.dataset.act==='edit') editUpdate(b.dataset.id);
      else if(b.dataset.act==='delete') deleteUpdate(b.dataset.id);
    });
  }
}


let docDropBound=false;
function bindDocDrop(){
  if(docDropBound) return; docDropBound=true;
  const v=$('docsView'), hint=$('docDrop');
  const hasFiles=e=>e.dataTransfer && [...(e.dataTransfer.types||[])].includes('Files');
  v.addEventListener('dragenter',e=>{ if(hasFiles(e)){ e.preventDefault(); hint.classList.add('over'); } });
  v.addEventListener('dragover',e=>{ if(hasFiles(e)){ e.preventDefault(); hint.classList.add('over'); } });
  v.addEventListener('dragleave',e=>{ if(!e.relatedTarget||!v.contains(e.relatedTarget)) hint.classList.remove('over'); });
  v.addEventListener('drop',e=>{ e.preventDefault(); hint.classList.remove('over'); uploadDocs(e.dataTransfer.files); });
}

/* 多台电脑共用一套记录：每 8 秒静默拉一次，只在内容变化时重绘 */
let autoSyncTimer=null, syncSig='';
function syncSignature(st){
  const items=(st.items||[]).slice(0,24).map(i=>i.prompt_id+':'+(i.status||''));
  return items.join('|');
}
function startAutoSync(){
  if(autoSyncTimer) return;
  autoSyncTimer=setInterval(async()=>{
    if(document.hidden) return;
    if($('loginView') && $('loginView').classList.contains('show')) return;
    if($('docsView') && $('docsView').classList.contains('show')) return;
    if($('docModal') && $('docModal').classList.contains('show')) return;
    try{
      const r=await fetch('/api/state');
      if(!r.ok) return;
      const st=await r.json();
      const sig=syncSignature(st);
      if(sig!==syncSig){
        syncSig=sig;
        STATE=st;
        renderHome();
        render();
        if($('genView').classList.contains('show') && !genTimer) renderThread(false);
      }
    }catch(e){}
  },8000);
}

async function loadDocs(){
  try{
    const r=await fetch('/api/docs');
    if(r.status===401){ showLogin(null); return; }
    const j=await r.json();
    docList=j.items||[];
  }catch(e){ docList=[]; }
  renderDocs();
}

function renderDocs(){
  const g=$('docGrid'); if(!g) return;
  if($('docCount')) $('docCount').textContent=`${docList.length} 份文档`;
  $('docEmpty').style.display=docList.length?'none':'block';
  g.innerHTML=docList.map(d=>`<div class="dcard" onclick="openDoc('${d.id}')">
      <div class="dt">
        <div class="dic">${docIcon(d.ext)}</div>
        <div class="dn" title="${escapeHtml(d.name)}">${escapeHtml(d.name)}</div>
      </div>
      <div class="dmeta">
        <span>${escapeHtml((d.ext||'').replace('.',''))||'文件'}</span>
        <span>${d.rows?d.rows+' 行':'未解析'}</span>
        <span>${docSize(d.size)}</span>
        <span>${fmtTime(d.created)}</span>
      </div>
      <div class="dprev">${escapeHtml(d.error? ('⚠ '+d.error) : ((d.sheets||[]).map(s=>s.name+' '+s.rows+' 行').join(' · ')||'点开查看正文'))}</div>
      <div class="dacts">
        <button class="btn" onclick="event.stopPropagation();openDoc('${d.id}')">打开</button>
        <button class="btn" onclick="event.stopPropagation();docDownload('${d.id}')">下载</button>
        <button class="btn" onclick="event.stopPropagation();docDel('${d.id}')">删除</button>
      </div>
    </div>`).join('');
}

async function uploadDocs(files){
  const list=[...files]; if(!list.length) return;
  if(!$('docDrop')) return;
  toast('正在解析 '+list.length+' 份文档…');
  let ok=0;
  for(const f of list){
    try{
      const r=await fetch('/api/doc/upload?name='+encodeURIComponent(f.name),
        {method:'POST',body:f,headers:{'Content-Type':'application/octet-stream'}});
      const j=await r.json();
      if(j.error) throw new Error(j.error);
      ok++;
      toast(`${f.name}：解析 ${j.item.rows||0} 行`);
    }catch(e){ toast(`${f.name} 上传失败：${e.message}`,true); }
  }
  if(ok) await loadDocs();
}

async function docDel(id){
  const d=docList.find(x=>x.id===id);
  if(!d) return;
  if(!confirm(`删除「${d.name}」？`)) return;
  try{
    await fetch('/api/doc/delete',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({id})});
    toast('已删除');
    if(docCur&&docCur.id===id) closeDoc();
    await loadDocs();
  }catch(e){ toast('删除失败：'+e.message,true); }
}

async function openDoc(id){
  try{
    const r=await fetch('/api/doc?id='+encodeURIComponent(id));
    if(!r.ok) throw new Error('HTTP '+r.status);
    docCur=await r.json();
  }catch(e){ return toast('打开失败：'+e.message,true); }
  docSheetIdx=0; docQuery='';
  $('docTitle').textContent=docCur.name;
  $('docMeta').textContent=(docCur.sheets||[]).map(s=>s.name+' '+s.rows.length+' 行').join(' · ');
  $('docModal').classList.add('show');
  renderDocBody();
}
function closeDoc(){ $('docModal').classList.remove('show'); docCur=null; }

function docRows(){
  const sh=(docCur&&docCur.sheets&&docCur.sheets[docSheetIdx])||{rows:[]};
  if(!docQuery) return sh.rows;
  const kw=docQuery.toLowerCase();
  return sh.rows.filter(r=>r.join(' ').toLowerCase().includes(kw));
}
function rowPrompt(r){
  // 一行里最长的那格通常就是提示词/正文
  let best='';
  for(const c of r) if((c||'').length>(best||'').length) best=c;
  return best||'';
}
function renderDocBody(){
  const b=$('docBody'); if(!b||!docCur) return;
  const sheets=docCur.sheets||[];
  const tabs=sheets.length>1?`<div class="doc-tabs">${sheets.map((s,i)=>
      `<button class="chip ${i===docSheetIdx?'on':''}" onclick="docSheetIdx=${i};docQuery='';renderDocBody()">${escapeHtml(s.name)} (${s.rows.length})</button>`).join('')}</div>`:'';
  const rows=docRows();
  docRowsView=rows;
  const list=rows.slice(0,300).map((r,idx)=>{
    const cells=r.map(c=>escapeHtml(c||'')).join(' <span style="color:#3c3c46">｜</span> ');
    return `<div class="doc-row" id="drow${idx}">
      <div class="rtxt">${cells||'<span style="color:#4c4c56">（空行）</span>'}</div>
      <div class="racts">
        <button class="btn" onclick="docUseAt(${idx})">填入</button>
        <button class="btn" onclick="docCopyAt(${idx})">复制</button>
        <button class="btn" onclick="document.getElementById('drow${idx}').classList.toggle('open')">展开</button>
      </div>
    </div>`;
  }).join('');
  b.innerHTML = tabs
    + `<div class="doc-search"><input id="docFind" placeholder="在 ${rows.length} 行里搜关键词…" value="${escapeHtml(docQuery)}"><span style="font-size:11px;color:var(--dim)">最多显示 300 行</span></div>`
    + (list || `<div class="empty" style="display:block"><b>没有匹配的行</b>换个关键词试试</div>`);
  const inp=$('docFind');
  if(inp){
    inp.addEventListener('input',e=>{
      docQuery=e.target.value.trim();
      renderDocBody();
      const again=$('docFind'); if(again){ again.focus(); again.setSelectionRange(again.value.length,again.value.length); }
    });
  }
}
function docUseAt(idx){
  const r=docRowsView[idx]; if(!r) return;
  const text=rowPrompt(r);
  if(!text) return toast('这一行没有可用的文字',true);
  $('homePrompt').value=text;
  closeDoc();
  $('docsView').classList.remove('show');
  openHome();
  $('homePrompt').focus();
  toast('已填进对话框，改完直接生成');
}
function docCopyAt(idx){
  const r=docRowsView[idx]; if(!r) return;
  docCopyOf(rowPrompt(r));
}
function docCopyOf(text){
  if(!text) return;
  if(navigator.clipboard) navigator.clipboard.writeText(text).then(()=>toast('已复制'),()=>toast('复制失败',true));
  else toast('当前浏览器不支持自动复制',true);
}
function docDownload(id){
  if(!id && docCur) id=docCur.id;
  if(!id) return;
  const a=document.createElement('a');
  a.href=withToken(apiUrl('/api/doc/raw?id='+encodeURIComponent(id)));
  a.click();
}

/* ---------- 视图切换缓动 + 光标动效 ---------- */
function animView(el){
  if(!el) return;
  el.classList.remove('view-anim');
  void el.offsetWidth;
  el.classList.add('view-anim');
  el.addEventListener('animationend',()=>el.classList.remove('view-anim'),{once:true});
}

/* 自定义光标（蓝色圆环 + 白点）已下线，恢复系统默认光标 */
function initCursorFX(){ window.__curFx=1; }

/* ---------- 工作流控制页（内嵌原版 ComfyUI） ---------- */
function comfyBase(){ return (STATE && STATE.server) ? STATE.server.replace(/\/$/,'') : 'http://127.0.0.1:8188'; }
function comfyProxy(p){ return (CW_API||'')+p; }
function showFlow(){
  setSplit(false);
  $('docsView').classList.remove('show');
  $('genView').classList.remove('show');
  if(genTimer){ clearInterval(genTimer); genTimer=null; }
  $('homeView').classList.remove('show');
  $('shareView').classList.remove('show');
  $('flowView').classList.add('show');
  setNav('navFlow');
  const f=$('flowFrame');
  if(f && (!f.getAttribute('src') || f.getAttribute('src')==='about:blank')) f.src=comfyProxy('/comfy/');
  animView($('flowView'));
}
function reloadFlow(){
  const f=$('flowFrame'); if(!f) return;
  f.src='about:blank';
  setTimeout(()=>{ f.src=comfyProxy('/comfy/')+'?r='+Date.now(); }, 80);
}
function openFlowTab(){
  if(CW_API) return window.open(comfyProxy('/comfy/'), '_blank');
  window.open(comfyBase()+'/', '_blank');
}
function openHome(){
  if(typeof setSplit==='function') setSplit(false);
  $('docsView').classList.remove('show');
  $('flowView') && $('flowView').classList.remove('show');
  $('genView').classList.remove('show');
  if(genTimer){clearInterval(genTimer);genTimer=null;}
  $('homeView').classList.add('show');
  $('shareView').classList.remove('show');
  if(shareTimer){clearInterval(shareTimer);shareTimer=null;}
  if($('composer')) $('composer').style.display='';
  setNav('navHome');
  renderHome();
  animView($('homeView'));
}
function showLibrary(){
  if(typeof setSplit==='function') setSplit(false);
  $('docsView').classList.remove('show');
  $('flowView') && $('flowView').classList.remove('show');
  $('genView').classList.remove('show');
  if(genTimer){clearInterval(genTimer);genTimer=null;}
  $('homeView').classList.remove('show');
  $('shareView').classList.remove('show');
  if(shareTimer){clearInterval(shareTimer);shareTimer=null;}
  if($('composer')) $('composer').style.display='';
  setNav('navLib');
  render();
  animView(document.querySelector('main.main'));
}
function setHomeKind(el){
  document.querySelectorAll('[data-k]').forEach(c=>c.classList.remove('on'));
  el.classList.add('on');
  homeKind = el.dataset.k;
  renderHome();
}
function kindOf(wf){
  const c=(typeof capsOf==='function')?(capsOf(wf||'')):null;
  return (c&&c.kind)||'';
}
// ---------- 首页 logo 光标交互：光标位置高亮（聚光）+ 点击脉冲 ----------
function initBrandFX(){
  const wrap=document.querySelector('.brand-big'), base=$('homeBrand'), hero=document.querySelector('.home-hero');
  if(!wrap||!base||!hero||wrap.dataset.fx) return;
  wrap.dataset.fx='1';
  let lit=wrap.querySelector('.brand-lit');
  if(!lit){
    lit=document.createElement('img');
    lit.className='brand-lit'; lit.alt='';
    wrap.appendChild(lit);
    lit.addEventListener('error',()=>{ lit.style.visibility='hidden'; });
  }
  const sync=()=>{ if(base.src && lit.src!==base.src) lit.src=base.src; };
  base.addEventListener('load',sync);
  sync();
  [0,200,600].forEach(ms=>setTimeout(sync,ms));

  hero.addEventListener('mousemove',e=>{
    const r=wrap.getBoundingClientRect();
    wrap.style.setProperty('--mx',(e.clientX-r.left)+'px');
    wrap.style.setProperty('--my',(e.clientY-r.top)+'px');
    wrap.classList.add('near');
  });
  hero.addEventListener('mouseleave',()=>{ wrap.classList.remove('near'); });

  wrap.addEventListener('click',()=>{
    wrap.classList.remove('pulse'); void wrap.offsetWidth; wrap.classList.add('pulse');
    setTimeout(()=>wrap.classList.remove('pulse'),600);
    const p=$('homePrompt'); if(p) p.focus();
  });
}

function renderHomeWfChips(){
  const chips=$('homeWfChips'); if(!chips) return;
  const list=modeWfs();
  const sig=(OUT_MODE==='video'?'V:':'I:')+list.map(w=>w.name+(w.ok?'1':'0')).join('|');
  if(chips.dataset.sig===sig){
    [...chips.children].forEach(c=>c.classList.toggle('on', c.dataset && c.dataset.n===WF_NAME));
    return;
  }
  chips.dataset.sig=sig;
  if(!list.length){
    chips.innerHTML=`<span style="font-size:12px;color:#7c7c85">这个模式下还没有可用流程</span>`;
    return;
  }
  chips.innerHTML = list.map(w=>{
    const need = w.can_image && w.has_prompt===false;   // 加图即生成的流程（无提示词通道）
    const label = (w.label||w.name).replace('.json','').replace(/^[【▶▷\s]+/,'');
    const ic = (w.kind==='视频') ? '🎬 ' : '';
    return `<button class="wf-chip ${w.name===WF_NAME?'on':''}${w.ok?'':' dis'}${need?' needimg':''}"
    data-n="${escapeHtml(w.name)}" title="${escapeHtml((w.label||w.name)+(need?'（加一张图即可生成，不需要提示词）':''))}"
    ${w.ok?`onclick="setWfFrom(this.dataset.n)"`:'disabled'}>${ic}${escapeHtml(label)}${need?' ·加图即生成':''}</button>`;
  }).join('');
}

function renderHome(){
  const items0=STATE.items||[], wfs=STATE.workflows||[];
  const okN=wfs.filter(w=>w.ok).length;
  const brand=$('homeBrand');
  if(brand && !brand.src){
    const s=document.querySelector('.logo img');
    if(s) brand.src=s.src;
    const lit=document.querySelector('.brand-big .brand-lit');
    if(s && lit && lit.src!==s.src) lit.src=s.src;
  }
  if($('homeBrandSub')){
    $('homeBrandSub').textContent = `COMFYUI 工作台 · ${items0.length} 件作品 · ${okN}/${wfs.length} 个工作流可用`;
  }
  renderHomeWfChips();
  syncHomeWfUI();

  let items=items0.filter(it=>itemState(it)==='done');
  if(homeKind!=='全部') items=items.filter(it=>kindOf(it.workflow)===homeKind);
  const total=items.length;
  items=items.slice(0,12);
  if($('homeCount')) $('homeCount').textContent = `最近 ${items.length} 件 / 共 ${total} 件`;
  $('homeGrid').innerHTML = items.map(cardHtml).join('');
  $('homeEmpty').style.display = items.length?'none':'block';
}

function syncHomeWfUI(){
  const sel=$('homeWf');
  if(sel && sel.value!==WF_NAME && [...sel.options].some(o=>o.value===WF_NAME)) sel.value=WF_NAME;
  const chips=$('homeWfChips');
  if(chips) [...chips.children].forEach(c=>c.classList.toggle('on', c.dataset.n===WF_NAME));
  // 无提示词通道的流程（如 BiRefNet 抠图）：加一张图就能生成，提示语与按钮跟着变
  const io = isImageOnlyWf(WF_NAME);
  const p=$('homePrompt');
  if(p) p.placeholder = io
    ? '这个流程不需要提示词 · 把图片加到「参考图」里，点生成就出图'
    : '描述你想生成的画面，例如：蓝紫色赛博风夜景，霓虹灯，超广角构图';
  const g=$('homeGen');
  if(g && !g.disabled){
    g.textContent = OUT_MODE==='video' ? '🎬 生成视频' : (io ? '✦ 加图生成' : '✦ 生成');
    g.classList.toggle('imgonly', io && OUT_MODE!=='video');
    g.classList.toggle('ready', io && refImages.length>0);
  }
  updateQuickEst();
  updateHomeRef();
  if(typeof syncGenUI==='function') syncGenUI();
}

/* 像素档位：MP_STEPS 8 档（1.0–16.0），首页 / 生成页 / 抽屉三处滑块共用同一档位索引，输出像素按 multiple=32 反算 */
function arOf(aspect){
  const s=ratioShort(aspect||curRatio)||'16:9';
  const [a,b]=s.split(':').map(Number);
  return (a&&b)? a/b : 16/9;
}
function mpToPx(aspect, mp){
  const r=arOf(aspect), step=32;
  // 宽度向上取到 32 的整数倍（不低于目标面积），高度取最近的 32 倍数
  let w=Math.max(step, Math.ceil(Math.sqrt(mp*1e6*r)/step)*step);
  let h=Math.max(step, Math.round((w/r)/step)*step);
  for(let i=0;i<8 && w*h < mp*1e6;i++){
    w+=step; h=Math.max(step, Math.round((w/r)/step)*step);
  }
  return [w,h];
}
function mpNum(mp){
  const v=Math.round((+mp||1)*100)/100;
  return (v%1===0) ? v.toFixed(1) : String(v);
}
function mpValueText(mp){
  return `${mpNum(mp)} MP`;
}
function mpLabelText(mp){
  const [w,h]=mpToPx(curRatio, +mp||1);
  return `${mpNum(mp)} MP · ${w} × ${h}`;
}
function nearestMpIdx(v){
  const idx=Math.round(+v||0);
  return Math.max(0, Math.min(MP_STEPS.length-1, idx));
}
function currentMp(){ return MP_STEPS[nearestMpIdx(($('mp')&&$('mp').value))]; }
function syncMpEverywhere(){
  const idx = nearestMpIdx(($('mp')&&$('mp').value));
  const mpVal = MP_STEPS[idx];
  if($('mp') && +$('mp').value!==idx) $('mp').value=idx;
  ['homeMp','gcMp'].forEach(id=>{ const el=$(id); if(el && +el.value!==idx) el.value=idx; });
  ['homeMpText','gcMpText'].forEach(id=>{ const el=$(id); if(el) el.textContent=mpValueText(mpVal); });
  if($('mpLabel')) $('mpLabel').textContent=mpLabelText(mpVal);
  // 16MP 提醒：只在支持尺寸调节的流程上显示
  const big = idx===MP_STEPS.length-1 && (!WF_NAME || sizeSupported());
  ['homeMpHint','gcMpHint'].forEach(id=>{ const el=$(id); if(el) el.style.display = big?'block':'none'; });
  updateQuickEst();
  if(typeof syncSizeUI==='function') syncSizeUI();
}
function onHomeMp(idx){
  const i = nearestMpIdx(idx);
  $('mp').value = i;
  syncMpEverywhere();
  if(i===MP_STEPS.length-1) toast('已切到 16.0 MP 大图，生成耗时可能较长');
}
function cycleMp(){
  const next=(nearestMpIdx(($('mp')&&$('mp').value))+1)%MP_STEPS.length;
  $('mp').value=next; syncMpEverywhere();
  toast(`像素 ${mpLabelText(MP_STEPS[next])}`);
}
function setRatioFrom(v){
  if(!v) return;
  curRatio=v;
  fillRatioSelects();
  syncMpEverywhere();
  updateQuickEst();
}
function cycleRatio(){
  const idx=RATIOS.findIndex(r=>r[0]===curRatio);
  setRatioFrom(RATIOS[(idx+1)%RATIOS.length][0]);
  toast('画幅 '+ratioShort(curRatio));
}

/* 当前流程是否支持调节画幅 / 像素；不支持就在控件下面给提示，并把控件置灰 */
function sizeSupported(){ const c=capsOf(WF_NAME); return (c&&c.size_mode&&c.size_mode!=='none'); }
function syncSizeUI(){
  if(!WF_NAME){ return; }
  const ok = sizeSupported();
  const msg = ok ? '' : `「${shortWf(WF_NAME)}」这张工作流的尺寸是固定的，画幅比例和像素大小都不支持调节`;
  ['homeRatioWrap','gcRatioWrap'].forEach(id=>{ const el=$(id); if(el) el.classList.toggle('off', !ok); });
  ['homeMp','gcMp'].forEach(id=>{ const el=$(id); if(el) el.disabled=!ok; });
  if($('mp')) $('mp').disabled=!ok;
  ['homeMpText','gcMpText'].forEach(id=>{ const el=$(id); if(el) el.style.opacity = ok?'':'0.45'; });
  ['homeSizeHint','gcSizeHint'].forEach(id=>{
    const el=$(id); if(!el) return;
    el.textContent = msg;
    el.style.display = ok ? 'none' : 'block';
  });
}
function homePickRef(){
  const c=capsOf(WF_NAME);
  if(!c.can_image) toast('这个流程没有图像输入位，参考图会作为「加载图像」节点挂进工作流；先在 ComfyUI 里把节点连到对应输入才起作用',true);
  $('homeFileInput').click();
}

/* ---------- 参考图（多张） ---------- */
// 第 i 张参考图对应工作流里的哪个图像位（首尾帧流程会显示 首帧 / 尾帧）
function slotLabel(i){
  const c=capsOf(WF_NAME), titles=c.image_titles||[];
  const t=(titles[i]||'').toString();
  if(/首|first|start/i.test(t)) return '首帧';
  if(/尾|last|end/i.test(t)) return '尾帧';
  if(/蒙版|mask/i.test(t)) return '蒙版';
  return titles.length>1 ? ('图 '+(i+1)) : '';
}
function refPillState(){
  const c=capsOf(WF_NAME);
  const slots=c.image_slots||0;
  const need = needsImage(WF_NAME) && refImages.length===0;
  const extra = Math.max(0, refImages.length - slots);
  const hint = !slots
    ? '该流程没有图像位，参考图会作为独立「加载图像」节点挂进工作流（需在 ComfyUI 里连线）'
    : (extra ? `已填满 ${slots} 个图像位，多出的 ${extra} 张会作为额外加载图像节点挂入` : `这个流程有 ${slots} 个图像位`);
  ['homeRefPill','gcRefPill'].forEach(id=>{
    const p=$(id); if(!p) return;
    p.classList.toggle('need', need);
    p.classList.toggle('on', refImages.length>0);
    p.classList.remove('off');
    p.title = need ? ('这个工作流必须给参考图 · ' + hint) : hint;
  });
  const txt = refImages.length
    ? `参考图 ${refImages.length}/${REF_MAX}${slots?` · 位 ${Math.min(refImages.length,slots)}/${slots}`:''}`
    : (needsImage(WF_NAME) ? '需要参考图' : (slots?`参考图 · ${slots} 位`:'参考图'));
  ['homeRefText','gcRefText'].forEach(id=>{ const el=$(id); if(el) el.textContent=txt; });
  ['homeRefIc','gcRefIc'].forEach(id=>{ const el=$(id); if(el) el.textContent='🖼'; });
}
function renderRefStrip(){
  const html = refImages.map((name,i)=>{
    const lb=slotLabel(i);
    return `<div class="ref-item" title="${escapeHtml(lb?lb+' · '+name:name)}">
      <img src="${refUrls[i]||''}" alt="">
      <span class="idx">${lb||(i+1)}</span>
      <button class="del" onclick="removeRef(${i})" title="移除">×</button>
    </div>`;
  }).join('') +
    (refImages.length<REF_MAX
      ? `<button class="ref-add" onclick="homePickRef()" title="再加一张">+</button>`
      : '');
  ['homeRefStrip','gcRefStrip'].forEach(id=>{
    const box=$(id); if(!box) return;
    box.innerHTML=html;
    box.classList.toggle('on', refImages.length>0);
  });
}
function updateHomeRef(){ refPillState(); renderRefStrip(); }
function removeRef(i){
  const url=refUrls[i];
  if(url && url.startsWith('blob:')) { try{ URL.revokeObjectURL(url); }catch(e){} }
  refImages.splice(i,1); refUrls.splice(i,1);
  updateHomeRef();
  toast('已移除这张参考图');
}
function clearRefs(){
  refUrls.forEach(u=>{ if(u&&u.startsWith('blob:')){ try{ URL.revokeObjectURL(u); }catch(e){} } });
  refImages=[]; refUrls=[]; updateHomeRef();
}

/* 批量上传参考图（最多 5 张），逐张写进 ComfyUI input */
async function addRefFiles(files){
  const c=capsOf(WF_NAME);
  const list=[...files].filter(f=>f.type.startsWith('image/'));
  if(!list.length) return;
  const room=REF_MAX-refImages.length;
  if(room<=0) return toast(`最多 ${REF_MAX} 张参考图`,true);
  const use=list.slice(0,room);
  if(list.length>room) toast(`最多 ${REF_MAX} 张，多余的已忽略`,true);
  if(!c.can_image) toast('这个流程没有图像位，图片会作为「加载图像」节点挂进工作流',true);
  for(const f of use){
    try{
      const fd=new FormData(); fd.append('image',f); fd.append('type','input'); fd.append('overwrite','true');
      const j=await (await fetch('/api/upload',{method:'POST',body:fd})).json();
      if(j.error) throw new Error(j.error);
      refImages.push(j.name);
      refUrls.push(URL.createObjectURL(f));
      updateHomeRef();
    }catch(err){ toast('上传失败：'+err.message,true); }
  }
  if(refImages.length){
    if(isImageOnlyWf(WF_NAME)){
      const g=$('homeGen');
      if(g){ g.classList.add('ready'); g.classList.remove('nudge'); void g.offsetWidth; g.classList.add('nudge'); setTimeout(()=>g.classList.remove('nudge'),600); }
      toast('图片已就位 · 点「加图生成」就出图（不用写提示词）');
    }else{
      toast(`已添加 ${refImages.length} 张参考图`);
    }
  }
}
$('homeFileInput').addEventListener('change', async e=>{
  await addRefFiles(e.target.files);
  e.target.value='';
});

async function homeGenerate(){
  const t=(($('homePrompt')&&$('homePrompt').value)||'').trim();
  const c=capsOf(WF_NAME);
  if(!t && c.has_prompt!==false) return toast('先描述你想生成的画面',true);
  if(!t && !refImages.length) return toast('先写提示词，或至少加一张参考图',true);
  if(needsImage(WF_NAME) && !refImages.length){
    refPillState();
    homePickRef();   // 这类流程「加图即生成」：直接拉起选图，选完点生成就出图
    return toast('「'+(c.label||WF_NAME)+'」加一张图就能生成，已打开选图',true);
  }
  if(c.kind==='视频' && (c.image_slots||0)>refImages.length){
    refPillState();
    return toast(`「${c.label||WF_NAME}」要 ${c.image_slots} 张参考图${c.image_slots>1?'（首帧 / 尾帧）':''}，现在只有 ${refImages.length} 张`,true);
  }
  const btn=$('homeGen'); if(btn.disabled) return;
  btn.disabled=true; const old=btn.textContent; btn.textContent='提交中…';
  const payload={...payloadBase(), prompt:t};
  // 一开始生成，首页立即切换为生成过程页
  genPending={prompt:t, workflow:WF_NAME, aspect:curRatio, megapixels:currentMp(), duration:payload.duration, image:refImages[0]||null, images:refImages.slice(), video:(OUT_MODE==='video')};
  genPid=null;
  $('homePrompt').value='';
  openGenView();
  try{
    const r=await fetch('/api/generate',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(payload)});
    const j=await r.json();
    if(j.error) throw new Error(j.error);
    genPending=null; genPid=j.prompt_id;
    await load(); renderThread(true); startGenPoll();
    if(j.image_extra) toast(`已提交 · ${j.image_bound} 张进了图像位，另 ${j.image_extra} 张作为额外「加载图像」节点挂入`);
    else if(j.image_bound) toast(`已提交 · ${j.image_bound} 张参考图已填入工作流`);
    else toast((OUT_MODE==='video'?'视频任务已提交，排队中':'已提交，任务进入队列'));
  }catch(e){
    genPending=null; backFromGen();
    toast('提交失败：'+fmtErr(e),true);
  }finally{ btn.disabled=false; btn.textContent=old; }
}
$('homePrompt').addEventListener('keydown',e=>{
  if(e.key==='Enter'&&!e.shiftKey){ e.preventDefault(); homeGenerate(); }
});

// ---------- 生成过程页（创作会话）：历史图片+提示词 + 底部继续生成 ----------
let genPid=null, genTimer=null, genPending=null;

function fmtDur(s){
  s=Math.max(0,Math.round(s||0));
  if(s<60) return s+'s';
  const m=Math.floor(s/60), r=s%60;
  return r?`${m}m${r}s`:`${m}m`;
}

function genMediaHtml(it, st, f){
  if(st==='done' && f){
    const vid=isVideoFile(f);
    const body = mediaThumb(f, '', vid?'controls loop playsinline preload="metadata" muted':'');
    return `<div class="mediawrap" onclick="openViewer('${it.prompt_id}')">${body}${vid?'<div class="vbadge">🎬 视频</div>':''}</div>`;
  }
  const label = st==='error' ? '生成失败' : (st==='running' ? '生成中 ▶▶▶' : '排队中 ▶▶▶');
  const fail = st==='error' ? `<div class="gi-failbox">${escapeHtml(it.message||'工作流执行出错')}</div>` : '';
  return `<div class="gen-blobs"></div><div class="gi-badge">${label}</div>${fail}`;
}

function genItemHtml(it){
  const st=itemState(it), f=(it.files||[])[0];
  const ar=(ratioShort(it.aspect)||'16:9').replace(':','/');
  const mp=it.megapixels?(+it.megapixels).toFixed(1)+' MP':'';
  const stTxt = st==='done'?'完成':(st==='error'?'失败':(st==='running'?'生成中':'排队中'));
  return `<div class="gi ${st}" data-pid="${escapeHtml(it.prompt_id)}">
    <div class="gi-prompt">${escapeHtml(it.prompt||'(无提示词)')}</div>
    <div class="gi-media" style="aspect-ratio:${ar}">${genMediaHtml(it,st,f)}</div>
    <div class="gi-meta">
      <span class="st ${st==='error'?'err':(st==='done'?'done':'')}">${stTxt}</span>
      <span class="tm">${fmtTime(it.created||0)}</span>
      <span>${it.kind==='视频'?'🎬 ':''}${escapeHtml((it.workflow||'').replace('.json',''))}${mp?' · '+mp:''}${it.aspect?' · '+ratioShort(it.aspect):''}${it.duration?' · '+(+it.duration).toFixed(0)+'s':''}${it.origin?' · '+escapeHtml(it.origin):''}</span>
    </div>
    <div class="gi-bar"><i></i></div>
  </div>`;
}

function genPendingHtml(){
  const p=genPending, ar=(ratioShort(p.aspect)||'16:9').replace(':','/');
  return `<div class="gi queued pending" data-pid="__pending">
    <div class="gi-prompt">${escapeHtml(p.prompt)}</div>
    <div class="gi-media" style="aspect-ratio:${ar}"><div class="gen-blobs"></div><div class="gi-badge">提交中…</div></div>
    <div class="gi-meta"><span class="st">提交中</span><span>${escapeHtml((p.workflow||'').replace('.json',''))}${p.megapixels?' · '+(+p.megapixels).toFixed(1)+' MP':''}${p.duration?' · '+(+p.duration).toFixed(0)+'s':''}</span></div>
    <div class="gi-bar"><i></i></div>
  </div>`;
}

function renderThread(fresh){
  const el=$('genThread'); if(!el) return;
  const items=(STATE.items||[]).filter(i=>i&&i.prompt_id).slice(0,30).reverse();
  let html=items.map(genItemHtml).join('');
  if(genPending) html+=genPendingHtml();
  el.innerHTML = html || `<div class="gen-empty">还没有生成记录，在下面输入提示词开始</div>`;
  if($('genCount')) $('genCount').textContent=`共 ${(STATE.items||[]).length} 次生成`;
  syncGenUI();
  if(fresh) el.scrollTop=el.scrollHeight;
}

function syncGenUI(){
  const sel=$('gcWf');
  if(sel && [...sel.options].some(o=>o.value===WF_NAME) && sel.value!==WF_NAME) sel.value=WF_NAME;
  const io=isImageOnlyWf(WF_NAME);
  const gp=$('gcPrompt');
  if(gp) gp.placeholder = io
    ? '这个流程不需要提示词 · 加一张图就能生成（可继续补充说明，可不填）'
    : '继续描述你想生成的画面，Enter 直接生成';
  const gg=$('gcGen');
  if(gg && !gg.disabled){
    gg.textContent = io ? '✦ 加图生成' : '✦ 生成';
    gg.classList.toggle('imgonly', io && OUT_MODE!=='video');
    gg.classList.toggle('ready', io && refImages.length>0);
  }
  fillRatioSelects();
  syncMpEverywhere();
  updateHomeRef();
  if(typeof syncDurUI==='function') syncDurUI();
  if(typeof syncSizeUI==='function') syncSizeUI();
}

function openGenView(pid){
  if(pid) genPid=pid;
  $('docsView').classList.remove('show');
  $('genView').classList.add('show');
  $('flowView') && $('flowView').classList.remove('show');
  $('homeView').classList.remove('show');
  $('shareView').classList.remove('show');
  if(shareTimer){ clearInterval(shareTimer); shareTimer=null; }
  // 分栏状态跟着抽屉走：抽屉还开着就保留左右布局
  const split = $('drawer') && $('drawer').classList.contains('split');
  $('genView').classList.toggle('split', !!split);
  setNav('navGen');
  renderThread(true);
  animView($('genView'));
  // 不只盯着刚提交的那张：流里还有没跑完的卡，也要继续轮询
  const busy = [...document.querySelectorAll('#genThread .gi')]
    .some(c=>c.classList.contains('queued')||c.classList.contains('running'));
  if(genPid || busy) startGenPoll();
}

function startGenPoll(){
  if(genTimer) clearInterval(genTimer);
  genPoll();
  genTimer=setInterval(genPoll,1500);
}

async function genPoll(){
  // 会话页可能同时有多张在跑：逐张刷新所有未完成的卡片
  const cards=[...document.querySelectorAll('#genThread .gi')].filter(c=>{
    const p=c.dataset.pid;
    return p && p!=='__pending' && (c.classList.contains('queued')||c.classList.contains('running'));
  });
  if(!cards.length){ if(genTimer){ clearInterval(genTimer); genTimer=null; } return; }
  for(const c of cards) await pollCard(c.dataset.pid);
}

async function pollCard(pid){
  let j;
  try{ j=await (await fetch('/api/genstatus?pid='+encodeURIComponent(pid))).json(); }
  catch(e){ return; }
  if(j.error) return;
  const card=[...document.querySelectorAll('#genThread .gi')].find(c=>c.dataset.pid===pid);
  if(!card) return;
  const el=j.elapsed||0, est=j.est||30;
  const stEl=card.querySelector('.st'), bar=card.querySelector('.gi-bar i'), badge=card.querySelector('.gi-badge');
  if(j.status==='done'){
    const f=(j.files||[])[0];
    if(!f){ if(stEl) stEl.textContent='即将完成 · 取图中'; return; }
    card.className='gi done';
    const media=card.querySelector('.gi-media');
    if(media) media.innerHTML=`<img src="${imgUrl(f,true)}" alt="" loading="lazy" decoding="async" onclick="openViewer('${pid}')">`;
    if(stEl){ stEl.textContent='完成'; stEl.classList.remove('err'); stEl.classList.add('done'); }
    const tm=card.querySelector('.tm'); if(tm) tm.textContent=fmtTime(Math.floor(Date.now()/1000));
    const bar=card.querySelector('.gi-bar'); if(bar) bar.remove();
    load();
    return;
  }
  if(j.status==='error'){
    card.className='gi error';
    const media=card.querySelector('.gi-media');
    if(media) media.innerHTML=`<div class="gen-blobs"></div><div class="gi-badge">生成失败</div><div class="gi-failbox">${escapeHtml(j.message||'执行失败')}</div>`;
    if(stEl){ stEl.textContent='失败'; stEl.classList.add('err'); stEl.classList.remove('done'); }
    return;
  }
  if(typeof j.ahead==='number' && j.ahead>0){
    card.className='gi queued';
    if(stEl) stEl.textContent=`排队中 · 前面 ${j.ahead} 个 · 约 ${fmtDur(j.ahead*est)}`;
    if(badge) badge.textContent='排队中 ▶▶▶';
  }else{
    card.className='gi running';
    if(stEl) stEl.textContent = el>est*1.15 ? `生成中 · 已用 ${fmtDur(el)}` : `生成中 · 预计 ${fmtDur(est)}`;
    if(badge) badge.textContent='生成中 ▶▶▶';
    if(bar) bar.style.width=Math.min(96,Math.round(el/Math.max(6,est)*100))+'%';
  }
}

async function genGenerate(){
  const t=(($('gcPrompt')&&$('gcPrompt').value)||'').trim();
  const c=capsOf(WF_NAME);
  if(!t && c.has_prompt!==false) return toast('先描述你想生成的画面',true);
  if(!t && !refImages.length) return toast('先写提示词，或至少加一张参考图',true);
  if(needsImage(WF_NAME) && !refImages.length){
    refPillState();
    homePickRef();
    return toast('「'+(c.label||WF_NAME)+'」加一张图就能生成，已打开选图',true);
  }
  if(c.kind==='视频' && (c.image_slots||0)>refImages.length){
    refPillState();
    return toast(`「${c.label||WF_NAME}」要 ${c.image_slots} 张参考图${c.image_slots>1?'（首帧 / 尾帧）':''}，现在只有 ${refImages.length} 张`,true);
  }
  const btn=$('gcGen'); if(btn.disabled) return;
  btn.disabled=true; const old=btn.textContent; btn.textContent='提交中…';
  const payload={...payloadBase(), prompt:t};
  genPending={prompt:t, workflow:WF_NAME, aspect:curRatio, megapixels:currentMp(), duration:payload.duration, image:refImages[0]||null, images:refImages.slice()};
  genPid=null;
  renderThread(true);
  try{
    const r=await fetch('/api/generate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    const j=await r.json(); if(j.error) throw new Error(j.error);
    $('gcPrompt').value='';
    genPending=null; genPid=j.prompt_id;
    await load(); renderThread(true); startGenPoll();
    if(j.image_extra) toast(`已提交 · ${j.image_bound} 张进了图像位，另 ${j.image_extra} 张作为额外节点挂入`);
    else toast('已提交，任务进入队列');
  }catch(e){
    genPending=null; renderThread(false);
    toast('提交失败：'+fmtErr(e),true);
  }finally{ btn.disabled=false; btn.textContent=old; }
}
$('gcPrompt') && $('gcPrompt').addEventListener('keydown',e=>{
  if(e.key==='Enter'&&!e.shiftKey){ e.preventDefault(); genGenerate(); }
});

function backFromGen(){
  if(genTimer){ clearInterval(genTimer); genTimer=null; }
  genPid=null; genPending=null;
  $('genView').classList.remove('show');
  openHome();
}

async function health(){
  try{
    const j=await (await fetch('/api/health')).json();
    if(j.error) throw new Error(j.error);
    const busy=(j.running+j.pending)>0;
    const cls='dot '+(busy?'busy':'ok');
    $('dot').className=cls;
    const txt=`空闲 ${j.vram_free_gb}G · 队列 ${j.running}/${j.pending}`;
    $('stText').textContent=txt;
    if($('homeDot')) $('homeDot').className=cls;
    if($('homeSt')) $('homeSt').textContent=txt;
  }catch(e){
    $('dot').className='dot'; $('stText').textContent='未连接';
    if($('homeDot')) $('homeDot').className='dot';
    if($('homeSt')) $('homeSt').textContent='ComfyUI 未连接';
  }
}
async function showHealth(){
  try{const j=await (await fetch('/api/health')).json();
    toast(j.error?('连接失败：'+j.error):`${j.gpu}｜显存 ${j.vram_free_gb}/${j.vram_total_gb}G｜队列 ${j.running} 运行 / ${j.pending} 等待`);
  }catch(e){toast('连接失败',true)}
}
async function refreshWorkflows(btn){
  const old=btn?btn.innerHTML:null;
  if(btn){ btn.disabled=true; btn.innerHTML='<span class="nb-ic">↻</span><span>同步中…</span>'; }
  toast('正在同步工作流库…');
  try{ const j=await (await fetch('/api/refresh-workflows',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})).json();
    if(j.error) throw new Error(j.error);
    STATE.workflows=j.workflows||[]; renderWorkflowSelect(); onWorkflowChange(true); toast('已同步 '+STATE.workflows.length+' 个工作流');
  }catch(e){toast('同步失败：'+e.message,true)}
  finally{ if(btn){ btn.disabled=false; btn.innerHTML=old; } }
}

// ---------- 抽屉 ----------
// 左右分栏：左=生成过程流，右=旧的生成抽屉（无遮罩、并排）
function setSplit(on){
  const g=$('genView'), d=$('drawer'), m=$('mask');
  if(g) g.classList.toggle('split', !!on);
  if(d){
    d.classList.toggle('split', !!on);
    if(on){ d.classList.add('show'); if(m) m.classList.remove('show'); }
    else if(!(m && m.classList.contains('show'))) d.classList.remove('show');
  }
  if(!on && m) m.classList.remove('show');
}
function openGenSplit(){
  openGenView();
  setSplit(true);
  if(typeof genTab==='function') genTab('gen');
  if($('drawerTitle')) $('drawerTitle').textContent='新建生成';
  syncDurUI();
}
function openDrawer(){
  setSplit(false);
  $('mask').classList.add('show'); $('drawer').classList.add('show');
  syncDurUI();
}
function closeDrawer(){
  const split = $('drawer').classList.contains('split');
  if(split){
    // 分栏状态下关抽屉 = 收窄成整屏生成过程页，但不离开生成页
    setSplit(false);
    return;
  }
  $('mask').classList.remove('show'); $('drawer').classList.remove('show');
}
function setMode(){ mode='single'; $('drawerTitle').textContent='新建生成'; }
function syncMpLabel(){ syncMpEverywhere(); }

function pickFile(){ if($('fileInput').disabled) return toast('当前工作流不支持参考图',true); $('fileInput').click(); }
$('fileInput').onchange=async e=>{
  const f=e.target.files[0]; if(!f) return;
  dropImg.src=URL.createObjectURL(f); dropImg.style.display='block'; dropPh.style.display='none';
  dropName.textContent=f.name; dropHint.textContent='上传中…';
  const fd=new FormData(); fd.append('image',f); fd.append('type','input'); fd.append('overwrite','true');
  try{
    const j=await (await fetch('/api/upload',{method:'POST',body:fd})).json();
    if(j.error) throw new Error(j.error);
    if(!refImages.length){ refImages=[]; } refImages=[j.name]; refUrls=[dropImg.src]; dropHint.textContent='已上传到 ComfyUI input'; updateHomeRef();
  }catch(err){ dropHint.textContent='上传失败'; toast('上传失败：'+err.message,true); }
};

function payloadBase(){
  const c = capsOf(WF_NAME);
  return {
    workflow: WF_NAME,
    aspect: c.size_mode!=='none' ? curRatio : null,
    megapixels: c.size_mode!=='none' ? currentMp() : null,
    seed: $('seed').value.trim() || -1,   // 留空即 -1（ComfyUI 的随机语义）
    image: refImages[0]||null,
    images: refImages.slice(),
    lora: $('lora').value.trim() || null,
    duration: (OUT_MODE==='video' && c.can_duration && curDuration) ? curDuration : null
  };
}

// 该工作流是不是「必须给图才能跑」（抠图 / 纯图生图，没有提示词通道）
function needsImage(wf){
  const c=capsOf(wf||WF_NAME);
  return !!(c && c.can_image && c.has_prompt===false);
}
// 「加图即生成」的流程：有图像位、没有提示词通道（BiRefNet 抠图等），只要加图就能跑
function isImageOnlyWf(wf){ return needsImage(wf); }
// 把后端长串 JSON 报错压成一句人话
function fmtErr(e){
  let raw=(e && e.message) ? e.message : String(e||'');
  if(/Required input is missing:\s*(mask|images)/.test(raw))
    return '这个工作流必须先给参考图，请点输入框下方的「参考图」添加图片，或换个文生图工作流';
  const m=raw.match(/"message":\s*"([^"]+)"/) || raw.match(/"error":\s*"([^"]+)"/);
  if(m) raw=m[1];
  return raw.length>160 ? raw.slice(0,157)+'…' : raw;
}

async function doSubmit(){
  const btn=$('genBtn'); btn.disabled=true;
  const old=btn.textContent; btn.textContent='提交中…'; $('progress').classList.add('on');
  try{
    const prompt=$('prompt').value.trim();
    if(!prompt) throw new Error('先写提示词');
    const r=await fetch('/api/generate',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({...payloadBase(), prompt})});
    const j=await r.json(); if(j.error) throw new Error(j.error);
    toast('已提交，任务进入队列');
    const wasSplit=$('drawer').classList.contains('split');
    if(wasSplit){ $('prompt').value=''; } else { closeDrawer(); }
    await load();
    openGenView(j.prompt_id);
    if(wasSplit) setSplit(true);
  }catch(e){ toast('提交失败：'+fmtErr(e),true); }
  finally{ btn.disabled=false; btn.textContent=old; $('progress').classList.remove('on'); }
}

// ---------- 大图 ----------
function openViewer(pid, item){
  const it=item || findItem(pid); if(!it) return; current=it;
  const file=(it.files||[])[0], st=itemState(it), job=STATE.jobs[it.prompt_id]||{};
  const isVid = !!file && isVideoFile(file);
  if(file && isVid){
    vImg.style.display='none'; vImg.src='';
    vVid.style.display='block'; vVid.src=imgUrl(file);
  }else if(file){
    vVid.pause && vVid.pause(); vVid.style.display='none'; vVid.src='';
    vImg.src=imgUrl(file); vImg.style.display='block';
  }else{
    vVid.style.display='none'; vVid.src=''; vImg.style.display='none';
  }
  vPrompt.textContent=it.prompt||'';
  vMeta.innerHTML=[
    ['状态', st==='done'?'已完成':(st==='error'?'失败':(st==='running'?'生成中':'排队中'))],
    ['类型', isVid?'视频':'图片'],
    ['工作流', shortWf(it.workflow)],
    it.aspect?['比例', ratioShort(it.aspect)]:null,
    it.megapixels?['像素', (+it.megapixels).toFixed(1)+' MP']:null,
    ['种子', it.seed ?? '随机'],
    it.image?['参考图', it.image]:null,
    ['提交时间', new Date(it.created*1000).toLocaleString('zh-CN')],
    job.message?['错误', job.message]:null
  ].filter(Boolean).map(([k,v])=>`<div class="kv"><span>${k}</span><b>${escapeHtml(String(v))}</b></div>`).join('');
  const fv=$('vFavBtn'); if(fv) fv.textContent = isFav(it.prompt_id) ? '★ 取消收藏' : '★ 收藏';
  $('viewer').classList.add('show');
}
function closeViewer(){
  try{ if(vVid && vVid.pause){ vVid.pause(); } }catch(e){}
  $('viewer').classList.remove('show'); current=null;
}
viewer.onclick=e=>{ if(e.target===viewer) closeViewer(); };
async function rerun(){
  if(!current) return;
  const seed=prompt('新的种子（留空 = -1 随机）','');
  const j=await (await fetch('/api/rerun',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({prompt_id:current.prompt_id, seed:(seed===null||seed.trim()==='')?-1:seed})})).json();
  if(j.error) return toast('失败：'+j.error,true);
  toast('已重新提交'); closeViewer(); await load();
}
async function removeItem(){
  if(!current) return;
  const pid=current.prompt_id;
  const inStore=STATE.items.some(x=>x.prompt_id===pid);
  if(!inStore && isFav(pid)){
    if(!confirm('从收藏夹移除这张？')) return;
    await toggleFav(pid); closeViewer(); return;
  }
  if(!confirm('从资产库移除这条记录？\n如果已收藏，收藏夹里的快照会保留。')) return;
  await fetch('/api/delete',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({prompt_id:pid})});
  closeViewer(); await load();
}
function downloadImage(){
  if(!current||!(current.files||[])[0]) return;
  const a=document.createElement('a'); a.href=imgUrl(current.files[0]); a.download=current.files[0].filename; a.click();
}
document.addEventListener('keydown',e=>{ if(e.key==='Escape'){closeViewer();closeDrawer();closeDoc(); if(typeof closeLibShare==='function') closeLibShare(); if(typeof closeNotice==='function') closeNotice(); if(typeof closePresets==='function' && $('ppMask') && $('ppMask').classList.contains('show')) closePresets();} });

/* ---------- 首页公告（弹窗 + 实时同步） ---------- */
let NOTICE = null, noticeTimer = null, noticeEditMode = false, noticeDraft = [];
const NOTICE_SEEN = 'cw_notice_seen';

function noticeLines(t){
  return String(t || '').split('\n').map(s => s.trim()).filter(Boolean);
}
function noticeSeen(){ try{ return +(localStorage.getItem(NOTICE_SEEN) || 0); }catch(e){ return 0; } }
function isNoticeUnseen(){ return !!(NOTICE && NOTICE.updated && NOTICE.updated > noticeSeen()); }

function renderNotice(){
  const body = $('noticeBody');
  if(body){
    const lines = noticeLines(NOTICE && NOTICE.text);
    body.innerHTML = lines.length
      ? lines.map(l => `<div class="nt-line">${escapeHtml(l)}</div>`).join('')
      : `<div class="nt-line">（暂无公告）</div>`;
  }
  const meta = $('noticeMeta');
  if(meta){
    const when = (NOTICE && NOTICE.updated) ? fmtTime(NOTICE.updated) : '';
    const by = (NOTICE && NOTICE.by) ? NOTICE.by : '';
    meta.textContent = (when ? '更新于 ' + when : '—') + (by ? ' · ' + by : '');
  }
}

async function loadNotice(){
  try{
    const j = await (await fetch('/api/notice')).json();
    if(j && j.error) return;
    NOTICE = j;
    if(!noticeEditMode) renderNotice();   // 只刷新内容，不自动弹窗；点「公告」才弹出
  }catch(e){ /* 公告拉不到不影响主流程 */ }
}

function markNoticeSeen(){
  try{ if(NOTICE && NOTICE.updated) localStorage.setItem(NOTICE_SEEN, String(NOTICE.updated)); }catch(e){}
}
function openNotice(){
  noticeEditMode = false;
  $('noticeEdit') && ($('noticeEdit').style.display = 'none');
  $('noticeBody') && ($('noticeBody').style.display = '');
  $('noticeFoot') && ($('noticeFoot').style.display = '');
  $('noticeSaveFoot') && ($('noticeSaveFoot').style.display = 'none');
  $('noticeMask').classList.add('show');
  loadNotice().then(() => { renderNotice(); markNoticeSeen(); });   // 取最新再渲染，看过即消红点
}
function closeNotice(){ $('noticeMask').classList.remove('show'); noticeEditMode = false; }
function ackNotice(){ markNoticeSeen(); closeNotice(); }
function startNoticeEdit(){
  noticeEditMode = true;
  noticeDraft = noticeLines(NOTICE && NOTICE.text);
  if(!noticeDraft.length) noticeDraft = [''];
  renderNoticeEdit();
  $('noticeBody') && ($('noticeBody').style.display = 'none');
  $('noticeEdit') && ($('noticeEdit').style.display = 'flex');
  $('noticeFoot') && ($('noticeFoot').style.display = 'none');
  $('noticeSaveFoot') && ($('noticeSaveFoot').style.display = 'flex');
  setTimeout(()=>{ const box=$('noticeEditList'); const el=box && box.querySelector('.nt-in'); if(el) el.focus(); }, 50);
}
/* 编辑态：一条一个文本域，可删可加 */
function renderNoticeEdit(){
  const box = $('noticeEditList');
  if(!box) return;
  if(!noticeDraft.length) noticeDraft = [''];
  box.innerHTML = noticeDraft.map((t, i) => `<div class="nt-row">
      <span class="nt-no">${i + 1}.</span>
      <textarea class="nt-in" rows="2" placeholder="写一条公告，例如：视频生成建议在 1080p 的 1MP 像素点加载（耗时预计 16 分钟）">${escapeHtml(t)}</textarea>
      <button type="button" class="nt-del" title="删除第 ${i + 1} 条" onclick="removeNoticeItem(${i})">✕</button>
    </div>`).join('');
}
function collectNoticeDraft(){
  const box = $('noticeEditList');
  if(!box) return noticeDraft.slice();
  return [...box.querySelectorAll('.nt-in')].map(el => el.value);
}
function addNoticeItem(){
  noticeDraft = collectNoticeDraft();
  noticeDraft.push('');
  renderNoticeEdit();
  const inputs = $('noticeEditList').querySelectorAll('.nt-in');
  if(inputs.length) inputs[inputs.length - 1].focus();
}
function removeNoticeItem(i){
  noticeDraft = collectNoticeDraft();
  noticeDraft.splice(i, 1);
  renderNoticeEdit();
}
function cancelNoticeEdit(){
  noticeEditMode = false;
  $('noticeEdit') && ($('noticeEdit').style.display = 'none');
  $('noticeBody') && ($('noticeBody').style.display = '');
  $('noticeFoot') && ($('noticeFoot').style.display = '');
  $('noticeSaveFoot') && ($('noticeSaveFoot').style.display = 'none');
  renderNotice();
}
async function saveNoticeText(){
  const lines = collectNoticeDraft().map(s => s.trim()).filter(Boolean);
  if(!lines.length) return toast('公告不能为空，至少留一条', true);
  const text = lines.join('\n');
  const tip = $('noticeSaveTip'); if(tip) tip.textContent = '保存中…';
  try{
    const j = await (await fetch('/api/notice', { method: 'POST', headers: { 'Content-Type':'application/json' },
      body: JSON.stringify({ text }) })).json();
    if(j.error) throw new Error(j.error);
    NOTICE = j; noticeEditMode = false;
    $('noticeEdit').style.display = 'none';
    $('noticeBody').style.display = '';
    $('noticeFoot').style.display = '';
    $('noticeSaveFoot').style.display = 'none';
    renderNotice();
    toast(`公告已保存（${lines.length} 条），其它设备几秒内同步`);
  }catch(e){
    toast('保存失败：' + e.message, true);
    if(tip) tip.textContent = '保存后其它设备几秒内就会看到新内容';
  }
}

/* ---------- 局域网共享（直接嵌入 192.168.0.172 的原生界面） ---------- */
document.addEventListener('click', e=>{
  const m = $('noticeMask');
  if(m && m.classList.contains('show') && e.target === m && !noticeEditMode) closeNotice();
});
let shareData=null, shareTimer=null, shareBase='', shareFrameReady=false;

function shareUiBase(){
  const cfg=((shareBase || (STATE&&STATE.share_server) || '')+'').trim();
  if(cfg) return cfg.replace(/\/+$/,'');
  try{
    const h=location.hostname||'192.168.0.172';
    return 'http://'+h+':8080';
  }catch(e){ return 'http://192.168.0.172:8080'; }
}
function embedUiUrl(kind){
  const api=(typeof CW_API==='string'?CW_API:'').replace(/\/+$/,'');
  return api+'/embed/'+kind+'/';      // 同源代理，父页可注入跟随主题
}
function shareUiUrl(){ return embedUiUrl('share'); }

function openShare(){
  if(typeof setSplit==='function') setSplit(false);
  $('docsView').classList.remove('show');
  $('flowView') && $('flowView').classList.remove('show');
  $('genView').classList.remove('show');
  if(genTimer){clearInterval(genTimer);genTimer=null;}
  $('homeView').classList.remove('show');
  $('shareView').classList.add('show');
  if($('composer')) $('composer').style.display='none';
  setNav('navShare');
  animView($('shareView'));
  const fr=$('shareFrame');
  if(fr && (!shareFrameReady || fr.src==='about:blank' || fr.src.indexOf(shareUiUrl())<0)){
    const m=$('shareMask'); if(m) m.classList.remove('hide');
    fr.src=shareUiUrl();
  }
  loadShare();
  clearInterval(shareTimer);
  shareTimer=setInterval(loadShare, 8000);
}
function closeShare(){ showLibrary(); }
function reloadShareUI(){
  const fr=$('shareFrame'), m=$('shareMask');
  shareFrameReady=false;
  if(m) m.classList.remove('hide');
  if(fr){ fr.src='about:blank'; setTimeout(()=>{ fr.src=shareUiUrl(); }, 40); }
  loadShare();
}
function openShareUI(){ window.open(shareUiUrl()+'?cwTheme='+currentTheme(), '_blank', 'noopener'); }
function shareFrameLoaded(){
  const fr=$('shareFrame');
  if(!fr || fr.src==='about:blank') return;
  shareFrameReady=true;
  const m=$('shareMask'); if(m) m.classList.add('hide');
  postThemeToEmbeds();
}

/* ---------- AI 页（嵌入局域网 AI 聊天平台 192.168.0.172:8787） ---------- */
let aiBase='', aiFrameReady=false, aiTimer=null;
function aiUiBase(){
  if(aiBase) return aiBase.replace(/\/+$/,'');
  return 'http://192.168.0.172:8787';   // 后端 ai_server 未取到时的默认
}
function aiUiUrl(){ return embedUiUrl('ai'); }

function openAI(){
  if(typeof setSplit==='function') setSplit(false);
  ['docsView','flowView','genView','homeView','shareView'].forEach(id=>{ const e=$(id); if(e) e.classList.remove('show'); });
  if(genTimer){ clearInterval(genTimer); genTimer=null; }
  if(typeof shareTimer!=='undefined' && shareTimer){ clearInterval(shareTimer); shareTimer=null; }
  if($('composer')) $('composer').style.display='none';
  $('aiView').classList.add('show');
  setNav('navAI');
  animView($('aiView'));
  const fr=$('aiFrame');
  if(fr && (!aiFrameReady || fr.src==='about:blank' || fr.src.indexOf(aiUiUrl())<0)){
    aiSplashShow();
    fr.src=aiUiUrl();
  }
  checkAI();
  clearInterval(aiTimer);
  aiTimer=setInterval(checkAI, 15000);
}
function closeAI(){ showLibrary(); }
function reloadAIUI(){
  const fr=$('aiFrame');
  aiFrameReady=false;
  aiSplashShow();
  if(fr){ fr.src='about:blank'; setTimeout(()=>{ fr.src=aiUiUrl(); }, 40); }
  checkAI();
}
function openAIUI(){ window.open(aiUiUrl()+'?cwTheme='+currentTheme(), '_blank', 'noopener'); }
/* AI 页专属启动页：连上就淡出 */
let aiSplashTimer=null;
function aiSplashShow(){
  const s=$('aiSplash'), tip=$('aiSplashTip');
  if(tip) tip.textContent='正在连接 '+aiUiBase().replace(/^https?:\/\//,'')+' …';
  if(s) s.classList.remove('hide');
  clearTimeout(aiSplashTimer);
  aiSplashTimer=setTimeout(()=>{ const el=$('aiSplash'); if(el) el.classList.add('hide'); }, 15000); // 兜底
}
function aiSplashHide(){
  clearTimeout(aiSplashTimer);
  const s=$('aiSplash'); if(s) s.classList.add('hide');
}
function aiFrameLoaded(){
  const fr=$('aiFrame');
  if(!fr || fr.src==='about:blank') return;
  aiFrameReady=true;
  aiSplashHide();
  postThemeToEmbeds();
}
async function checkAI(){
  const dot=$('aiDot'), srv=$('aiSrv'), net=$('aiNet');
  if(net) net.textContent=aiUiBase().replace(/^https?:\/\//,'');
  try{
    const j=await (await fetch('/api/ai/state')).json();
    if(j && j.url && !aiBase) aiBase=j.url;
    if(dot) dot.className='dot '+(j && j.ok?'ok':'');
    if(srv) srv.textContent=(j && j.ok) ? ('在线 · '+j.ms+'ms') : '离线';
    if(net && !$('aiView').classList.contains('show')) clearInterval(aiTimer);
  }catch(e){
    if(dot) dot.className='dot';
    if(srv) srv.textContent='离线';
  }
}

function fmtSize(b){
  if(!b) return '0 B';
  const u=['B','KB','MB','GB','TB']; let i=0,n=b;
  while(n>=1024&&i<u.length-1){n/=1024;i++}
  return (i===0?Math.round(n):n.toFixed(n>=10?0:1))+' '+u[i];
}

/* 头部只用状态接口刷新：文件数 / 连接状态（内容本身在 iframe 里） */
async function loadShare(){
  const net=$('shareNet'), dot=$('shareDot'), srv=$('shareSrv'), st=$('shareStats');
  try{
    const j=await (await fetch('/api/share/state')).json();
    shareData=j;
    if(j && j.server && !shareBase) shareBase=j.server;
    if(net) net.textContent=shareUiBase().replace(/^https?:\/\//,'');
    if(dot) dot.className='dot '+(j.connected?'ok':'');
    if(srv) srv.textContent=j.connected?'已连接':'未连接';
    const d=j.stats||{};
    if(st) st.textContent=`· ${d.count||(j.files||[]).length} 个文件 · ${fmtSize(d.totalSize||0)}`;
  }catch(e){
    if(net) net.textContent='共享服务未连接';
    if(dot) dot.className='dot';
    if(srv) srv.textContent='未连接';
    if(st) st.textContent='—';
  }
}


async function importRef(id){
  toast('正在从共享导入到 ComfyUI…');
  const j=await (await fetch('/api/share/import',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({id})})).json();
  if(j.error) return toast('导入失败：'+j.error,true);
  refImages.push(j.name);
  dropImg.src=shareDl(id); dropImg.style.display='block'; dropPh.style.display='none';
  dropName.textContent=j.filename||'共享文件'; dropHint.textContent='来自共享 · 已在 ComfyUI input';
  toast('已设为参考图，打开生成面板就能用');
  if(typeof updateHomeRef==='function') updateHomeRef();
}
async function pushShare(){
  if(!current||!(current.files||[])[0]) return toast('这张还没有可分享的图',true);
  const f=current.files[0]; toast('正在推送到共享…');
  const j=await (await fetch('/api/share/push',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({filename:f.filename,subfolder:f.subfolder,type:f.type})})).json();
  if(j.error) return toast('推送失败：'+j.error,true);
  toast('已分享到局域网共享'); loadShare();
}

/* ---------- 资产库作品 → 共享（多选弹层） ---------- */
let libSel = new Set();

function libItems(){
  return ((STATE && STATE.items) || []).filter(it =>
    it.status === 'done' && (it.files || [])[0] && itemState(it) === 'done');
}
function libSyncCount(){
  const n = libSel.size;
  const c = $('libSelCount'); if(c) c.textContent = n;
  const b = $('libGo'); if(b){ b.disabled = !n; b.style.opacity = n ? '' : '.45'; }
}
function openLibShare(){
  libSel = new Set();
  const list = libItems();
  const all = $('libAllCount'); if(all) all.textContent = list.length;
  const g = $('libGrid');
  if(g) g.innerHTML = list.length ? list.map(it => {
    const f = it.files[0];
    return `<div class="lib-item" data-pid="${it.prompt_id}" onclick="toggleLibSel('${it.prompt_id}')"
              title="${escapeHtml(it.prompt || '')}">
      ${mediaThumb(f, 'lb-img', 'muted loop playsinline preload="metadata"')}
      ${isVideoFile(f) ? '<span class="lb-v">🎬 视频</span>' : ''}
      <span class="lb-ck">✓</span>
      <div class="lb-meta"><b>${escapeHtml(shortWf(it.workflow))}</b>
        <span>${it.aspect ? ratioShort(it.aspect) + ' · ' : ''}${fmtTime(it.created)}</span></div>
    </div>`;
  }).join('') : '<div class="tip">资产库里还没有已完成的作品。</div>';
  libSyncCount();
  $('libShareMask').classList.add('show');
}
function closeLibShare(){ $('libShareMask').classList.remove('show'); }
function toggleLibSel(pid){
  if(libSel.has(pid)) libSel.delete(pid); else libSel.add(pid);
  const el = document.querySelector(`.lib-item[data-pid="${pid}"]`);
  if(el) el.classList.toggle('on', libSel.has(pid));
  libSyncCount();
}
function libSelectAll(){
  libItems().forEach(it => libSel.add(it.prompt_id));
  document.querySelectorAll('.lib-item').forEach(el => el.classList.add('on'));
  libSyncCount();
}
function libSelectNone(){
  libSel.clear();
  document.querySelectorAll('.lib-item').forEach(el => el.classList.remove('on'));
  libSyncCount();
}
async function doLibShare(){
  const picked = libItems().filter(it => libSel.has(it.prompt_id)).map(it => {
    const f = it.files[0];
    return { filename: f.filename, subfolder: f.subfolder || '', type: f.type || 'output' };
  });
  if(!picked.length) return toast('先勾选要分享的作品', true);
  const b = $('libGo');
  if(b){ b.disabled = true; b.textContent = `正在分享 ${picked.length} 个…`; }
  let j = {};
  try{
    j = await (await fetch('/api/share/push-batch', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ items: picked }) })).json();
  }catch(e){
    j = { error: e.message };
  }
  if(b){ b.disabled = false; b.textContent = '⇪ 分享所选'; }
  if(j.error) return toast('分享失败：' + j.error, true);
  if(j.ok){
    toast(`已分享 ${j.ok} 个作品到共享` + (j.failed && j.failed.length ? `（${j.failed.length} 个失败）` : ''));
    closeLibShare();
    loadShare();
    reloadShareUI();
  }else{
    toast('分享失败：' + ((j.failed && j.failed[0] && j.failed[0].error) || '未知原因'), true);
  }
}

/* ==================== 画布（测试版）：生成页里的子视图 ==================== */
const CV_KIND={asset:'资产',script:'脚本',keyframe:'定帧',video:'视频',edit:'剪辑',audio:'配乐'};
const CV_ST={idle:'待生成',queued:'排队中',running:'生成中',done:'已完成',error:'失败'};
let CV={data:null,scale:.62,x:0,y:0,sel:null,drag:null,timer:null,saveT:null,tab:'gen'};
const cvEsc=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function cvToast(m,err){ try{ toast(m,!err); }catch(e){ console.log('[canvas]',m); } }

/* ---------- 生成页里的两个子视图 ---------- */
function genTab(t){
  CV.tab=t||'gen';
  const on=CV.tab==='canvas';
  const box=$('genCanvas'); if(!box) return;
  box.classList.toggle('show',on);
  const th=$('genThread'), cp=document.querySelector('#genView .gen-compose');
  if(th) th.style.display=on?'none':'';
  if(cp) cp.style.display=on?'none':'';
  document.querySelectorAll('#genTabSw .ms').forEach(b=>b.classList.toggle('on',b.dataset.t===CV.tab));
  if(on){
    if(!CV.data) cvLoad(); else { cvRender(); cvFit(); cvStartPoll(); }
  }
}
function openCanvas(){
  if(typeof setSplit==='function') setSplit(false);
  openGenView();
  genTab('canvas');
  ['navHome','navLib','navShare','navGen','navFlow','navDocs','navUpdates','navAI','navCanvas']
    .forEach(k=>{ const e=$(k); if(e) e.classList.toggle('active',k==='navCanvas'); });
}

async function cvLoad(){
  try{
    const r=await fetch('/api/canvas'); const j=await r.json();
    if(!j.ok) throw new Error(j.error||'未知错误');
    CV.data=j;
    const p=j.params||{}, wf=j.wf_map||{};
    const im=wf.image||{}, vd=wf.video||{};
    if($('cvMeta')) $('cvMeta').textContent=(p.aspect||'16:9').replace(/ \(.*\)/,'')+' · '+(p.megapixels||0.4)+'MP'
      +(vd.duration_sec?' · '+vd.duration_sec+'s':'');
    cvRender(); cvFit(); cvStartPoll();
    if(!im.ok||!vd.ok) cvToast('工作流未就绪：'+(im.file||'')+' / '+(vd.file||''),true);
  }catch(e){ cvToast('画布加载失败：'+e.message,true); }
}

/* ---------- 渲染 ---------- */
function cvRender(){
  const d=CV.data; if(!d) return;
  // 顶部预算条
  const bar=d.layers.map(L=>{
    const st=L.state==='high'?'high':(L.state==='low'?'low':'ok');
    const txt=L.state==='high'?'超预算':(L.state==='low'?'偏少':'达标');
    return `<span class="cv-layer" title="${cvEsc(L.constraint)}"><b>${L.id}</b><u>${cvEsc(L.name)}</u>
      <span>${L.used}/${L.budget[0]}–${L.budget[1]}</span><i class="st ${st}">${txt}</i></span>`;
  }).join('');
  if($('cvLayers')) $('cvLayers').innerHTML=bar;

  // 画布上的层标签
  const tabs=d.layers.map(L=>{
    const ns=d.nodes.filter(n=>n.layer===L.id);
    if(!ns.length) return '';
    const minX=Math.min(...ns.map(n=>n.x)), minY=Math.min(...ns.map(n=>n.y));
    return `<div class="cv-layer-tab" style="left:${minX}px;top:${minY-32}px">${L.id} · ${cvEsc(L.name)}</div>`;
  }).join('');
  if($('cvLayerTabs')) $('cvLayerTabs').innerHTML=tabs;

  // 节点
  $('cvNodes').innerHTML=d.nodes.map(n=>{
    let thumb='';
    const f=(n.files||[]).find(x=>/\.(png|jpe?g|webp)$/i.test(x.filename||''));
    if(f) thumb=`<img src="${imgUrl(f,true)}" alt="" loading="lazy" decoding="async">`;
    else if((n.files||[]).length) thumb=`<div class="cv-ph">🎬 ${cvEsc((n.files[0].filename||'').slice(0,20))}</div>`;
    else if(n.kind==='edit') thumb=`<div class="cv-ph">时间线占位<br>${cvEsc(n.sub||'')}</div>`;
    else if(n.kind==='audio') thumb=`<div class="cv-ph">音轨占位<br>${cvEsc(n.sub||'')}</div>`;
    else if(n.kind==='script') thumb=`<div class="cv-ph">${cvEsc(n.sub||'')}</div>`;
    else thumb=`<div class="cv-ph">${(n.imgs&&n.imgs.length)?'参考图 ×'+n.imgs.length:'未生成'}</div>`;
    const canRun=n.kind!=='asset'&&n.kind!=='script';
    return `<div class="cv-node${CV.sel===n.id?' sel':''}" data-id="${n.id}"
        style="left:${n.x}px;top:${n.y}px;width:${n.w}px;height:${n.h}px">
      <div class="cv-nhead">
        <span class="cv-ntitle" title="${cvEsc(n.title)}">${cvEsc(n.title)}</span>
        ${n.badge?`<span style="font-size:9.5px;color:var(--dim)">${cvEsc(n.badge)}</span>`:''}
      </div>
      <div class="cv-thumb">${thumb}${n.simulated?'<span class="cv-badge">模拟</span>':''}</div>
      <div class="cv-nfoot">
        <i class="cv-st ${n.status||'idle'}"></i>
        <span>${CV_ST[n.status||'idle']||n.status}</span>
        ${n.kind==='video'?'<span style="color:var(--dim)">5s</span>':''}
        ${canRun?`<button class="cv-run" data-run="${n.id}">${n.kind==='edit'||n.kind==='audio'?'预览':'生成'}</button>`:''}
      </div>
    </div>`;
  }).join('');

  // 连线
  const by={}; d.nodes.forEach(n=>by[n.id]=n);
  $('cvLinks').innerHTML=d.links.map(l=>{
    const a=by[l.from], b=by[l.to]; if(!a||!b) return '';
    const x1=a.x+a.w, y1=a.y+a.h/2, x2=b.x, y2=b.y+b.h/2;
    const dx=Math.max(50,Math.abs(x2-x1)*0.45);
    const flow=(a.status==='running'||b.status==='running')?' flow':'';
    return `<path class="${flow.trim()}" d="M${x1},${y1} C${x1+dx},${y1} ${x2-dx},${y2} ${x2},${y2}"/>`;
  }).join('');
}

/* ---------- 视图变换 ---------- */
function cvApply(){
  $('cvWorld').style.transform=`translate(${CV.x}px,${CV.y}px) scale(${CV.scale})`;
  if($('cvZoom')) $('cvZoom').textContent=Math.round(CV.scale*100)+'%';
}
function cvFit(){
  const d=CV.data; if(!d||!d.nodes.length) return;
  const st=$('cvStage').getBoundingClientRect();
  if(!st.width) return;
  const x0=Math.min(...d.nodes.map(n=>n.x))-70, y0=Math.min(...d.nodes.map(n=>n.y))-70;
  const x1=Math.max(...d.nodes.map(n=>n.x+n.w))+40, y1=Math.max(...d.nodes.map(n=>n.y+n.h))+40;
  const s=Math.min((st.width-36)/(x1-x0),(st.height-36)/(y1-y0),1.05);
  CV.scale=Math.max(.15,s);
  CV.x=(st.width-(x1-x0)*CV.scale)/2-x0*CV.scale;
  CV.y=(st.height-(y1-y0)*CV.scale)/2-y0*CV.scale;
  cvApply();
}
function cvZoomBy(dir){
  const st=$('cvStage').getBoundingClientRect();
  const mx=st.width/2, my=st.height/2;
  const wx=(mx-CV.x)/CV.scale, wy=(my-CV.y)/CV.scale;
  CV.scale=Math.min(1.6,Math.max(.15,CV.scale*(dir>0?1.18:1/1.18)));
  CV.x=mx-wx*CV.scale; CV.y=my-wy*CV.scale;
  cvApply();
}

/* ---------- 交互 ---------- */
function cvEvtBind(){
  const stage=$('cvStage');
  stage.addEventListener('mousedown',e=>{
    if(e.button!==0) return;
    const nd=e.target.closest('.cv-node');
    const rect=stage.getBoundingClientRect();
    const wx=(e.clientX-rect.left-CV.x)/CV.scale, wy=(e.clientY-rect.top-CV.y)/CV.scale;
    if(nd && !e.target.closest('.cv-run')){
      const n=CV.data.nodes.find(x=>x.id===nd.dataset.id);
      CV.drag={type:'node',id:n.id,dx:wx-n.x,dy:wy-n.y,el:nd};
      nd.classList.add('dragging');
      cvSelect(n.id);
      e.preventDefault();
    }else if(!nd){
      CV.drag={type:'pan',sx:e.clientX,sy:e.clientY,ox:CV.x,oy:CV.y};
      stage.classList.add('panning');
      cvSelect(null);
    }
  });
  window.addEventListener('mousemove',e=>{
    if(!CV.drag) return;
    const stage=$('cvStage'), rect=stage.getBoundingClientRect();
    if(CV.drag.type==='pan'){
      CV.x=CV.drag.ox+(e.clientX-CV.drag.sx);
      CV.y=CV.drag.oy+(e.clientY-CV.drag.sy);
      cvApply();
    }else{
      const wx=(e.clientX-rect.left-CV.x)/CV.scale, wy=(e.clientY-rect.top-CV.y)/CV.scale;
      const n=CV.data.nodes.find(x=>x.id===CV.drag.id);
      n.x=Math.round(wx-CV.drag.dx); n.y=Math.round(wy-CV.drag.dy);
      CV.drag.el.style.left=n.x+'px'; CV.drag.el.style.top=n.y+'px';
    }
  });
  window.addEventListener('mouseup',()=>{
    if(!CV.drag) return;
    const d=CV.drag; CV.drag=null;
    $('cvStage').classList.remove('panning');
    if(d.el) d.el.classList.remove('dragging');
    if(d.type==='node'){ cvRender(); cvSavePos(); }
  });
  stage.addEventListener('wheel',e=>{
    if(!$('genCanvas').classList.contains('show')) return;
    e.preventDefault();
    const rect=stage.getBoundingClientRect();
    const mx=e.clientX-rect.left, my=e.clientY-rect.top;
    const wx=(mx-CV.x)/CV.scale, wy=(my-CV.y)/CV.scale;
    const f=Math.exp(-e.deltaY*0.0014);
    CV.scale=Math.min(1.6,Math.max(.15,CV.scale*f));
    CV.x=mx-wx*CV.scale; CV.y=my-wy*CV.scale;
    cvApply();
  },{passive:false});

  $('cvNodes').addEventListener('click',e=>{
    const run=e.target.closest('.cv-run');
    if(run){ e.stopPropagation(); cvRun(run.dataset.run,run); return; }
    const nd=e.target.closest('.cv-node');
    if(nd) cvSelect(nd.dataset.id);
  });
  window.addEventListener('keydown',e=>{
    const box=$('genCanvas');
    if(!box||!box.classList.contains('show')) return;
    if(e.key==='Escape'){ cvCloseDrawer(); cvSelect(null); }
    if(e.key==='f'||e.key==='F'){ if(document.activeElement.tagName!=='TEXTAREA') cvFit(); }
  });
  window.addEventListener('resize',()=>{ if($('genCanvas').classList.contains('show')) cvFit(); });
}

function cvSavePos(){
  clearTimeout(CV.saveT);
  CV.saveT=setTimeout(()=>{
    const nodes=(CV.data.nodes||[]).map(n=>({id:n.id,x:n.x,y:n.y}));
    fetch('/api/canvas/save',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({nodes})}).catch(()=>{});
  },600);
}

/* ---------- 选中 & 详情 ---------- */
function cvSelect(id){
  CV.sel=id;
  document.querySelectorAll('#cvNodes .cv-node').forEach(el=>el.classList.toggle('sel',el.dataset.id===id));
  if(!id){ cvCloseDrawer(); return; }
  cvDrawer();
}
function cvCloseDrawer(){ $('cvDrawer').classList.remove('show'); }
function cvCur(){ return (CV.data&&CV.data.nodes||[]).find(n=>n.id===CV.sel); }

function cvDrawer(){
  const n=cvCur(); if(!n) return;
  const d=CV.data, L=d.layers.find(x=>x.id===n.layer)||{};
  $('cvDTitle').textContent=n.title;
  const imgs=(n.imgs||[]);
  const refs=Array.from({length:4},(_,i)=>{
    const name=imgs[i];
    return name?`<div class="cv-ref filled" title="${cvEsc(name)}" onclick="cvDropRef(${i})"><span style="font-size:9px;color:var(--dim);padding:2px;text-align:center;word-break:break-all">${cvEsc(String(name).slice(-10))}</span></div>`
               :`<div class="cv-ref" onclick="cvPickRef()" title="上传参考图">＋</div>`;
  }).join('');
  const budget=`${L.id||''} ${L.name||''} 预算 ${(L.budget||[0,0])[0]}–${(L.budget||[0,0])[1]} · 现用 ${L.used||0}`;
  let body=`
    <div>
      <div class="cv-sec">节点信息</div>
      <div class="cv-kv"><span>层级</span><b>${cvEsc((L.id||'')+' '+(L.name||''))}</b></div>
      <div class="cv-kv"><span>类型</span><b>${CV_KIND[n.kind]||n.kind}</b></div>
      <div class="cv-kv"><span>状态</span><b>${CV_ST[n.status||'idle']||n.status}</b></div>
      <div class="cv-kv"><span>预算</span><b style="font-weight:500">${budget}</b></div>
      ${n.sub?`<div class="cv-kv"><span>说明</span><b style="font-weight:500">${cvEsc(n.sub)}</b></div>`:''}
    </div>`;

  // 对应工作流（与 ComfyUI 上同名文件一一对应）
  const wfAll=CV.data.wf_map||{};
  const wf=wfAll[n.kind==='video'?'video':(n.kind==='keyframe'?'image':null)];
  if(wf){
    const k=wf.nodes||{};
    body+=`<div><div class="cv-sec">对应工作流</div>
      <div class="cv-wf"><b>${cvEsc(wf.file)}</b><br>
      提示词 #${k.prompt||'—'} · 参考图 #${k.ref||'—'} · 尺寸 #${k.size||'—'}${k.duration?' · 时长 #'+k.duration:''} · 采样 #${k.sampler||'—'} · 输出 #${k.save||'—'}<br>
      规格 ${(wf.aspect||'').replace(/ \(.*\)/,'')} / ${wf.megapixels}MP${wf.duration_sec?' / '+wf.duration_sec+'s':''}，ComfyUI 里同名文件可直接打开跑。</div></div>`;
  }

  if(n.kind!=='asset'&&n.kind!=='script'){
    body+=`<div><div class="cv-sec">提示词</div>
      <textarea id="cvPrompt" placeholder="这个节点的提示词">${cvEsc(n.prompt||'')}</textarea></div>`;
  }
  if(n.kind==='keyframe'||n.kind==='video'||n.kind==='asset'){
    const inh=(CV.data.nodes||[]).filter(x=>x.layer==='L0'&&(x.imgs||[]).length)
      .flatMap(x=>(x.imgs||[])).slice(0,4);
    const upId=((CV.data.links||[]).find(l=>l.to===n.id)||{}).from;
    const up=(CV.data.nodes||[]).find(x=>x.id===upId);
    const upTxt=(n.kind==='video'&&up&&(up.files||[]).length)
      ? `<div style="font-size:10px;color:var(--muted);margin-top:3px">首帧取上游：${cvEsc(up.title)}（${cvEsc((up.files[0].filename||''))}）</div>`
      : '';
    body+=`<div><div class="cv-sec">参考图（ComfyUI input）</div><div class="cv-refs">${refs}</div>
      <div style="font-size:10px;color:var(--dim);margin-top:5px">定帧首位参考固定为产品多视角图；视频首参取上游定帧成品。</div>
      ${upTxt}
      <div style="font-size:10px;color:var(--muted);margin-top:3px">继承 L0：${inh.length?cvEsc(inh.map(x=>String(x).slice(0,16)).join('、')):'未挂产品图'}</div></div>`;
  }
  if(n.kind==='edit'||n.kind==='audio'){
    body+=`<div class="cv-sim">这一层在 ComfyUI 侧没有对应节点：点击运行只做本地时间线占位，不会真的出片或出声。${n.kind==='audio'?'配乐结构：BPM 110–115，2.3s 冲击点对齐第一个剪辑点。':''}</div>`;
  }
  if(n.error) body+=`<div class="cv-note">${cvEsc(n.error)}</div>`;
  if(n.files&&n.files.length){
    body+=`<div><div class="cv-sec">产出</div><div style="font-size:11px;color:var(--muted);line-height:1.7">${n.files.map(f=>cvEsc(f.filename)).join('<br>')}</div></div>`;
  }
  $('cvDBody').innerHTML=body;
  $('cvDFoot').innerHTML=`<button class="cv-btn" onclick="cvCloseDrawer()">关闭</button>
    <button class="cv-btn primary" id="cvRunBtn" onclick="cvRun('${n.id}')" ${(n.kind==='asset'||n.kind==='script')?'disabled':''}>
      ${n.kind==='edit'||n.kind==='audio'?'模拟运行':'运行节点'}</button>`;
  const ta=$('cvPrompt');
  if(ta) ta.addEventListener('blur',()=>cvPatch(n.id,{prompt:ta.value}));
  $('cvDrawer').classList.add('show');
}

function cvPatch(id,fields){
  const n=cvCur(); if(n) Object.assign(n,fields);
  fetch('/api/canvas/node',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify(Object.assign({id},fields))}).catch(()=>{});
}

function cvPickRef(){
  const n=cvCur(); if(!n) return;
  const inp=document.createElement('input'); inp.type='file'; inp.accept='image/*';
  inp.onchange=async()=>{
    const f=inp.files&&inp.files[0]; if(!f) return;
    try{
      cvToast('上传中…');
      const fd=new FormData(); fd.append('image',f); fd.append('type','input'); fd.append('overwrite','true');
      const r=await fetch('/api/upload',{method:'POST',body:fd});
      const j=await r.json();
      if(!j.name) throw new Error(j.error||'上传失败');
      const imgs=(n.imgs||[]).slice(); imgs.push(j.name);
      n.imgs=imgs; cvPatch(n.id,{imgs}); cvDrawer(); cvRender();
      cvToast('参考图已加入');
    }catch(e){ cvToast('上传失败：'+e.message,true); }
  };
  inp.click();
}
function cvDropRef(i){
  const n=cvCur(); if(!n) return;
  const imgs=(n.imgs||[]).slice(); imgs.splice(i,1);
  n.imgs=imgs; cvPatch(n.id,{imgs}); cvDrawer(); cvRender();
}

async function cvRun(id,btn){
  const n=(CV.data.nodes||[]).find(x=>x.id===id); if(!n) return;
  if(btn){ btn.disabled=true; btn.textContent='提交中…'; }
  try{
    const r=await fetch('/api/canvas/run',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({id})});
    const j=await r.json();
    if(!j.ok) throw new Error(j.error||'提交失败');
    Object.assign(n,j.node||{});
    cvRender(); if(CV.sel===id) cvDrawer();
    cvToast(j.simulated?'已做时间线占位（未调用 ComfyUI）':('已提交：'+j.workflow));
    if(!j.simulated) cvStartPoll();
  }catch(e){
    cvToast('运行失败：'+e.message,true);
    if(btn){ btn.disabled=false; btn.textContent='运行节点'; }
  }
}

/* ---------- 轮询 ---------- */
function cvStartPoll(){
  if(CV.timer) return;
  CV.timer=setInterval(async()=>{
    if(!$('genCanvas').classList.contains('show')) return;
    const busy=(CV.data.nodes||[]).some(n=>n.status==='queued'||n.status==='running');
    if(!busy){ clearInterval(CV.timer); CV.timer=null; return; }
    if(CV.drag) return;
    try{
      const r=await fetch('/api/canvas'); const j=await r.json();
      if(!j.ok) return;
      const prev={}; (CV.data.nodes||[]).forEach(n=>prev[n.id]=n.status);
      CV.data=j;
      const changed=j.nodes.some(n=>prev[n.id]&&prev[n.id]!==n.status);
      if(changed){
        cvRender();
        if(CV.sel) cvDrawer();
        const fin=j.nodes.find(n=>prev[n.id]&&prev[n.id]!==n.status&&n.status==='done');
        if(fin) cvToast('「'+fin.title+'」生成完成');
        const bad=j.nodes.find(n=>prev[n.id]&&prev[n.id]!==n.status&&n.status==='error');
        if(bad) cvToast('「'+bad.title+'」失败：'+((bad.error||'').slice(0,60)),true);
      }
    }catch(e){}
  },2500);
}

/* ---------- 其它入口 ---------- */
async function cvReset(){
  if(!confirm('重置画布会丢弃当前节点位置、提示词与参考图，回到六层模板，继续？')) return;
  await fetch('/api/canvas/reset',{method:'POST'});
  CV.sel=null; cvCloseDrawer(); await cvLoad(); cvToast('已重置为六层模板');
}

cvEvtBind();

setMode('single'); syncMpLabel(); updateQuickEst(); applyViewMode();
try{ const u=localStorage.getItem('cw_user'); if(u) $('lgUser').value=u; }catch(e){}
boot();

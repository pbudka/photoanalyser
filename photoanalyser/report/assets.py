"""Inline CSS/JS shared by every report page (no external resources, works offline)."""

CSS = """
:root{--bg:#fafafa;--fg:#222;--mut:#666;--line:#ddd;--acc:#2a5db0}
*{box-sizing:border-box}
body{font:14px/1.45 system-ui,Segoe UI,sans-serif;margin:0;background:var(--bg);color:var(--fg)}
nav{background:#223;padding:0 16px;display:flex;gap:4px;flex-wrap:wrap}
nav a{color:#cdd;padding:10px 12px;text-decoration:none}
nav a.on,nav a:hover{background:#334;color:#fff}
main{padding:16px 20px;max-width:1500px}
h1{font-size:20px;margin:0 0 4px}h2{font-size:16px;margin:24px 0 8px}
p.sub{color:var(--mut);margin:0 0 12px}
.cards{display:flex;gap:10px;flex-wrap:wrap}
.card{background:#fff;border:1px solid var(--line);border-radius:6px;padding:10px 14px;min-width:130px}
.card b{display:block;font-size:22px}.card span{color:var(--mut);font-size:12px}
table{border-collapse:collapse;background:#fff;width:100%}
th,td{border:1px solid var(--line);padding:4px 8px;text-align:left;vertical-align:top}
th{background:#eef;cursor:pointer;white-space:nowrap;user-select:none;position:sticky;top:0;z-index:2;
 box-shadow:inset 0 -1px 0 #bbc,inset 0 1px 0 #bbc}
th.asc::after{content:" \\25B2"}th.desc::after{content:" \\25BC"}
td.num,th.num{text-align:right}
tr.total td{font-weight:600;background:#f3f3f3}
.bar{display:flex;gap:8px;flex-wrap:wrap;margin:8px 0;align-items:center}
.bar input,.bar select{padding:4px 6px;border:1px solid #bbb;border-radius:4px}
.bar input[type=search]{min-width:260px}
.badge{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;color:#fff;white-space:nowrap}
.exact{background:#1b7f3b}.likely_visual{background:#2a7fb0}.probable_metadata{background:#7a5bb0}
.ambiguous{background:#d38a00}.no_match{background:#b03030}
.exact_dup{background:#1b7f3b}.visual_dup{background:#d38a00}
.prog{display:inline-block;width:70px;height:8px;background:#e3e3e3;border-radius:4px;vertical-align:middle;overflow:hidden}
.prog i{display:block;height:100%;background:#2a7fb0}
.tick{display:inline-block;min-width:54px;padding:1px 6px;border-radius:4px;border:1px solid transparent;
 cursor:pointer;user-select:none;font-size:12px;white-space:nowrap}
.tick:hover{border-color:#888}
.tick.l0{color:#bbb}.tick.l0 b{border:1px solid #ccc;color:transparent}
.tick.l1{color:#777}.tick.l1 b{background:#bbb;color:#fff}
.tick.l2{color:#1b7f3b}.tick.l2 b{background:#7cc58f;color:#fff}
.tick.done{color:#0d5a26;font-weight:600}.tick.done b{background:#1b7f3b;color:#fff}
.tick b{display:inline-block;width:16px;height:16px;line-height:15px;text-align:center;border-radius:3px;margin-right:4px}
.ok{color:#1b7f3b}.warn{color:#b86e00}.bad{color:#b03030}
.mono{font-family:Consolas,monospace;font-size:12px}
.small{font-size:12px;color:var(--mut)}
details summary{cursor:pointer;color:var(--acc)}
a{color:var(--acc)}
.note{background:#fff8e1;border:1px solid #ecd68a;padding:8px 12px;border-radius:6px;margin:8px 0}
"""

JS = r"""
(function(){
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function cell(col,row,ctx){
  const v=row[col.key];
  if(col.type==='tick'){
    const done=ctx.marked(row,col),l=v.lvl;
    return `<span class="tick ${done?'done':'l'+l}" data-m="${esc(ctx.mk(row,col))}" title="${esc(v.tip)}${!ctx.live?' \u2014 read-only (start the server to change)':done?' \u2014 marked complete by you (click to undo)':' \u2014 click to mark complete'}"><b>\u2713</b>${done?'done':esc(v.txt)}</span>`;
  }
  if(col.type==='badge')return `<span class="badge ${esc(v)}">${esc(col.labels?.[v]??v)}</span>`;
  if(col.type==='html')return v??'';
  if(col.type==='list')return (v||[]).map(x=>`<div>${esc(x)}</div>`).join('');
  if(col.type==='more'){const a=v||[];if(!a.length)return '';
    return `<details><summary>${a.length} item(s)</summary>${a.map(x=>`<div class="small mono">${esc(x)}</div>`).join('')}</details>`;}
  if(col.link&&v!=='')return `<a href="${esc(col.link(row))}">${esc(v)}</a>`;
  return esc(v);
}
window.makeTable=function(host,cfg){
  const cols=cfg.columns,rows=cfg.rows;
  const state={sort:null,dir:1,q:'',f:{}};
  // stage marks: embedded at generation time, refreshed from the server when the page is served
  const marks=Object.assign({},cfg.marks||{});
  const live=typeof location!=='undefined'&&/^https?:$/.test(location.protocol);
  const ctx={mk:(r,c)=>r.mkey+'|'+c.key,marked:(r,c)=>marks[r.mkey+'|'+c.key]===true,live};
  const hash=Object.fromEntries(new URLSearchParams(location.hash.slice(1)));
  const bar=document.createElement('div');bar.className='bar';
  const search=document.createElement('input');search.type='search';search.placeholder='search all columns...';
  search.value=hash.q||'';state.q=search.value.toLowerCase();
  bar.appendChild(search);
  cols.filter(c=>c.filter).forEach(c=>{
    const sel=document.createElement('select');
    const vals=[...new Set(rows.map(r=>r[c.key]))].sort();
    if(hash[c.key]!==undefined&&!vals.includes(hash[c.key]))vals.push(hash[c.key]); // e.g. a directory with no photos
    sel.innerHTML=`<option value="">${esc(c.label)}: all</option>`+
      vals.map(v=>`<option value="${esc(v)}">${esc(c.labels?.[v]??(v===''?'(none)':v))}</option>`).join('');
    if(hash[c.key]!==undefined&&vals.includes(hash[c.key])){sel.value=hash[c.key];state.f[c.key]=hash[c.key];}
    sel.onchange=()=>{state.f[c.key]=sel.value;draw();};
    bar.appendChild(sel);
  });
  const count=document.createElement('span');count.className='small';bar.appendChild(count);
  if(cols.some(c=>c.type==='tick')){
    if(live){
      fetch('api/marks').then(r=>r.json()).then(m=>{for(const k in marks)delete marks[k];Object.assign(marks,m);draw();}).catch(()=>{});
    }else{
      const n=document.createElement('span');n.className='small';
      n.textContent='Read-only. To tick stages, run: python -m photoanalyser serve --out <this report folder>';
      bar.appendChild(n);
    }
  }
  const tbl=document.createElement('table');
  host.appendChild(bar);host.appendChild(tbl);
  tbl.createTHead().innerHTML='<tr>'+cols.map((c,i)=>`<th data-i="${i}" class="${c.num?'num':''}">${esc(c.label)}</th>`).join('')+'</tr>';
  const body=tbl.createTBody();
  body.onclick=e=>{const t=e.target.closest&&e.target.closest('.tick');if(!t)return;
    if(!live)return;
    const k=t.dataset.m,want=!(marks[k]===true);
    fetch('api/mark',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({key:k,done:want})})
      .then(r=>{if(!r.ok)throw new Error('server answered '+r.status);if(want)marks[k]=true;else delete marks[k];draw();})
      .catch(e=>alert('Could not save the mark: '+e.message));};
  tbl.tHead.onclick=e=>{const th=e.target.closest('th');if(!th)return;
    const k=cols[th.dataset.i].key;state.dir=state.sort===k?-state.dir:1;state.sort=k;draw();};
  search.oninput=()=>{state.q=search.value.toLowerCase();draw();};
  function draw(){
    let out=rows.filter(r=>Object.entries(state.f).every(([k,v])=>v===''||String(r[k])===v));
    if(state.q)out=out.filter(r=>cols.some(c=>{const v=r[c.key];if(v&&typeof v==='object'&&'lvl' in v)return false;
      return (Array.isArray(v)?v.join(' '):String(v??'')).toLowerCase().includes(state.q);}));
    if(state.sort){const k=(cols.find(c=>c.key===state.sort)||{}).sortKey||state.sort;out=[...out].sort((a,b)=>{
      const sk=c=>{const v=c[k];return v&&typeof v==='object'&&'lvl' in v?(marks[c.mkey+'|'+k]?3:v.lvl):v;};
      const x=sk(a),y=sk(b);return (typeof x==='number'&&typeof y==='number'?x-y:String(x).localeCompare(String(y),undefined,{numeric:true}))*state.dir;});}
    body.innerHTML=out.map(r=>'<tr'+(r._cls?` class="${r._cls}"`:'')+'>'+cols.map(c=>`<td class="${c.num?'num':''}">${cell(c,r,ctx)}</td>`).join('')+'</tr>').join('');
    count.textContent=`${out.length} of ${rows.length}`;
    tbl.tHead.querySelectorAll('th').forEach((th,i)=>{th.className=(cols[i].num?'num ':'')+(state.sort===cols[i].key?(state.dir>0?'asc':'desc'):'');});
  }
  draw();
};
})();
"""

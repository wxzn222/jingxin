# -*- coding: utf-8 -*-
"""网页界面：整页 HTML + CSS + JS 全部内嵌在 .py 里。

为什么不单独放一个 .html：绿色包只拷 .py（打包脚本的过滤规则），
页面跟着 .py 走最不容易丢，双击 bat 就能打开，不用管路径。
"""

PAGE_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>武汉市创新型中小企业申报形式审查系统</title>
<style>
:root{--ink:#1b2430;--sub:#5b6b7c;--line:#e3e9f1;--bg:#f4f7fb;--blue:#1668dc;--green:#12a150;--red:#d4380d;--amber:#d48806;--gray:#c9d4e2}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.65 "Microsoft YaHei","PingFang SC",system-ui,sans-serif}
.wrap{max-width:1100px;margin:0 auto;padding:24px 20px 70px}
h1{font-size:23px;margin:0 0 4px}
.ver{font-size:12px;font-weight:500;color:#5b6b7c;background:#eef4ff;border:1px solid #d3e2ff;border-radius:20px;padding:1px 9px;margin-left:8px;vertical-align:middle}
.muted{color:var(--sub);font-size:13px}
.banner{margin:16px 0 20px;padding:11px 15px;border-radius:10px;background:#eef4ff;border:1px solid #d3e2ff;color:#1c4c9c;font-size:13px}
.card{background:#fff;border:1px solid var(--line);border-radius:14px;padding:20px 22px;margin-bottom:16px;box-shadow:0 1px 2px rgba(16,32,64,.04)}
.card h2{font-size:15px;margin:0 0 14px;color:#33475e}
.drop{border:2px dashed #b9cbe4;border-radius:14px;background:#fbfdff;padding:36px 18px;text-align:center;color:var(--sub);transition:.15s}
.drop.over{border-color:var(--blue);background:#eef5ff;color:var(--blue)}
.drop b{display:block;color:var(--ink);font-size:17px;margin-bottom:6px}
.row{display:flex;gap:12px;flex-wrap:wrap;align-items:center;margin-top:16px}
.row.tight{margin-top:8px}
button{font:inherit;border:0;border-radius:9px;padding:11px 20px;background:var(--blue);color:#fff;cursor:pointer;transition:.15s}
button:hover:not(:disabled){filter:brightness(1.06)}
button.ghost{background:#fff;color:var(--blue);border:1px solid #bcd4f5}
button.company-detail{background:none;color:var(--blue);border:0;border-radius:0;padding:0;text-align:left;font-weight:600;text-decoration:underline}
button.big{padding:14px 30px;font-size:16px;font-weight:600}
button:disabled{background:var(--gray);border-color:var(--gray);color:#fff;cursor:not-allowed}
input[type=text]{font:inherit;flex:1;min-width:300px;padding:10px 12px;border:1px solid var(--line);border-radius:9px;color:var(--ink)}
table{width:100%;border-collapse:collapse;font-size:14px}
th,td{border-bottom:1px solid var(--line);padding:9px 10px;text-align:left;vertical-align:top}
th{background:#f7fafd;color:#41566e;font-weight:600;white-space:nowrap}
.pill{display:inline-block;padding:2px 10px;border-radius:20px;font-size:13px;border:1px solid transparent;white-space:nowrap}
.pill.ok{background:#e8f8ee;color:var(--green);border-color:#bfe9cf}
.pill.no{background:#fdeeea;color:var(--red);border-color:#f7cfc2}
.pill.wa{background:#fff7e6;color:var(--amber);border-color:#f5dfae}
.kpis{display:flex;gap:14px;flex-wrap:wrap}
.kpi{flex:1;min-width:140px;background:#f7fafd;border:1px solid var(--line);border-radius:12px;padding:14px 16px}
.kpi .n{font-size:28px;font-weight:700;line-height:1.25}
.kpi .t{color:var(--sub);font-size:13px}
.steps{display:flex;gap:6px;margin:6px 0 16px;flex-wrap:wrap}
.step{flex:1;min-width:150px;border:1px solid var(--line);border-radius:10px;padding:9px 10px;font-size:12.5px;color:var(--sub);background:#fbfdff}
.step .sn{font-size:11px;opacity:.8}
.step.on{border-color:var(--blue);background:#eef5ff;color:var(--blue);font-weight:600}
.step.past{border-color:#bfe9cf;background:#f2fbf5;color:var(--green)}
.bar{height:16px;border-radius:10px;background:#e9eff7;overflow:hidden;margin:14px 0 8px}
.bar > i{display:block;height:100%;width:0;background:linear-gradient(90deg,#3b8cff,#1668dc);transition:width .5s}
.detail{font-size:16px;font-weight:600}
.runrow{display:flex;align-items:center;gap:14px;flex-wrap:wrap}
.eta{display:flex;align-items:baseline;gap:8px;background:#eef5ff;border:1px solid #cfe0fb;border-radius:10px;padding:3px 12px}
.eta .etalab{color:#5b6b7c;font-size:13px;min-width:52px}
.eta .etanum{color:#1668dc;font-size:24px;font-weight:700;font-variant-numeric:tabular-nums;min-width:78px;display:inline-block;text-align:right}
.eta.warm .etalab{min-width:0}
.eta.warm .etanum{font-size:15px;font-weight:600;min-width:0;text-align:left}
.hint{color:var(--sub);font-size:13px;margin-top:4px}
.details{margin-top:14px;border:1px solid var(--line);border-radius:10px;background:#f8fafc}
.details summary{padding:9px 12px;color:#41566e;font-size:13px}
.details pre{margin:0;padding:0 12px 12px;color:#41566e;background:#f8fafc;font:12.5px/1.7 Consolas,monospace;max-height:190px;overflow:auto;white-space:pre-wrap}
.files{margin-top:14px;max-height:200px;overflow:auto;border:1px solid var(--line);border-radius:10px}
.files div{padding:6px 12px;border-bottom:1px solid #f1f5f9;font-size:13px;color:#41566e;display:flex;justify-content:space-between;gap:12px}
.files div:last-child{border-bottom:0}
.files .sz{color:var(--sub);white-space:nowrap}.files .fn{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.files button.del{flex:none;background:#fff;color:#d4380d;border:1px solid #f7cfc2;border-radius:7px;padding:2px 10px;font-size:12.5px;line-height:1.5;cursor:pointer}.files button.del:hover:not(:disabled){background:#fdeeea}.files button.del:disabled{background:#f5f7fa;color:#a9b6c4;border-color:var(--line);cursor:not-allowed}
.files div.bad{background:#fffaf8}
.files .tag{flex:none;background:#fdeeea;color:#d4380d;border:1px solid #f7cfc2;border-radius:7px;padding:1px 8px;font-size:12px;line-height:1.6;white-space:nowrap}
.hide{display:none}
.userbar{display:flex;align-items:flex-start;justify-content:space-between;gap:16px;flex-wrap:wrap}
.ub-right{display:flex;align-items:center;gap:10px;background:#fff;border:1px solid var(--line);border-radius:10px;padding:6px 12px}
.ub-right .who{color:var(--sub);font-size:13px;white-space:nowrap}
button.mini{padding:5px 12px;font-size:13px;border-radius:8px}
.path{font:12.5px/1.6 Consolas,monospace;color:#0b5cad;background:#f2f7ff;border:1px solid #dbe8fb;border-radius:8px;padding:8px 10px;word-break:break-all;margin-top:12px}
summary{cursor:pointer;color:var(--blue);font-size:13px}
.err{margin-top:12px;padding:10px 14px;border-radius:10px;background:#fdeeea;border:1px solid #f7cfc2;color:#a8330b;font-size:14px}
</style>
</head><body>
<div class="wrap">
  <div class="userbar">
    <div>
      <h1>武汉市创新型中小企业申报形式审查系统<span class="ver">V1.7.1</span></h1>
      <div class="muted">材料完整性与规范性核验 · V1.7.1 · Word转换增强 · 原始材料保留</div>
    </div>
    <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
      <div class="ub-right" id="ubRight" style="display:none">
        <span class="who" id="whoami"></span>
        <button class="ghost mini" id="btnLogout">退出登录</button>
      </div>
      <button class="ghost mini" id="btnExit">退出系统</button>
    </div>
  </div>

  <div id="scr1">
    <div class="banner">
      <b>操作流程：</b>材料登记 → 执行审查 → 查看结果。必须上传本批次“创新型中小企业导出Excel”。材料在本机管理，必要证据页发送至已配置的复核服务。
    </div>

    <div class="card">
      <h2>一、材料登记</h2>
      <div class="drop" id="drop">
        <b>将企业申报材料与本批次企业名单一并导入</b>
        支持按企业分文件夹、合并压缩包，或单独 PDF / Word / 图片文件。企业名单为本批次必需材料。
      </div>
      <div class="row">
        <button class="ghost" id="btnDir">选择文件夹</button>
        <button class="ghost" id="btnZip">选择压缩包</button>
        <button class="ghost" id="btnPdf">选择 PDF</button>
        <button class="ghost" id="btnRoster">上传企业名单Excel（必传）</button>
        <strong id="rosterNote" style="color:#b45309">企业名单Excel（必传）：尚未上传</strong>
        <span class="muted" id="uploadNote">尚未导入材料或名单 Excel</span>
      </div>
      <input type="file" id="fDir" webkitdirectory directory multiple class="hide">
      <input type="file" id="fZip" accept=".zip,.rar,.7z" multiple class="hide">
      <input type="file" id="fPdf" accept=".pdf" multiple class="hide">
      <input type="file" id="fRoster" accept=".xls,.xlsx,.csv" multiple class="hide">
      <div class="files hide" id="fileList"></div>
      <details style="margin-top:16px">
        <summary>材料体积较大时，可直接指定本机文件夹（就地读取，不复制）</summary>
        <div class="row tight">
          <input type="text" id="pathBox" placeholder="例如 D:\申报材料\2026年批次">
          <button class="ghost" id="btnPath">使用该文件夹</button>
        </div>
        <div class="hint">该文件夹一经启用即长期保留；若删除，结果中的「查看原件」将无法定位原件。</div>
      </details>
    </div>

    <div class="card">
      <h2>二、执行审查</h2>
      <div class="row tight">
        <button class="big" id="btnStart" disabled>启动形式审查</button>
        <button class="ghost" id="btnClear" disabled>清空本批次</button>
        <span class="muted" id="startNote"></span>
      </div>
      <div class="hint">首次执行需完成材料文本识别，耗时相对较长；后续批次可复用识别结果。</div>
    </div>

    <div class="card hide" id="lastCard">
      <h2>上一批次审查结果</h2>
      <div class="muted" id="lastInfo"></div>
      <div class="row tight">
        <button class="ghost" id="btnLast">查看上一批次结果</button>
      </div>
    </div>
  </div>

  <div id="scr2" class="hide">
    <div class="card">
      <h2>形式审查执行中<span class="muted" id="runClock"></span></h2>
      <div class="steps" id="steps"></div>
      <div class="runrow">
        <div class="detail" id="detail">正在启动审查服务…</div>
        <div class="eta hide" id="etaBox">
          <span class="etalab" id="etaLab">预计剩余</span>
          <span class="etanum" id="etaNum">--:--</span>
        </div>
      </div>
      <div class="bar"><i id="bar"></i></div>
      <div class="hint" id="barHint"></div>
      <details class="details"><summary>处理详情</summary><pre id="log"></pre></details>
      <div class="err hide" id="runErr"></div>
      <div class="hint" style="margin-top:12px">审查期间请保持应用程序窗口开启。</div>
    </div>
  </div>

  <div id="scr3" class="hide">
    <div class="card">
      <h2 id="resultTitle">审查结果</h2>
      <div class="kpis" id="kpis"></div>
      <div class="row tight">
        <button id="bKanban">查看看板</button>
        <button class="ghost" id="bXlsx">查看汇总表</button>
        <button class="ghost" id="bEv">查看证据页</button>
        <button class="ghost" id="bDir2">打开结果文件夹</button>
        <button class="ghost hide" id="bRetryFailed">补审全部未完成企业</button>
      </div>
      <div class="hint" id="openNote"></div>
      <div class="path" id="runPath"></div>
    </div>
    <div class="card">
      <h2>逐家结论<span class="muted" id="tblNote"></span></h2>
      <table id="tbl">
        <thead><tr>
          <th>企业名称</th><th>企业注册地</th><th>结论</th><th>申请直通</th><th>申报的直通条件</th>
          <th>必备材料项数</th><th>必备材料核对</th><th>缺失/不可用</th><th>待人工确认</th><th>知识产权</th><th>非标材料</th><th>文件</th><th>操作</th>
        </tr></thead>
        <tbody></tbody>
      </table>
    </div>
    <div class="card">
      <div class="row tight">
        <button class="ghost" id="bAgain">处理下一批</button>
        <button class="ghost" id="bRecheck">重新复核本批</button>
        <span class="muted">结果文件已存档，可随时查阅。</span>
      </div>
    </div>
  </div>
</div><script>
const $ = (s) => document.querySelector(s);
const STAGES = [
  {name:'材料接收与登记', from:1, to:1},
  {name:'材料识别与主体核验', from:2, to:4},
  {name:'材料完整性审查', from:5, to:5},
  {name:'审查成果生成', from:6, to:7}
];
let queue = [];
let uploading = false;
let timer = null;
let cur = {};
let curResult = null;

function show(id){
  ['scr1','scr2','scr3'].forEach(function(s){
    document.getElementById(s).classList.toggle('hide', s !== id);
  });
}
function human(n){
  n = n || 0;
  if (n < 1024) return n + ' B';
  if (n < 1048576) return (n / 1024).toFixed(0) + ' KB';
  if (n < 1073741824) return (n / 1048576).toFixed(1) + ' MB';
  return (n / 1073741824).toFixed(2) + ' GB';
}
function esc(s){
  return String(s == null ? '' : s).replace(/[&<>"]/g, function(c){
    return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];
  });
}
function skipName(n){
  return n.indexOf('~$') === 0 || n === '.DS_Store' || n === 'Thumbs.db' || n.charAt(0) === '.';
}

async function entryWalk(entry, prefix, out){
  if (entry.isFile){
    const f = await new Promise(function(res, rej){ entry.file(res, rej); });
    if (!skipName(f.name)) out.push({file: f, rel: prefix + f.name, size: f.size});
    return;
  }
  if (entry.isDirectory){
    const reader = entry.createReader();
    for(;;){
      const batch = await new Promise(function(res, rej){ reader.readEntries(res, rej); });
      if (!batch.length) break;
      for (const e of batch) await entryWalk(e, prefix + entry.name + '/', out);
    }
  }
}

const drop = $('#drop');
function markOver(on){ drop.classList.toggle('over', !!on); }

// 整页都能拖：拖到虚线框外面也算，同时拦掉浏览器「把文件当网页打开」的默认动作
document.addEventListener('dragover', function(e){
  e.preventDefault();
  if (e.dataTransfer){ try { e.dataTransfer.dropEffect = 'copy'; } catch (x){} }
  markOver(true);
});
document.addEventListener('dragleave', function(e){
  if (!e.relatedTarget) markOver(false);
});
document.addEventListener('drop', async function(e){
  e.preventDefault(); markOver(false);
  if (!$('#scr3').classList.contains('hide')){
    $('#openNote').textContent = '如需导入新一批材料，请先点击下方「处理下一批」。';
    $('#bAgain').focus();
    return;
  }
  if (uploading){ $('#startNote').textContent = '正在保存材料，请待保存完成后导入。'; return; }
  const dt = e.dataTransfer;
  const out = [];
  const items = dt ? dt.items : null;
  if (items && items.length && items[0].webkitGetAsEntry){
    const list = [];
    for (const it of items){
      const en = it.webkitGetAsEntry ? it.webkitGetAsEntry() : null;
      if (en) list.push(en);
    }
    for (const en of list) await entryWalk(en, '', out);
  }
  if (!out.length && dt && dt.files){        // 从解压软件里往外拖、或拖的是单个文件
    for (const f of dt.files) if (!skipName(f.name)) out.push({file: f, rel: f.webkitRelativePath || f.name, size: f.size});
  }
  if (!out.length){
    $('#startNote').textContent = '未接收到文件。如从解压软件中拖拽，建议点击「选择压缩包」直接选取该压缩包。';
    return;
  }
  addToQueue(out);
});

$('#btnDir').onclick = function(){ $('#fDir').click(); };
$('#btnZip').onclick = function(){ $('#fZip').click(); };
$('#fDir').onchange = function(e){ addToQueue(pickFromInput(e.target)); };
$('#fZip').onchange = function(e){ addToQueue(pickFromInput(e.target)); };
$('#btnPdf').onclick = function(){ $('#fPdf').click(); };
$('#fPdf').onchange = function(e){ addToQueue(pickFromInput(e.target)); };
$('#btnRoster').onclick = function(){ $('#fRoster').click(); };
$('#fRoster').onchange = function(e){ addToQueue(pickFromInput(e.target)); };

function pickFromInput(input){
  const out = [];
  for (const f of input.files){
    const rel = f.webkitRelativePath || f.name;
    if (!skipName(f.name)) out.push({file: f, rel: rel, size: f.size});
  }
  input.value = '';
  return out;
}

function addToQueue(items){
  if (!items || !items.length) return;
  const seen = {};
  queue.forEach(function(x){ seen[x.rel] = 1; });
  for (const it of items){
    if (!seen[it.rel]) { queue.push(it); seen[it.rel] = 1; }
  }
  renderQueue();
  uploadQueue();
}

function sizeOf(x){ return x.size || (x.file ? x.file.size : 0); }

function queueBytes(a){
  let n = 0;
  (a || queue).forEach(function(x){ n += sizeOf(x); });
  return n;
}

// 这个文件有没有真的存进本机：拖进来的空壳、存失败的都是「未成功保存」
function notSent(x){ return !!(x.file && !x.done); }

let rosterTimer;
function refreshRoster(){
  clearTimeout(rosterTimer);
  rosterTimer = setTimeout(async function(){
    if (uploading) return;
    try {
      const j = await (await fetch('/api/roster')).json();
      $('#rosterNote').textContent = j.ok ? '企业名单Excel已上传：' + j.name + '（' + j.companies + '家）' : (j.msg || '企业名单Excel（必传）：尚未上传');
      $('#rosterNote').style.color = j.ok ? '#15803d' : '#b45309';
    } catch(e){}
  }, 300);
}
function renderQueue(){
  refreshRoster();
  const box = $('#fileList');
  const note = $('#uploadNote');
  if (!queue.length){
    box.classList.add('hide'); box.innerHTML = '';
    note.textContent = '尚未导入材料';
    $('#btnStart').disabled = true; $('#btnClear').disabled = true;
    return;
  }
  box.classList.remove('hide');
  const bad = queue.filter(notSent).length;
  box.innerHTML = queue.map(function(x, i){
    const no = notSent(x);
    return '<div' + (no ? ' class="bad"' : '') + '>'
      + '<span class="fn">' + esc(x.rel) + '</span>'
      + (no ? '<span class="tag">未成功保存</span>' : '')
      + '<span class="sz">' + human(sizeOf(x)) + '</span>'
      + '<button class="del" data-i="' + i + '"' + (uploading ? ' disabled' : '') + '>删除</button></div>';
  }).join('');
  if (!uploading){
    note.textContent = '本批共 ' + queue.length + ' 个文件 · ' + human(queueBytes())
      + (bad ? '（其中 ' + bad + ' 个未成功保存，不参与审查）' : '');
  }
  $('#btnStart').disabled = uploading || !queue.length;
  $('#btnClear').disabled = false;
}

async function delRow(i){
  const it = queue[i];
  if (!it) return;
  if (uploading){ $('#startNote').textContent = '正在保存材料，请待保存完成后删除。'; return; }
  let msg = '';
  try {
    const r = await fetch('/api/remove?rel=' + encodeURIComponent(it.rel), {method: 'POST'});
    const j = await r.json();
    if (j && j.ok === false) msg = j.msg || '删除失败。';
  } catch (e){ msg = '无法连接本机程序。'; }
  if (msg){
    if (!confirm(msg + '\n\n仍要从清单中移除该项吗？（本机文件将保留，审查时仍会计入）')) return;
  }
  queue.splice(i, 1);
  renderQueue();
  if (!queue.length){ $('#startNote').textContent = '本批已清空。'; }
}

$('#fileList').addEventListener('click', function(e){
  const btn = e.target.closest ? e.target.closest('button.del') : null;
  if (!btn) return;
  delRow(parseInt(btn.getAttribute('data-i'), 10));
});

async function loadStaged(){
  try {
    const r = await fetch('/api/staged');
    const j = await r.json();
    if (j && j.items && j.items.length){
      queue = j.items.map(function(x){ return {rel: x.rel, size: x.size, done: true}; });
      renderQueue();
      $('#startNote').textContent = '本机暂存区存有上一批次未处理的材料（' + queue.length + ' 个）：可直接开始，亦可点击各项「删除」移除不需要的材料。';
    }
  } catch (e){}
}

let token = 0;
async function uploadQueue(){
  if (uploading) return false;
  const todo = queue.filter(notSent);
  if (!todo.length){ renderQueue(); return true; }
  uploading = true;
  const mine = ++token;
  renderQueue();
  const note = $('#uploadNote');
  let sent = 0, bytes = 0;
  const failed = [];
  try {
    for (const it of todo){
      if (mine !== token) return false;
      let why = '';
      try {
        const r = await fetch('/api/put?rel=' + encodeURIComponent(it.rel), {method: 'PUT', body: it.file});
        if (!r.ok){
          try { const j = await r.json(); why = (j && j.msg) || ''; } catch (e){}
          if (!why) why = '保存失败（HTTP ' + r.status + '）';
        }
      } catch (e){ why = '无法连接本机程序。'; }
      if (why){
        it.error = why;
        failed.push(it);
      } else {
        it.done = true; it.error = '';
        sent++; bytes += sizeOf(it);
        note.textContent = '正在保存材料 ' + sent + '/' + todo.length + ' 个 · ' + human(bytes);
      }
    }
  } finally {
    uploading = false;
    renderQueue();
  }
  if (failed.length){
    const names = failed.map(function(x){ return x.rel; }).join('、');
    $('#startNote').textContent = '有 ' + failed.length + ' 个文件未成功保存：' + names
      + '（即上方标注「未成功保存」的各项）。本机提示：' + (failed[0].error || '无说明')
      + '　→ 请点击相应「删除」后，使用「选择 PDF／选择压缩包／选择企业名单」重新选择。';
    return false;
  }
  $('#startNote').textContent = '材料校验通过，可启动审查。'
    + (queueBytes() > 200 * 1024 * 1024 ? '（本批次材料较大：本机磁盘将额外占用一份空间，如需节省空间可使用下方「直接读取本机文件夹」）' : '');
  return true;
}

const cacheButton = document.createElement('button');
cacheButton.className = 'ghost'; cacheButton.textContent = '清理识别缓存';
$('#btnClear').parentNode.appendChild(cacheButton);
cacheButton.onclick = async function(){
  if (!confirm('清理后，下次将重新识别材料。确认清理识别缓存？')) return;
  const j = await (await fetch('/api/clear-cache', {method:'POST'})).json();
  $('#startNote').textContent = j.msg || (j.ok ? '识别缓存已清理。' : '清理失败。');
};
$('#btnClear').onclick = async function(){
  if (!confirm('确认清空本批次材料？已生成的审查结果和识别缓存保留。')) return;
  token++;
  await fetch('/api/new-session', {method: 'POST'});
  queue = []; uploading = false;
  renderQueue();
  $('#startNote').textContent = '';
};

$('#btnPath').onclick = async function(){
  const p = $('#pathBox').value.trim();
  if (!p){ $('#startNote').textContent = '请填写文件夹路径。'; return; }
  const r = await fetch('/api/use-path?p=' + encodeURIComponent(p), {method: 'POST'});
  const j = await r.json();
  if (!j.ok){ $('#startNote').textContent = j.msg || '该文件夹不可用。'; return; }
  queue = []; token++; renderQueue();
  $('#startNote').textContent = '已切换为直接读取：' + j.dir + '（' + j.files + ' 个文件）';
  $('#btnStart').disabled = false;
  $('#btnClear').disabled = false;
};

$('#btnStart').onclick = async function(){
  if (uploading){ $('#startNote').textContent = '材料正在保存，请待保存完成后再操作。'; return; }
  $('#btnStart').disabled = true;
  $('#startNote').textContent = '正在校验材料…';
  if (queue.some(notSent)){
    $('#startNote').textContent = '部分文件尚未成功保存，正在重试…';
    await uploadQueue();
  }
  const bad = queue.filter(notSent);
  if (bad.length){
    $('#startNote').textContent = '暂不可开始：清单中有 ' + bad.length + ' 个文件未成功保存（'
      + bad.map(function(x){ return x.rel; }).join('、')
      + '，即显示 0 B 且标注「未成功保存」的各项）。请点击相应「删除」移除后，'
      + '使用「选择 PDF／选择压缩包」重新选择，再点击「启动形式审查」。';
    $('#btnStart').disabled = false;
    return;
  }
  let items = null;
  try {
    const sr = await fetch('/api/staged');
    const sj = await sr.json();
    if (sj && sj.items) items = sj.items;
  } catch (e){}
  if (items && !items.length && queue.length){
    $('#startNote').textContent = '暂不可开始：本机未接收到任何文件。请重新导入材料'
      + '（拖拽至上方虚线框，或点击「选择材料目录／选择压缩包／选择 PDF」）。';
    $('#btnStart').disabled = false;
    return;
  }
  const known = {};
  queue.forEach(function(x){ known[x.rel] = 1; });
  const extra = (items || []).filter(function(x){ return !known[x.rel]; });
  if (extra.length){
    extra.forEach(function(x){ queue.push({rel: x.rel, size: x.size, done: true}); });
    renderQueue();
    $('#startNote').textContent = '本机尚存 ' + extra.length + ' 个未列入清单的文件，'
      + '已补充至上方清单：'
      + extra.map(function(x){ return x.rel + '（' + human(x.size) + '）'; }).join('、')
      + '。上述文件将一并参与审查：如需一并审查，请再次点击「启动形式审查」；'
      + '如不需要，请先点击相应「删除」（或「清空本批次」），再点击「启动形式审查」。';
    $('#btnStart').disabled = false;
    return;
  }
  const roster = await (await fetch('/api/roster')).json();
  if (!roster.ok){ $('#startNote').textContent = roster.msg; $('#btnStart').disabled = false; refreshRoster(); return; }
  $('#startNote').textContent = '';
  const r = await fetch('/api/start', {method: 'POST'});
  const j = await r.json();
  if (!j.ok){
    $('#startNote').textContent = j.msg || '启动失败。';
    $('#btnStart').disabled = false;
    return;
  }
  $('#runErr').classList.add('hide');
  $('#log').textContent = '';
  $('#bar').style.width = '8%';
  show('scr2');
  poll();
};

function stageIndex(step){
  step = step || 1;
  for (let i = 0; i < STAGES.length; i++){
    if (step >= STAGES[i].from && step <= STAGES[i].to) return i;
  }
  return STAGES.length - 1;
}
function stepHtml(cur){
  const si = stageIndex(cur);
  return STAGES.map(function(s, i){
    const cls = i < si ? 'past' : (i === si ? 'on' : '');
    return '<div class="step ' + cls + '"><span class="sn">阶段 ' + (i + 1) + '</span><br>' + esc(s.name) + '</div>';
  }).join('');
}

// ---- 第 3 步的剩余时间：本机每报一次就重新对表，中间每秒自己往下走 ----
let etaLeft = null, etaSynced = 0;
function clockText(sec){
  sec = Math.max(0, Math.round(sec));
  const m = Math.floor(sec / 60), s = sec % 60;
  return m + ':' + (s < 10 ? '0' : '') + s;
}
function paintEta(){
  if (etaLeft == null) return;
  const left = Math.max(0, etaLeft - (Date.now() - etaSynced) / 1000);
  $('#etaLab').textContent = left > 3 ? '预计剩余' : '即将完成';
  $('#etaNum').textContent = clockText(left);
}
setInterval(paintEta, 1000);
function setEta(s){
  const box = $('#etaBox');
  if (s.step !== 3){ box.classList.add('hide'); etaLeft = null; return; }
  box.classList.remove('hide');
  if (s.eta_seconds == null){
    etaLeft = null;                       // 还没测出速度：说清在等什么，别让人以为死机
    box.classList.add('warm');
    if (s.pages_done == null){
      $('#etaLab').textContent = '材料文本识别';
      $('#etaNum').textContent = '正在识别';
    } else {
      $('#etaLab').textContent = '预计剩余';
      $('#etaNum').textContent = '正在估算';
    }
    return;
  }
  box.classList.remove('warm');
  etaLeft = s.eta_seconds;
  etaSynced = Date.now();
  paintEta();
}

function renderRunning(s){
  $('#steps').innerHTML = stepHtml(s.step || 1);
  $('#detail').textContent = s.detail || '正在执行…';
  $('#bar').style.width = (s.percent == null ? 8 : Math.max(2, Math.round(s.percent * 100))) + '%';
  $('#barHint').textContent = s.percent_hint || '';
  $('#runClock').textContent = s.elapsed_text ? '　运行时长 ' + s.elapsed_text : '';
  setEta(s);
  const lg = $('#log');
  const txt = (s.log_tail || []).join('\n');
  if (lg.textContent !== txt){ lg.textContent = txt; lg.scrollTop = lg.scrollHeight; }
}

async function poll(){
  clearTimeout(timer);
  let s;
  try {
    const r = await fetch('/api/state');
    s = await r.json();
  } catch (e){
    timer = setTimeout(poll, 2500);
    return;
  }
  cur = s;
  if (s.phase === 'running'){
    renderRunning(s);
    timer = setTimeout(poll, 1500);
    return;
  }
  if (s.phase === 'done' && s.result && s.result.total){
    renderResult(s.result);
    show('scr3');
    loadLastCard();
    return;
  }
  if (s.phase === 'done'){
    renderRunning(s);
    const box = $('#runErr');
    box.classList.remove('hide');
    box.textContent = '审查已完成，但未生成有效结果。请核对材料后重新执行。';
    $('#btnStart').disabled = false;
    return;
  }
  renderRunning(s);
  const box = $('#runErr');
  box.classList.remove('hide');
  box.textContent = '审查任务执行异常。请重新启动应用程序；如仍无法恢复，请联系系统管理员。';
  box.title = '错误代码：' + s.rc;
  $('#btnStart').disabled = false;
}

function displayVerdict(v){
  v = String(v == null ? '' : v).trim();
  return v.indexOf('放行') >= 0 ? v.replace(/放行/g, '形式审查通过') : v;
}

function kpi(n, t){ return '<div class="kpi"><div class="n">' + n + '</div><div class="t">' + t + '</div></div>'; }

function renderResult(r){
  curResult = r;
  $('#resultTitle').textContent = r.status || '审查结果';
  $('#bRetryFailed').classList.toggle('hide', !r.failed);
  $('#kpis').innerHTML =
      kpi(r.total, '企业总数')
    + kpi('<span style="color:#12a150">' + r.pass + '</span>', '形式审查通过')
    + kpi('<span style="color:#d4380d">' + r.back + '</span>', '退回补正')
    + kpi(r.failed || 0, '审查未完成')
    + kpi(r.direct, '申请直通')
    + kpi('<span style="color:#d48806">' + r.manual + '</span>', '待人工确认条目')
    + kpi('<span style="color:#d48806">' + r.nonstandard + '</span>', '非标材料条目');
  const tb = $('#tbl tbody');
  tb.innerHTML = (r.rows || []).map(function(x){
    const rawV = (x['结论'] || '').trim();
    const v = displayVerdict(rawV);
    const cls = (rawV.indexOf('放行') >= 0 || rawV.indexOf('形式审查通过') >= 0) ? 'ok' : (rawV.indexOf('退回') >= 0 ? 'no' : 'wa');
    return '<tr>'
      + '<td><button class="company-detail" data-company="' + esc(x['企业名称']) + '" title="查看企业审查详情">' + esc(x['企业名称']) + '</button></td>'
      + '<td>' + esc(x['企业注册地'] || '未匹配到名单') + '</td>'
      + '<td><span class="pill ' + cls + '">' + esc(v) + '</span></td>'
      + '<td>' + esc(x['是否申请直通']) + '</td>'
      + '<td>' + esc(x['申报的直通条件']) + '</td>'
      + '<td>' + esc(x['必备材料项数'] == null ? '' : x['必备材料项数']) + '</td>'
      + '<td>' + esc(x['必备材料核对'] == null ? '' : x['必备材料核对']) + '</td>'
      + '<td>' + esc(x['缺失/不可用']) + '</td>'
      + '<td>' + esc(x['待人工确认']) + '</td>'
      + '<td>' + esc(x['知识产权']) + '</td>'
      + '<td>' + esc(x['非标材料']) + '</td>'
      + '<td>' + esc(x['文件数']) + '</td>'
      + '<td><button class="ghost company-materials" data-company="' + esc(x['企业名称']) + '">完整企业资料</button>'
      + (rawV === '审查未完成' ? ' <button class="ghost retry-one" data-company="' + esc(x['企业名称']) + '">单独补审</button>' : '') + '</td>'
      + '</tr>';
  }).join('');
  $('#tblNote').textContent = '　共 ' + r.total + ' 家，已完成 ' + (r.completed == null ? r.total : r.completed) + ' 家，未完成 ' + (r.failed || 0) + ' 家 · 按企业名单 Excel 顺序';
  $('#runPath').textContent = r.run_dir;
  $('#openNote').textContent = '';
}

async function retryFailed(company){
  if (!curResult) return;
  $('#openNote').textContent = '正在启动补审…';
  try {
    const url = '/api/retry-failed?run=' + encodeURIComponent(curResult.run_dir) +
      (company ? '&company=' + encodeURIComponent(company) : '');
    const j = await (await fetch(url, {method:'POST'})).json();
    if (!j.ok){ $('#openNote').textContent = j.msg || '无法启动补审。'; return; }
    $('#runErr').classList.add('hide');
    show('scr2'); poll();
  } catch(e){ $('#openNote').textContent = '无法连接本机程序，请稍后重试。'; }
}
$('#bRetryFailed').onclick = function(){ retryFailed(''); };
$('#tbl').addEventListener('click', function(e){
  const detail = e.target.closest('.company-detail');
  if (detail){ openThing('company', detail.dataset.company); return; }
  const materials = e.target.closest('.company-materials');
  if (materials){ openThing('materials', materials.dataset.company); return; }
  const button = e.target.closest('.retry-one');
  if (button) retryFailed(button.dataset.company);
});

async function openThing(what, company){
  const note = $('#openNote');
  note.textContent = '正在打开…';
  let j = null;
  try {
    const r = await fetch('/api/open?what=' + what + '&run=' + encodeURIComponent(curResult ? curResult.run_dir : '') +
                          (company ? '&company=' + encodeURIComponent(company) : ''),
                          {method: 'POST'});
    try { j = await r.json(); } catch (x) { j = null; }
    if (!j){
      note.textContent = '打开失败：本机程序无响应（' + r.status + '）。请重新启动程序后重试。';
      return;
    }
    note.textContent = j.ok ? ('已打开：' + j.target) : (j.msg || '打开失败。');
  } catch (e){
    note.textContent = '打开失败：无法连接本机程序。请重新启动程序后重试。';
  }
}

$('#bKanban').onclick = function(){ openThing('kanban'); };
$('#bXlsx').onclick = function(){ openThing('xlsx'); };
$('#bEv').onclick = function(){ openThing('evidence'); };
$('#bDir2').onclick = function(){ openThing('folder'); };
$('#btnLast').onclick = async function(){
  try {
    const j = await (await fetch('/api/result')).json();
    if (j.result && j.result.total){ renderResult(j.result); show('scr3'); }
    else { $('#startNote').textContent = '尚未找到可查看的结果。'; }
  } catch(e){ $('#startNote').textContent = '无法读取已有结果，请稍后重试。'; }
};

$('#bAgain').onclick = async function(){
  await fetch('/api/new-session', {method: 'POST'});
  queue = []; token++; uploading = false;
  renderQueue();
  $('#startNote').textContent = '';
  $('#openNote').textContent = '';
  curResult = null;
  show('scr1');
};

$('#bRecheck').onclick = async function(){
  $('#openNote').textContent = '正在重新复核本批材料…';
  const response = await fetch('/api/start?force=1', {method:'POST'});
  const result = await response.json();
  if (!result.ok){ $('#openNote').textContent = result.msg || '无法重新复核。'; return; }
  $('#runErr').classList.add('hide');
  $('#log').textContent = '';
  show('scr2');
  poll();
};

async function loadLastCard(){
  try {
    const r = await fetch('/api/state');
    const s = await r.json();
    const info = s.last_result;
    if (info && info.total){
      $('#lastCard').classList.remove('hide');
      $('#lastInfo').textContent = '上一批次：' + info.run_name + ' · ' + (info.status || '') + ' · ' + info.total + ' 家 · 形式审查通过 ' + info.pass + ' / 退回补正 ' + info.back + ' / 审查未完成 ' + (info.failed || 0);
    } else {
      $('#lastCard').classList.add('hide');
    }
  } catch (e){}
}

(async function boot(){
  loadLastCard();
  let s = null;
  try {
    const r = await fetch('/api/state');
    s = await r.json();
  } catch (e){
    $('#startNote').textContent = '无法连接本机程序，请重新启动程序。';
    return;
  }
  if (s.staged_files){
    $('#btnClear').disabled = false;
    await loadStaged();
  }
  if (s.phase === 'running'){ show('scr2'); poll(); }
  else if (s.phase === 'done' && s.result && s.result.total){ renderResult(s.result); show('scr3'); }
})();

(async function whoami(){
  try{
    const r = await fetch('/api/me');
    const j = await r.json();
    if(j && j.ok && j.user){
      const u = j.user;
      $('#whoami').textContent = '当前用户：' + u.name + '（' + u.user + (u.org ? ' · ' + u.org : '') + '）';
      $('#ubRight').style.display = 'flex';
    }
  }catch(e){}
})();
const _outBtn = $('#btnLogout');
if(_outBtn){ _outBtn.onclick = async function(){
  try { await fetch('/api/logout', {method:'POST'}); } catch(e){}
  location.replace('/login');
}; }
const _exitBtn = $('#btnExit');
if(_exitBtn){ _exitBtn.onclick = async function(){
  if(!confirm('确认退出形式审查系统？')) return;
  try {
    const r = await fetch('/api/exit', {method: 'POST'});
    const j = await r.json();
    if(!j.ok){ alert(j.msg || '当前无法退出。'); return; }
  } catch(e){}
  document.body.innerHTML = '<div style="max-width:620px;margin:80px auto;padding:28px 32px;background:#fff;border:1px solid #e3e9f1;border-radius:14px;color:#1b2430;font:15px/1.7 Microsoft YaHei,sans-serif">系统已退出，可以关闭此窗口。</div>';
  setTimeout(function(){ window.close(); }, 200);
};}

</script>
</body>
</html>
"""

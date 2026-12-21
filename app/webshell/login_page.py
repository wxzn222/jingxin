# -*- coding: utf-8 -*-
"""exe 端的登录页（整页 HTML/CSS/JS 内嵌）。登录走本机服务，本机再转给市级汇总服务器。"""

LOGIN_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>登录 · 武汉市创新型中小企业申报形式审查系统</title>
<style>
:root{--ink:#1b2430;--sub:#5b6b7c;--line:#e3e9f1;--bg:#f4f7fb;--blue:#1668dc;--red:#d4380d}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
     background:linear-gradient(160deg,#eef4ff,#f4f7fb 45%,#f7fbf8);
     color:var(--ink);font:15px/1.65 "Microsoft YaHei","PingFang SC",system-ui,sans-serif}
.box{width:100%;max-width:400px;background:#fff;border:1px solid var(--line);border-radius:16px;
     padding:34px 32px 26px;box-shadow:0 12px 34px rgba(16,32,64,.10);margin:24px}
h1{font-size:22px;margin:0 0 4px}
.sub{color:var(--sub);font-size:13px;margin-bottom:22px}
label{display:block;font-size:13px;color:#41566e;margin:14px 0 6px}
input{width:100%;font:inherit;padding:11px 13px;border:1px solid var(--line);border-radius:10px;color:var(--ink)}
input:focus{outline:none;border-color:#9cc4f5;box-shadow:0 0 0 3px #e8f1ff}
button{width:100%;margin-top:22px;font:inherit;font-size:16px;font-weight:600;border:0;border-radius:10px;
       padding:13px;background:var(--blue);color:#fff;cursor:pointer}
button:hover:not(:disabled){filter:brightness(1.06)}
button:disabled{background:#c9d4e2;cursor:not-allowed}
.err{margin-top:14px;padding:10px 13px;border-radius:10px;background:#fdeeea;border:1px solid #f7cfc2;
     color:#a8330b;font-size:13.5px}
.tip{margin-top:18px;color:var(--sub);font-size:12.5px;text-align:center}
.hide{display:none}
</style>
</head><body>
<div class="box">
  <h1>武汉市创新型中小企业申报形式审查系统</h1>
  <div class="sub">请使用管理员分配的账号登录</div>
  <label for="u">登录名</label>
  <input id="u" autocomplete="username" autofocus>
  <label for="p">密码</label>
  <input id="p" type="password" autocomplete="current-password">
  <button id="go">登 录</button>
  <div id="err" class="err hide"></div>
  <div class="tip">账号由管理员统一开通；如遗忘密码，请联系管理员重置。</div>
</div>
<script>
const $ = function(s){ return document.querySelector(s); };
function showErr(m){ const e=$('#err'); e.textContent=m; e.classList.remove('hide'); }
async function go(){
  const u=$('#u').value.trim(), p=$('#p').value;
  if(!u || !p){ showErr('请填写登录名与密码。'); return; }
  $('#go').disabled = true;
  try{
    const r = await fetch('/api/login', {method:'POST',
      headers:{'Content-Type':'application/json'}, body:JSON.stringify({user:u, pw:p})});
    const j = await r.json();
    if(j.ok){ location.replace('/'); return; }
    showErr(j.msg || '登录失败。');
  }catch(e){
    showErr('无法连接本地审查服务，请重新启动应用程序后重试。');
  }
  $('#go').disabled = false;
}
$('#go').onclick = go;
document.addEventListener('keydown', function(e){ if(e.key==='Enter'){ go(); } });
</script>
</body></html>
"""

(function(){
  'use strict';

  /* ---------- 基础工具 ---------- */
  function appBase(){
    var p = location.pathname || '/';
    if(p.slice(-11) === '/index.html') p = p.slice(0, -10);
    if(p.charAt(p.length - 1) !== '/') p += '/';
    return p;
  }
  var BASE = appBase();
  function $(id){ return document.getElementById(id); }
  function esc(s){
    return String(s == null ? '' : s)
      .replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')
      .replace(/"/g,'&quot;').replace(/'/g,'&#39;');
  }
  function toast(msg){
    var t = $('toast');
    t.textContent = msg;
    t.classList.add('show');
    clearTimeout(window.__toastT);
    window.__toastT = setTimeout(function(){ t.classList.remove('show'); }, 2200);
  }
  function pill(text, cls){ return '<span class="pill ' + cls + '">' + esc(text) + '</span>'; }

  async function api(path, options){
    var opts = Object.assign({cache:'no-store'}, options || {});
    var r = await fetch(BASE + path, opts);
    var text = await r.text();
    var data = null;
    try{ data = text ? JSON.parse(text) : {}; }catch(e){ data = {ok:false, error:text || ('HTTP ' + r.status)}; }
    return {ok:r.ok, status:r.status, data:data};
  }

  /* ---------- 状态 ---------- */
  var hub = null;
  var busy = false;
  var cfgDirty = false;
  var activeTab = 'overview';
  var DEVICE_TABS = ['plugins','assistant','files','logs','processes','system'];
  var PLUGIN_TAB_MAP = { files: 'files', processes: 'procs' };
  var wxLastSig = '';
  var wxBusy = false;
  var wxErrorShown = false;

  var STATE_NAMES = {normal:'待机', clock:'时钟显示中', screen_off:'息屏', offline:'离线'};

  /* ---------- Tab 切换 ---------- */
  function tabFromHash(){
    var h = (location.hash || '').replace(/^#/, '');
    return ['overview','clock','wechat','plugins','assistant','files','logs','processes','system'].indexOf(h) >= 0 ? h : 'overview';
  }
  function switchTab(name, updateHash){
    if(['overview','clock','wechat','plugins','assistant','files','logs','processes','system'].indexOf(name) < 0) name = 'overview';
    var tabBtn = document.querySelector('.tab[data-tab="' + name + '"]');
    if(tabBtn && tabBtn.hidden) name = 'overview';
    activeTab = name;
    document.querySelectorAll('.tab').forEach(function(b){
      var on = b.getAttribute('data-tab') === name;
      b.classList.toggle('active', on);
      b.setAttribute('aria-selected', on ? 'true' : 'false');
      b.tabIndex = on ? 0 : -1;
    });
    document.querySelectorAll('.view').forEach(function(v){
      v.hidden = v.id !== ('view-' + name);
    });
    if(updateHash !== false && location.hash !== '#' + name){
      try{ history.replaceState(null, '', '#' + name); }
      catch(e){ location.hash = name; }
    }
    if(name === 'overview'){
      if(window.XZDevice && window.XZDevice.overview) window.XZDevice.overview();
    }else if(DEVICE_TABS.indexOf(name) >= 0){
      if(window.XZDevice && window.XZDevice.activate) window.XZDevice.activate(name);
    }else if(name === 'wechat'){
      wxRefresh(true);
    }else if(name === 'clock'){
      renderClockStyles();
      loadClockBrightness();
    }
    window.scrollTo({top:0, behavior:'auto'});
  }
  document.querySelectorAll('.tab').forEach(function(b){
    b.addEventListener('click', function(){ switchTab(b.getAttribute('data-tab')); });
  });
  window.addEventListener('hashchange', function(){ switchTab(tabFromHash(), false); });

  function applyPluginTabs(names){
    var has = {};
    (names || []).forEach(function(n){ has[n] = true; });
    Object.keys(PLUGIN_TAB_MAP).forEach(function(tab){
      var btn = document.querySelector('.tab[data-tab="' + tab + '"]');
      if(btn) btn.hidden = !has[PLUGIN_TAB_MAP[tab]];
    });
    if(PLUGIN_TAB_MAP[activeTab] && !has[PLUGIN_TAB_MAP[activeTab]]){
      switchTab('overview');
    }
  }
  async function refreshPluginTabs(){
    try{
      var r = await api('panel/api/plugins');
      var d = (r && r.data) || {};
      if(d && !d.error) applyPluginTabs((d.plugins || []).map(function(p){ return p.name; }));
    }catch(e){}
  }

  /* ---------- 概览渲染 ---------- */
  function renderHub(){
    if(!hub) return;
    var online = !!hub.online;
    var dev = hub.device || {};
    var stylesDoc = hub.styles || {};
    var styles = stylesDoc.styles || [];
    var currentId = dev.style || stylesDoc.current || '';
    var cur = null;
    for(var i = 0; i < styles.length; i++){
      if(styles[i].id === currentId){ cur = styles[i]; break; }
    }

    $('liveDot').classList.toggle('on', online);
    $('brandSub').textContent = online
      ? ('已连接 ' + (hub.xclock_url || '') + ' · 每 3 秒刷新')
      : ('设备离线' + (hub.error ? '：' + hub.error : ''));

    $('stOnline').innerHTML = online ? pill('在线','ok') : pill('离线','bad');
    var charging = !!dev.charging;
    $('stBatt').innerHTML = online
      ? (esc(dev.pct == null ? '--' : dev.pct) + '% ' + (charging ? pill('充电中','warn') : ''))
      : '--';
    $('stWifi').innerHTML = online
      ? (dev.wifi ? pill('已连接','ok') : pill('未连接','bad')) : '--';
    $('stState').innerHTML = online
      ? pill(STATE_NAMES[dev.state] || dev.state || '未知', dev.clock_active ? 'info' : 'ok') : pill('离线','bad');
    $('stStyle').textContent = online ? (dev.style_name || currentId || '--') : '--';

    var mq = hub.mqtt || {};
    if(!mq.enabled){
      $('stMqtt').innerHTML = pill('未启用','warn');
    }else if(mq.connected){
      $('stMqtt').innerHTML = pill('已连接','ok');
    }else if(mq.error){
      $('stMqtt').innerHTML = pill('连接失败','bad') +
        '<span title="' + esc(mq.error) + '" style="font-size:11px;line-height:1.35;color:#fca5a5;font-weight:600">' +
        esc(mq.error) + '</span>';
      $('stMqtt').style.flexWrap = 'wrap';
    }else{
      $('stMqtt').innerHTML = pill('连接中','warn');
    }

    if(cur){
      $('curImg').src = BASE + 'previews/' + encodeURIComponent(cur.id) + '.png?t=' + Math.floor(Date.now() / 30000);
      $('curImg').alt = cur.name + ' 预览';
      $('curName').textContent = cur.name;
      $('curDesc').textContent = cur.desc || '';
    }else{
      $('curImg').removeAttribute('src');
      $('curName').textContent = '未知风格';
      $('curDesc').textContent = online ? '' : '等待设备上线';
    }
    $('curPill').textContent = online ? (dev.clock_active ? '正在显示' : '当前风格') : '离线';

    $('infoUrl').textContent = hub.xclock_url || '--';
    $('infoIdle').textContent = online ? (dev.idle_sec == null ? '--' : dev.idle_sec + ' 秒') : '--';
    $('infoClock').textContent = online ? (dev.clock_sec == null ? '--' : dev.clock_sec + ' 秒') : '--';
    $('infoVoiceEnd').textContent = online ? (dev.voice_end_sec == null ? '--' : dev.voice_end_sec + ' 秒') : '--';
    $('infoEnabled').textContent = online ? (dev.enabled ? '已开启' : '已关闭') : '--';
    $('infoWx').textContent = hub.wx_url ? hub.wx_url.replace(/^https?:\/\//, '') : '--';
    $('infoUpdated').textContent = hub.last_update ? new Date(hub.last_update * 1000).toLocaleTimeString() : '--';
    $('infoError').textContent = hub.error ? ('错误：' + hub.error) : '';

    /* 设备本地页面快捷入口 */
    if(hub.xclock_url){
      var host = hub.device_host || '';
      var links = [];
      links.push('<a href="' + esc(hub.xclock_url) + '" target="_blank" rel="noopener">设备时钟页 :8090</a>');
      if(host) links.push('<a href="http://' + esc(host) + ':8080/" target="_blank" rel="noopener">设备控制页 :8080</a>');
      if(hub.wx_url) links.push('<a href="' + esc(hub.wx_url) + '/" target="_blank" rel="noopener">原版微聊页 :8095</a>');
      $('devLinks').innerHTML = links.join('');
      var panelOpen = $('btnPanelOpen');
      if(panelOpen) panelOpen.href = BASE + 'panel/';
    }

    if(online && !cfgDirty){
      var src = (dev.voice_end_sec != null) ? dev : (hub.styles || {});
      setVal('cfgIdle', src.idle_sec == null ? 30 : src.idle_sec);
      setVal('cfgClock', src.clock_sec == null ? 30 : src.clock_sec);
      setVal('cfgVoiceEnd', src.voice_end_sec == null ? 20 : src.voice_end_sec);
      var ce = $('cfgEnabled'); if(ce) ce.checked = Number(src.enabled == null ? 1 : src.enabled) !== 0;
      var csm = $('cfgSleepMode'); if(csm) csm.checked = Number(src.sleep_mode == null ? 0 : src.sleep_mode) !== 0;
      setVal('cfgSleepSec', src.low_power_sec == null ? 60 : src.low_power_sec);
      var cp = $('cfgPowerSave'); if(cp) cp.checked = Number(src.power_save == null ? 1 : src.power_save) !== 0;
      syncCfgSwitchLabels();
      setVal('cfgPowerPct', src.power_save_pct == null ? 20 : src.power_save_pct);
      var pbRaw = Number(src.power_save_bright == null ? 200 : src.power_save_bright);
      var pbPct = Math.max(1, Math.min(100, Math.round(pbRaw / 9)));
      setVal('cfgPowerBright', pbPct);
      var pbo = $('cfgPowerBrightOut');
      if(pbo) pbo.textContent = (($('cfgPowerBright') || {}).value || pbPct) + '%';
      setVal('cfgPowerClock', src.power_save_clock_sec == null ? 10 : src.power_save_clock_sec);
    }

    renderClockStyles();
  }
  function setVal(id, v){
    var el = $(id);
    if(el && document.activeElement !== el) el.value = v;
  }
  function syncCfgSwitchLabels(){
    var e = $('cfgEnabled'), s = $('cfgSleepMode'), p = $('cfgPowerSave');
    if(e && $('cfgEnabledTxt')) $('cfgEnabledTxt').textContent = e.checked ? '开启' : '关闭';
    if(s && $('cfgSleepModeTxt')) $('cfgSleepModeTxt').textContent = s.checked ? '启用休眠模式' : '关闭休眠模式';
    if(p && $('cfgPowerSaveTxt')) $('cfgPowerSaveTxt').textContent = p.checked ? '开启' : '关闭';
  }
  async function applySleepMode(){
    var cb = $('cfgSleepMode');
    if(!cb) return;
    var val = cb.checked ? 1 : 0;
    try{
      var r = await api('api/config', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({sleep_mode: val})
      });
      if(!r.ok || r.data.ok === false) throw new Error(r.data.error || '保存失败');
      if(hub && hub.device) hub.device.sleep_mode = val;
      toast(val ? '已启用休眠模式' : '已关闭休眠模式（不再自动进入休眠）');
      fetchHub();
    }catch(e){
      cb.checked = !cb.checked;
      syncCfgSwitchLabels();
      toast('切换休眠模式失败：' + e.message);
    }
  }

  /* ---------- 时钟风格 ---------- */
  function renderClockStyles(){
    if(!hub) return;
    var stylesDoc = hub.styles || {};
    var styles = stylesDoc.styles || [];
    var dev = hub.device || {};
    var currentId = dev.style || stylesDoc.current || '';
    $('styleCount').textContent = '共 ' + styles.length + ' 款 · 点击即切换';
    var grid = $('grid');
    grid.innerHTML = '';
    if(!styles.length){
      grid.innerHTML = '<div class="sub" style="grid-column:1/-1;padding:14px">' +
        (hub.online ? '暂无可用风格' : '设备离线，等待设备上线后加载时钟风格…') + '</div>';
      return;
    }
    styles.forEach(function(s){
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'style-card' + (s.id === currentId ? ' active' : '');
      btn.innerHTML = (s.id === currentId ? '<span class="badge">当前</span>' : '') +
        '<img loading="lazy" src="' + BASE + 'previews/' + encodeURIComponent(s.id) + '.png" alt="' + esc(s.name) + '">' +
        '<div class="name">' + esc(s.name) + '</div>' +
        '<div class="desc">' + esc(s.desc || '') + '</div>';
      btn.addEventListener('click', function(){ switchStyle(s.id, s.name); });
      grid.appendChild(btn);
    });
  }

  async function switchStyle(id, name){
    if(busy) return;
    busy = true;
    document.querySelectorAll('.style-card').forEach(function(c){ c.style.pointerEvents = 'none'; });
    try{
      var r = await api('api/style', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({style:id})
      });
      if(!r.ok || r.data.ok === false) throw new Error(r.data.error || '切换失败');
      toast('已切换：' + (name || id));
      await fetchHub();
    }catch(e){
      toast('切换失败：' + e.message);
    }finally{
      busy = false;
      document.querySelectorAll('.style-card').forEach(function(c){ c.style.pointerEvents = ''; });
    }
  }

  async function showNow(){
    if(busy) return;
    busy = true; $('btnShow').disabled = true;
    try{
      var r = await api('api/show', {
        method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'
      });
      if(!r.ok || r.data.ok === false) throw new Error(r.data.error || '请求失败');
      toast('已发送显示时钟指令');
      setTimeout(fetchHub, 900);
    }catch(e){
      toast('显示失败：' + e.message);
    }finally{
      busy = false; $('btnShow').disabled = false;
    }
  }

  /* ---------- 时钟设置 ---------- */
  ['cfgIdle','cfgClock','cfgVoiceEnd','cfgEnabled','cfgSleepMode','cfgSleepSec','cfgPowerSave','cfgPowerPct','cfgPowerBright','cfgPowerClock']
    .forEach(function(id){
      var el = $(id);
      if(!el) return;
      function markDirty(){
        if(id === 'cfgSleepMode'){
          syncCfgSwitchLabels();
          return;
        }
        cfgDirty = true;
        $('cfgHint').textContent = '有未保存的修改';
        if(id === 'cfgEnabled' || id === 'cfgPowerSave') syncCfgSwitchLabels();
      }
      el.addEventListener('input', markDirty);
      el.addEventListener('change', function(){
        markDirty();
        if(id === 'cfgSleepMode') applySleepMode();
      });
    });

  (function initPowerBrightSlider(){
    var sl = $('cfgPowerBright'), out = $('cfgPowerBrightOut');
    if(!sl) return;
    sl.addEventListener('input', function(){ if(out) out.textContent = sl.value + '%'; });
  })();

  async function loadClockBrightness(){
    try{
      var r = await api('panel/api/backlight');
      var d = r.data || {};
      if(r.ok && !d.error && d.brightness != null){
        var b = Number(d.brightness);
        var pct = Math.max(1, Math.min(100, Math.round(b / 9)));
        var sl = $('cfgBrightness'), out = $('cfgBrightnessOut');
        if(sl) sl.value = pct;
        if(out) out.textContent = pct + '%';
      }
    }catch(e){}
  }
  (function initClockBrightness(){
    var sl = $('cfgBrightness'), out = $('cfgBrightnessOut');
    if(!sl) return;
    sl.addEventListener('input', function(){ if(out) out.textContent = sl.value + '%'; });
    sl.addEventListener('change', async function(){
      var pct = Math.max(1, Math.min(100, Number(sl.value) || 1));
      var brightness = Math.max(10, Math.min(900, Math.round(pct * 9)));
      try{
        var r = await api('panel/api/backlight', {
          method:'PUT', headers:{'Content-Type':'application/json'}, body: JSON.stringify({brightness: brightness})
        });
        var d = r.data || {};
        if(r.ok && !d.error){
          var real = d.brightness != null ? Number(d.brightness) : brightness;
          var shown = Math.max(1, Math.min(100, Math.round(real / 9)));
          sl.value = shown; if(out) out.textContent = shown + '%';
          toast('屏幕亮度已调整为 ' + shown + '%');
        }else{
          toast('亮度调整失败：' + (d.error || '未知错误'));
        }
      }catch(e){ toast('亮度调整失败：' + e.message); }
    });
  })();

  async function saveClockConfig(ev){
    if(ev) ev.preventDefault();
    if(busy) return;
    busy = true; $('btnSaveCfg').disabled = true;
    try{
      var payload = {
        idle_sec: Number($('cfgIdle').value),
        clock_sec: Number($('cfgClock').value),
        voice_end_sec: Number($('cfgVoiceEnd').value),
        enabled: $('cfgEnabled').checked ? 1 : 0,
        sleep_mode: $('cfgSleepMode').checked ? 1 : 0,
        low_power_sec: Math.max(5, Math.min(3600, Number($('cfgSleepSec').value) || 60)),
        power_save: $('cfgPowerSave').checked ? 1 : 0,
        power_save_pct: Number($('cfgPowerPct').value),
        power_save_bright: Math.max(10, Math.min(900, Math.round(Number($('cfgPowerBright').value) * 9))),
        power_save_clock_sec: Number($('cfgPowerClock').value)
      };
      var r = await api('api/config', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify(payload)
      });
      if(!r.ok || r.data.ok === false) throw new Error(r.data.error || '保存失败');
      cfgDirty = false;
      $('cfgHint').textContent = '已保存并生效';
      toast('时间设置已保存并生效');
      await fetchHub();
    }catch(e){
      toast('保存失败：' + e.message);
    }finally{
      busy = false; $('btnSaveCfg').disabled = false;
    }
  }
  $('clockCfgForm').addEventListener('submit', saveClockConfig);

  /* ---------- 微聊（设备 wxbridge :8095 代理） ---------- */
  function fmtTs(ts){
    if(!ts || ts.length < 12) return '';
    return ts.slice(4,6) + '-' + ts.slice(6,8) + ' ' + ts.slice(8,10) + ':' + ts.slice(10,12) + ':' + ts.slice(12,14);
  }
  function setWxStatus(ok, text, cls){
    var el = $('wxStatus');
    el.textContent = text;
    el.className = 'pill ' + (cls || (ok ? 'ok' : 'bad'));
  }
  function wxFileUrl(dir, name){
    return BASE + 'api/wechat/files/' + encodeURIComponent(dir) + '/' + encodeURIComponent(name);
  }
  function wxVoiceUrl(name){
    return BASE + 'api/wechat/voice/' + encodeURIComponent(name);
  }
  var WX_NICK_KEY = 'xiaozhi_wx_nick';
  var wxNick = '';
  function wxSanitizeNick(s){
    s = String(s == null ? '' : s).trim();
    s = s.replace(/[^0-9A-Za-z_\-\u0080-\uFFFF]/g, '_').slice(0, 12);
    return s;
  }
  function wxUpdateNick(){
    var el = $('wxNick');
    if(el) el.textContent = '昵称：' + (wxNick || '--');
  }
  function wxEnsureNick(force){
    if(wxNick && !force){ wxUpdateNick(); return; }
    var v = prompt('请输入你的昵称（显示给局域网其他设备，最多 12 个字符）', wxNick || '');
    if(v === null){
      if(!wxNick) wxNick = '访客';
      wxUpdateNick();
      return;
    }
    var n = wxSanitizeNick(v);
    if(!n){
      alert('昵称不能为空，将使用“访客”');
      if(!wxNick) wxNick = '访客';
    }else{
      wxNick = n;
    }
    try{ localStorage.setItem(WX_NICK_KEY, wxNick); }catch(e){}
    wxUpdateNick();
  }
  try{ wxNick = wxSanitizeNick(localStorage.getItem(WX_NICK_KEY) || ''); }catch(e){ wxNick = ''; }
  wxEnsureNick(false);
  function wxSender(it){
    if(it.dir === 'out') return '设备';
    var acc = String(it.account || '');
    if(!acc || acc === 'family') return '家人';
    if(acc === 'me') return '设备';
    return acc;
  }
  function renderWechat(items){
    var list = $('wxList');
    if(!items.length){
      list.innerHTML = '<div class="chat-empty"><strong>暂无微聊消息</strong>在下方输入文字，或发送 AMR 语音，多台局域网设备会共享并显示发送者昵称。</div>';
      return;
    }
    list.innerHTML = '';
    items.forEach(function(it){
      var dir = it.type === 'text' ? 'text' :
                (it.type === 'voice' ? 'voice' :
                (it.type === 'photo' ? 'photo' : 'video'));
      var out = it.dir === 'out';
      var isOwn = it.dir === 'in' && wxNick && String(it.account || '') === wxNick;
      var d = document.createElement('div');
      d.className = 'msg ' + (out ? 'out' : 'in') + (isOwn ? ' mine' : '') + (it.failed ? ' failed' : '');

      var metaExtra = (it.failed ? ' · 未发送' : '');
      var who = wxSender(it);
      var canDel = isOwn;
      if(it.type === 'text'){
        d.appendChild(document.createTextNode(it.text || ''));
        appendMeta(d, who + ' · ' + fmtTs(it.ts) + metaExtra, dir, it.name, canDel);
      }else if(it.type === 'voice'){
        var row = document.createElement('div');
        row.className = 'voice-row';
        var au = document.createElement('audio');
        au.controls = true; au.preload = 'none';
        au.src = wxVoiceUrl(it.name);
        row.appendChild(au);
        d.appendChild(row);
        appendMeta(d, who + ' · ' + fmtTs(it.ts) + ' · ' + Math.round((it.size || 0) / 1024) + 'KB' + metaExtra, dir, it.name, canDel);
      }else if(it.type === 'photo'){
        var img = document.createElement('img');
        img.className = 'media'; img.loading = 'lazy';
        img.src = wxFileUrl('photo', it.name); img.alt = '图片消息';
        d.appendChild(img);
        appendMeta(d, who + ' · ' + fmtTs(it.ts) + metaExtra, dir, it.name, canDel);
      }else if(it.type === 'video'){
        var vid = document.createElement('video');
        vid.className = 'media'; vid.controls = true; vid.preload = 'none';
        vid.src = wxFileUrl('video', it.name);
        d.appendChild(vid);
        appendMeta(d, who + ' · ' + fmtTs(it.ts) + metaExtra, dir, it.name, canDel);
      }else{
        d.appendChild(document.createTextNode('[' + (it.type || '消息') + '] ' + (it.name || '')));
        appendMeta(d, who + ' · ' + fmtTs(it.ts) + metaExtra, dir, it.name, canDel);
      }
      list.appendChild(d);
    });
  }
  function appendMeta(d, text, dir, name, canDel){
    var el = document.createElement('div');
    el.className = 'meta';
    var span = document.createElement('span');
    span.textContent = text;
    el.appendChild(span);
    if(name && canDel){
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'del';
      b.textContent = '删除';
      b.addEventListener('click', function(ev){
        ev.stopPropagation();
        deleteWechatMessage(dir, name);
      });
      el.appendChild(b);
    }
    d.appendChild(el);
  }
  async function deleteWechatMessage(dir, name){
    if(!confirm('确定删除这条微聊消息？只能删除自己发送的消息。')) return;
    try{
      var r = await api('api/wechat/delete?dir=' + encodeURIComponent(dir) + '&name=' + encodeURIComponent(name) + '&account=' + encodeURIComponent(wxNick), {method:'POST'});
      if(!r.ok || r.data.ok === false) throw new Error(r.data.error || ('HTTP ' + r.status));
      wxLastSig = '';
      await wxRefresh(true);
      toast('已删除');
    }catch(e){
      toast('删除失败：' + e.message);
    }
  }

  async function wxRefresh(force){
    var list = $('wxList');
    try{
      var r = await api('api/wechat/messages');
      if(!r.ok || !r.data.ok){
        throw new Error((r.data && r.data.error) || ('HTTP ' + r.status));
      }
      var items = r.data.items || [];
      if(!wxErrorShown){
        $('wxSub').textContent = '与设备原版「微聊」界面实时同步';
      }
      wxErrorShown = false;
      setWxStatus(true, '已连接', 'ok');
      var sig = JSON.stringify(items.map(function(x){
        return [x.type, x.dir, x.name, x.size || 0, x.text || '', x.failed || 0, x.account || ''];
      }));
      if(!force && sig === wxLastSig) return;
      wxLastSig = sig;
      var nearBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 90;
      renderWechat(items);
      if(nearBottom) list.scrollTop = list.scrollHeight;
    }catch(e){
      wxErrorShown = true;
      setWxStatus(false, '未连接', 'bad');
      $('wxSub').textContent = '微聊服务不可用：' + e.message;
      if(!wxLastSig){
        list.innerHTML = '<div class="chat-empty"><strong>微聊服务未连接</strong>' +
          esc(e.message) + '<br>请确认设备端 wxbridge 正在运行（端口 :8095）。</div>';
      }
    }
  }

  async function wxSendText(){
    if(wxBusy) return;
    wxEnsureNick(false);
    var input = $('wxText');
    var t = (input.value || '').trim();
    if(!t){ input.focus(); return; }
    wxBusy = true; $('btnWxSend').disabled = true; input.disabled = true;
    try{
      var r = await api('api/wechat/send_text?account=' + encodeURIComponent(wxNick), {
        method:'POST', headers:{'Content-Type':'text/plain; charset=utf-8'}, body:t
      });
      if(!r.ok || r.data.ok === false) throw new Error(r.data.error || ('HTTP ' + r.status));
      input.value = '';
      $('wxList').scrollTop = $('wxList').scrollHeight;
      await wxRefresh(true);
      var list = $('wxList');
      list.scrollTop = list.scrollHeight;
    }catch(e){
      toast('发送失败：' + e.message);
    }finally{
      wxBusy = false; $('btnWxSend').disabled = false; input.disabled = false; input.focus();
    }
  }

  async function wxSendVoice(){
    if(wxBusy) return;
    wxEnsureNick(false);
    var f = $('wxVoice').files[0];
    if(!f){ toast('请先选择 AMR 语音文件'); return; }
    wxBusy = true; $('btnWxSendVoice').disabled = true;
    try{
      var buf = await f.arrayBuffer();
      var r = await api('api/wechat/send_voice?account=' + encodeURIComponent(wxNick), {
        method:'POST', headers:{'Content-Type':'audio/amr'}, body:buf
      });
      if(!r.ok || r.data.ok === false) throw new Error(r.data.error || ('HTTP ' + r.status));
      $('wxVoice').value = '';
      await wxRefresh(true);
      toast('语音已发送');
    }catch(e){
      toast('发送失败：' + e.message);
    }finally{
      wxBusy = false; $('btnWxSendVoice').disabled = false;
    }
  }

  async function wxClearAll(){
    if(!confirm('确定清空全部微聊历史消息？此操作不可恢复（包括旧的未发送语音）。')) return;
    var pwd = prompt('请输入管理员口令（默认 1234，可在设备 /var/upgrade/wxbridge/admin_pass 修改）');
    if(pwd === null) return;
    try{
      var r = await api('api/wechat/clear?admin=' + encodeURIComponent(pwd), {method:'POST'});
      if(!r.ok || r.data.ok === false) throw new Error(r.data.error || ('HTTP ' + r.status));
      wxLastSig = '';
      await wxRefresh(true);
      toast('已清空 ' + (r.data.removed || 0) + ' 条本地记录');
    }catch(e){
      toast('清空失败：' + e.message);
    }
  }

  $('wxText').addEventListener('keydown', function(e){
    if(e.key === 'Enter' && !e.isComposing) wxSendText();
  });
  $('btnWxSend').addEventListener('click', wxSendText);
  $('btnWxSendVoice').addEventListener('click', wxSendVoice);
  $('btnWxClear').addEventListener('click', wxClearAll);
  if($('btnWxNick')) $('btnWxNick').addEventListener('click', function(){ wxEnsureNick(true); });

  /* ---------- 扫描 / 刷新 / 顶栏按钮 ---------- */
  async function fetchHub(){
    try{
      var r = await api('api/hub');
      if(!r.data || r.data.ok === false) throw new Error((r.data && r.data.error) || '无效响应');
      hub = r.data;
      renderHub();
    }catch(e){
      $('liveDot').classList.remove('on');
      $('brandSub').textContent = '无法连接控制中心服务：' + e.message;
    }
  }
  async function scanDevices(){
    if(busy) return;
    busy = true;
    $('btnScan').disabled = true; $('btnScanTop').disabled = true;
    toast('正在扫描局域网中的设备…');
    try{
      var r = await api('api/scan');
      if(!r.ok || r.data.ok === false) throw new Error(r.data.error || '扫描失败');
      var list = r.data.devices || [];
      if(list.length){
        toast('发现设备：' + list.map(function(x){ return x.ip; }).join(', '));
        await fetchHub();
      }else{
        toast('未发现设备（请确认设备在线且与加载项在同一网段）');
      }
    }catch(e){
      toast('扫描失败：' + e.message);
    }finally{
      busy = false;
      $('btnScan').disabled = false; $('btnScanTop').disabled = false;
    }
  }

  $('btnRefresh').addEventListener('click', function(){
    fetchHub();
    refreshPluginTabs();
    if(window.XZDevice && window.XZDevice.overview) window.XZDevice.overview();
    toast('已刷新');
  });
  $('btnRefreshTop').addEventListener('click', function(){
    fetchHub();
    refreshPluginTabs();
    if(activeTab === 'wechat') wxRefresh(true);
    if(activeTab === 'clock') loadClockBrightness();
    if(activeTab === 'overview' && window.XZDevice && window.XZDevice.overview) window.XZDevice.overview();
    if(DEVICE_TABS.indexOf(activeTab) >= 0 && window.XZDevice && window.XZDevice.refreshActive) window.XZDevice.refreshActive();
    toast('已刷新');
  });
  $('btnScan').addEventListener('click', scanDevices);
  $('btnScanTop').addEventListener('click', scanDevices);
  $('btnShow').addEventListener('click', showNow);
  $('btnGoClock').addEventListener('click', function(){ switchTab('clock'); });
  $('btnGoWechat').addEventListener('click', function(){ switchTab('wechat'); });
  /* ---------- 定时刷新 ---------- */
  setInterval(fetchHub, 3000);
  setInterval(function(){
    if(activeTab === 'wechat' && !document.hidden) wxRefresh(false);
  }, 2000);

  window.XZCore = {
    base: BASE, api: api, toast: toast, esc: esc, $: $, pill: pill,
    getHub: function(){ return hub; },
    getActiveTab: function(){ return activeTab; },
    applyPluginTabs: applyPluginTabs,
    refreshPluginTabs: refreshPluginTabs
  };
  if (window.XZDevice && window.XZDevice.init) window.XZDevice.init(window.XZCore);
  switchTab(tabFromHash(), false);
  refreshPluginTabs();
  fetchHub();
  if(activeTab === 'wechat') wxRefresh(true);
})();

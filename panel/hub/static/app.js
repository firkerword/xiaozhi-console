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
  var historySamples = [];
  var historyFetchAt = 0;

  var STATE_NAMES = {normal:'待机', clock:'时钟显示中', screen_off:'息屏', offline:'离线'};

  /* ---------- Tab 切换 ---------- */
  function tabFromHash(){
    var h = (location.hash || '').replace(/^#/, '');
    return ['overview','clock','music','wechat','plugins','assistant','files','logs','processes','system'].indexOf(h) >= 0 ? h : 'overview';
  }
  function switchTab(name, updateHash){
    if(['overview','clock','music','wechat','plugins','assistant','files','logs','processes','system'].indexOf(name) < 0) name = 'overview';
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
      fetchHistory(true);
    }else if(DEVICE_TABS.indexOf(name) >= 0){
      if(window.XZDevice && window.XZDevice.activate) window.XZDevice.activate(name);
    }else if(name === 'wechat'){
      wxRefresh(true);
    }else if(name === 'clock'){
      renderClockStyles();
      loadClockBrightness();
    }else if(name === 'music'){
      musicRefresh(false);
      miyinLoad();
      musicTfFolderLoad();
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
    document.querySelectorAll('[data-plugin-tab]').forEach(function(el){
      var pname = el.getAttribute('data-plugin-tab');
      el.hidden = !has[pname];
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

  function fmtUptimeBrief(s){
    s = Math.max(0, Number(s || 0));
    var d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
    if(d > 0) return d + '天 ' + h + '小时';
    if(h > 0) return h + '小时 ' + m + '分';
    return m + '分钟';
  }
  function renderServerStatus(){
    var grid = $('srvGrid');
    if(!grid || !hub) return;
    var srv = hub.server || {};
    var met = hub.metrics || {};
    var mq = hub.mqtt || {};
    var lc = srv.lanchat || {};
    var hits = Number(met.preview_hits || 0), misses = Number(met.preview_misses || 0);
    var hitRate = (hits + misses) > 0 ? Math.round(hits * 100 / (hits + misses)) + '%' : '--';
    var mqTxt = mq.enabled ? (mq.connected ? '已连接' : (mq.error ? '连接失败' : '连接中')) : '未启用';
    var mqCls = mq.enabled ? (mq.connected ? 'ok' : 'warn') : '';
    var lat = Number(met.last_latency_ms);
    var items = [
      ['MCP 服务端', ':' + (srv.mcp_port || 8095) + ' · ' + (srv.mcp_tools || 0) + ' 个工具', 'ok'],
      ['局域网微聊中心', (lc.messages != null ? lc.messages : '--') + ' 条消息 · :' + (srv.mcp_port || 8095), 'ok'],
      ['设备轮询缓存', (srv.poll_sec != null ? srv.poll_sec : '--') + ' 秒/次 · 最近 ' + (lat >= 0 ? lat + ' ms' : '--'), lat >= 0 && lat < 800 ? 'ok' : 'warn'],
      ['预览图片缓存', (srv.preview_cache != null ? srv.preview_cache : '--') + ' 张 · 命中率 ' + hitRate, ''],
      ['HA 数据桥接', (hub.ha_bridge ? '已启用' : '未配置') + ' · MQTT ' + mqTxt, hub.ha_bridge ? mqCls : (mqCls || 'warn')],
      ['历史记录', (srv.history_samples || 0) + ' / ' + (srv.history_max || 0) + ' 条 · 每 ' + (srv.history_sample_sec || 60) + ' 秒', ''],
      ['设备请求统计', (met.polls || 0) + ' 次轮询 · ' + (met.errors || 0) + ' 次失败', Number(met.errors || 0) ? 'warn' : 'ok'],
      ['最近同步', hub.last_update ? new Date(hub.last_update * 1000).toLocaleTimeString() : '--', hub.online ? 'ok' : 'bad']
    ];
    grid.innerHTML = items.map(function(it){
      return '<div class="srv-item"><span class="k">' + esc(it[0]) + '</span><span class="v ' + (it[2] || '') + '">' + esc(it[1]) + '</span></div>';
    }).join('');
    var up = $('srvUptime');
    if(up) up.textContent = '服务已运行 ' + fmtUptimeBrief(srv.uptime_s);
  }
  function renderBatteryChart(){
    var box = $('battChart');
    var hint = $('histHint');
    if(!box) return;
    var pts = (historySamples || []).filter(function(p){
      return p && p.pct != null && isFinite(Number(p.pct));
    });
    if(!pts.length){
      if(hint) hint.textContent = '服务端 24 小时记录';
      box.innerHTML = '<div class="chart-empty"><b>--</b><span>暂无历史电量样本，服务端会每分钟自动记录一次</span></div>';
      return;
    }
    var W = 520, H = 176, padL = 34, padR = 14, padT = 15, padB = 26;
    var minT = pts[0].t, maxT = pts[pts.length - 1].t;
    if(maxT - minT < 120) maxT = minT + 120;
    var span = maxT - minT;
    function xOf(t){ return padL + (t - minT) / span * (W - padL - padR); }
    function yOf(v){ return padT + (100 - Math.max(0, Math.min(100, Number(v)))) / 100 * (H - padT - padB); }
    var line = pts.map(function(p, i){
      return (i ? 'L' : 'M') + xOf(p.t).toFixed(1) + ' ' + yOf(p.pct).toFixed(1);
    }).join(' ');
    var area = line + ' L' + xOf(pts[pts.length - 1].t).toFixed(1) + ' ' + (H - padB) + ' L' + xOf(pts[0].t).toFixed(1) + ' ' + (H - padB) + ' Z';
    var grid = [0, 25, 50, 75, 100].map(function(v){
      var y = yOf(v).toFixed(1);
      return '<line x1="' + padL + '" y1="' + y + '" x2="' + (W - padR) + '" y2="' + y + '" stroke="rgba(143,166,196,.16)" stroke-width="1"/>' +
        '<text x="' + (padL - 7) + '" y="' + (Number(y) + 3.5) + '" text-anchor="end" font-size="10" fill="var(--dim)">' + v + '%</text>';
    }).join('');
    var chargeDots = pts.map(function(p){
      if(!p.charging) return '';
      return '<circle cx="' + xOf(p.t).toFixed(1) + '" cy="' + yOf(p.pct).toFixed(1) + '" r="2.6" fill="#fbbf24" stroke="#0b1322" stroke-width="1"/>';
    }).join('');
    var last = pts[pts.length - 1];
    var first = pts[0];
    var svg = '<svg viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="电量趋势图">' +
      '<defs><linearGradient id="battAreaGrad" x1="0" y1="0" x2="0" y2="1">' +
      '<stop offset="0%" stop-color="#5ad6ff" stop-opacity=".32"/><stop offset="100%" stop-color="#5ad6ff" stop-opacity="0"/>' +
      '</linearGradient></defs>' + grid +
      '<path d="' + area + '" fill="url(#battAreaGrad)"/>' +
      '<path d="' + line + '" fill="none" stroke="#5ad6ff" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/>' +
      chargeDots +
      '<circle cx="' + xOf(last.t).toFixed(1) + '" cy="' + yOf(last.pct).toFixed(1) + '" r="4" fill="#5ad6ff" stroke="#07101d" stroke-width="2"/>' +
      '<text x="' + padL + '" y="' + (H - 8) + '" font-size="10" fill="var(--dim)">' + new Date(minT * 1000).toLocaleTimeString([], {hour:'2-digit', minute:'2-digit'}) + '</text>' +
      '<text x="' + (W - padR) + '" y="' + (H - 8) + '" text-anchor="end" font-size="10" fill="var(--dim)">' + new Date(maxT * 1000).toLocaleTimeString([], {hour:'2-digit', minute:'2-digit'}) + '</text>' +
      '</svg>' +
      '<div class="chart-legend"><span>起点 <b>' + Math.round(Number(first.pct)) + '%</b></span>' +
      '<span>最低 <b>' + Math.round(Math.min.apply(null, pts.map(function(p){ return Number(p.pct); }))) + '%</b></span>' +
      '<span>最高 <b>' + Math.round(Math.max.apply(null, pts.map(function(p){ return Number(p.pct); }))) + '%</b></span>' +
      '<span>最新 <b>' + Math.round(Number(last.pct)) + '%</b>' + (last.charging ? ' · 充电中' : '') + '</span></div>';
    box.innerHTML = svg;
    if(hint) hint.textContent = '共 ' + pts.length + ' 条样本 · 黄色点为充电中';
  }
  async function fetchHistory(force){
    if(!force && Date.now() - historyFetchAt < 30000) return;
    historyFetchAt = Date.now();
    try{
      var r = await api('api/history?hours=24');
      if(r && r.ok && r.data && r.data.ok){
        historySamples = r.data.samples || [];
        renderBatteryChart();
      }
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

    renderServerStatus();
    if(activeTab === 'overview') fetchHistory(false);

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
      if($('cfgTopBar')) $('cfgTopBar').checked = Number(src.top_bar == null ? 1 : src.top_bar) !== 0;
      if($('cfgShowWeather')) $('cfgShowWeather').checked = Number(src.show_weather == null ? 1 : src.show_weather) !== 0;
      if($('cfgShowCity')) $('cfgShowCity').checked = Number(src.show_city == null ? 0 : src.show_city) !== 0;
      if($('cfgShowDate')) $('cfgShowDate').checked = Number(src.show_date == null ? 1 : src.show_date) !== 0;
      if($('cfgShowWeekday')) $('cfgShowWeekday').checked = Number(src.show_weekday == null ? 1 : src.show_weekday) !== 0;
      if($('cfgShowBattery')) $('cfgShowBattery').checked = Number(src.show_battery == null ? 1 : src.show_battery) !== 0;
      if($('cfgShowWifi')) $('cfgShowWifi').checked = Number(src.show_wifi == null ? 1 : src.show_wifi) !== 0;
      if($('cfgBottomBar')) $('cfgBottomBar').checked = Number(src.bottom_bar == null ? 1 : src.bottom_bar) !== 0;
      if($('cfgShowLunar')) $('cfgShowLunar').checked = Number(src.show_lunar == null ? 1 : src.show_lunar) !== 0;
      if($('cfgShowSolarTerm')) $('cfgShowSolarTerm').checked = Number(src.show_solar_term == null ? 1 : src.show_solar_term) !== 0;
      if($('cfgShowFestival')) $('cfgShowFestival').checked = Number(src.show_festival == null ? 1 : src.show_festival) !== 0;
      if($('cfgShowFestivalCountdown')) $('cfgShowFestivalCountdown').checked = Number(src.show_festival_countdown == null ? 1 : src.show_festival_countdown) !== 0;
      if($('cfgShowNextAlarm')) $('cfgShowNextAlarm').checked = Number(src.show_next_alarm == null ? 1 : src.show_next_alarm) !== 0;
      if($('cfgTimeFont')) $('cfgTimeFont').value = String(src.time_font == null ? 0 : src.time_font);
      if($('cfgTimeSize')) $('cfgTimeSize').value = String(src.time_size == null ? 0 : src.time_size);
      if($('cfgBottomFontSize')) $('cfgBottomFontSize').value = String(src.bottom_font_size == null ? 0 : src.bottom_font_size);
      if($('cfgCustomBg')) $('cfgCustomBg').value = String(src.custom_bg == null ? 0 : src.custom_bg);
      if($('cfgBoxColor')) $('cfgBoxColor').value = consoleRgb565ToHex(src.box_color == null ? 2247 : src.box_color);
      if($('cfgBoxAlpha')) $('cfgBoxAlpha').value = String(src.box_alpha == null ? 60 : src.box_alpha);
      if($('cfgBoxAlphaOut')) $('cfgBoxAlphaOut').textContent = (($('cfgBoxAlpha') || {}).value || 60) + '%';
      if($('cfgTimeColorFollow')) $('cfgTimeColorFollow').checked = Number(src.time_color == null ? 0 : src.time_color) === 0;
      if($('cfgTimeColor')) $('cfgTimeColor').value = consoleRgb565ToHex(src.time_color || 0xffffff);
      if($('cfgShowSeconds')) $('cfgShowSeconds').checked = Number(src.show_seconds == null ? 0 : src.show_seconds) !== 0;
      syncDisplayUi();
      consoleApplyScheduleState(src);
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
  ['cfgIdle','cfgClock','cfgVoiceEnd','cfgEnabled','cfgSleepMode','cfgSleepSec','cfgPowerSave','cfgPowerPct','cfgPowerBright','cfgPowerClock',
   'cfgTopBar','cfgShowWeather','cfgShowCity','cfgShowDate','cfgShowWeekday','cfgShowBattery','cfgShowWifi',
   'cfgBottomBar','cfgShowLunar','cfgShowSolarTerm','cfgShowFestival','cfgShowFestivalCountdown','cfgShowNextAlarm',
   'cfgTimeFont','cfgTimeSize','cfgBottomFontSize','cfgTimeColorFollow','cfgTimeColor','cfgShowSeconds','cfgCustomBg','cfgBoxColor','cfgBoxAlpha']
    .forEach(function(id){
      var el = $(id);
      if(!el) return;
      function markDirty(){
        if(id === 'cfgSleepMode'){
          syncCfgSwitchLabels();
          return;
        }
        setCfgDirty(true);
        if(id === 'cfgBoxAlpha' && $('cfgBoxAlphaOut')) $('cfgBoxAlphaOut').textContent = $('cfgBoxAlpha').value + '%';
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

  function consoleRgb565ToHex(v){
    v = Number(v || 0);
    var r = (v >> 11) & 31, g = (v >> 5) & 63, b = v & 31;
    r = Math.round(r * 255 / 31); g = Math.round(g * 255 / 63); b = Math.round(b * 255 / 31);
    return '#' + [r,g,b].map(function(x){ return ('0' + x.toString(16)).slice(-2); }).join('');
  }
  function consoleHexToRgb565(hex){
    var m = /^#?([0-9a-f]{6})$/i.exec(String(hex || '').trim());
    if(!m) return 0xffffff;
    var n = parseInt(m[1], 16);
    var r = Math.round(((n >> 16) & 255) * 31 / 255);
    var g = Math.round(((n >> 8) & 255) * 63 / 255);
    var b = Math.round((n & 255) * 31 / 255);
    return (r << 11) | (g << 5) | b;
  }
  function setCfgDirty(dirty){
    cfgDirty = !!dirty;
    var cancelBtn = $('btnCancelCfg');
    if(cancelBtn) cancelBtn.disabled = !cfgDirty;
    if($('cfgHint')) $('cfgHint').textContent = cfgDirty ? '有未保存的修改' : '修改后点击保存，设备立即生效';
  }
  (function initCancelCfg(){
    var btn = $('btnCancelCfg');
    if(!btn) return;
    btn.addEventListener('click', async function(){
      if(!cfgDirty || busy) return;
      setCfgDirty(false);
      await fetchHub();
      syncCfgSwitchLabels();
      syncDisplayUi();
      toast('已取消未保存的修改');
    });
  })();
  function syncDisplayUi(){
    function setDis(id, on){
      var el = $(id);
      if(!el) return;
      el.style.opacity = on ? '' : '0.45';
      el.style.pointerEvents = on ? '' : 'none';
      el.querySelectorAll('input,select').forEach(function(x){ x.disabled = !on; });
    }
    var top = $('cfgTopBar') ? $('cfgTopBar').checked : true;
    var wx = $('cfgShowWeather') ? $('cfgShowWeather').checked : true;
    ['cfgWrapShowWeather','cfgWrapShowDate','cfgWrapShowWeekday','cfgWrapShowBattery','cfgWrapShowWifi'].forEach(function(id){ setDis(id, top); });
    setDis('cfgWrapShowCity', top && wx);
    var bot = $('cfgBottomBar') ? $('cfgBottomBar').checked : true;
    var fest = $('cfgShowFestival') ? $('cfgShowFestival').checked : true;
    ['cfgWrapShowLunar','cfgWrapShowSolarTerm','cfgWrapShowFestival','cfgWrapShowNextAlarm'].forEach(function(id){ setDis(id, bot); });
    setDis('cfgWrapShowFestivalCountdown', bot && fest);
    var follow = $('cfgTimeColorFollow') ? $('cfgTimeColorFollow').checked : true;
    if($('cfgTimeColorTxt')) $('cfgTimeColorTxt').textContent = follow ? '跟随主题' : '自定义';
    var curCol = ($('cfgTimeColor') ? String($('cfgTimeColor').value || '') : '').toLowerCase();
    document.querySelectorAll('.time-color-swatch').forEach(function(sb){
      var act = sb.dataset.follow ? follow : (!follow && String(sb.dataset.color || '').toLowerCase() === curCol);
      sb.style.outline = act ? '2px solid #5ad6ff' : 'none';
      sb.style.outlineOffset = act ? '2px' : '0';
    });
    if($('cfgTopBarTxt')) $('cfgTopBarTxt').textContent = top ? '显示' : '关闭';
    if($('cfgBottomBarTxt')) $('cfgBottomBarTxt').textContent = bot ? '显示' : '关闭';
  }
  ['cfgTopBar','cfgShowWeather','cfgBottomBar','cfgShowFestival','cfgTimeColorFollow'].forEach(function(id){
    var el = $(id);
    if(!el) return;
    el.addEventListener('change', syncDisplayUi);
  });
  document.querySelectorAll('.time-color-swatch').forEach(function(btn){
    btn.addEventListener('click', function(){
      if(this.dataset.follow){
        if($('cfgTimeColorFollow')) $('cfgTimeColorFollow').checked = true;
      } else {
        if($('cfgTimeColorFollow')) $('cfgTimeColorFollow').checked = false;
        if($('cfgTimeColor') && this.dataset.color) $('cfgTimeColor').value = this.dataset.color;
      }
      setCfgDirty(true);
      syncDisplayUi();
    });
  });
  if($('cfgTimeColor')) $('cfgTimeColor').addEventListener('input', function(){
    if($('cfgTimeColorFollow')) $('cfgTimeColorFollow').checked = false;
    syncDisplayUi();
  });
  async function saveClockConfig(ev){
    if(ev) ev.preventDefault();
    if(busy) return;
    busy = true; $('btnSaveCfg').disabled = true;
    try{
      var schedItems = consoleCollectScheduleItems();
      var payload = {
        idle_sec: Number($('cfgIdle').value),
        clock_sec: Number($('cfgClock').value),
        voice_end_sec: Number($('cfgVoiceEnd').value),
        enabled: $('cfgEnabled').checked ? 1 : 0,
        sleep_mode: $('cfgSleepMode').checked ? 1 : 0,
        low_power_sec: Math.max(0, Math.min(3600, Number($('cfgSleepSec').value) || 0)),
        power_save: $('cfgPowerSave').checked ? 1 : 0,
        power_save_pct: Number($('cfgPowerPct').value),
        power_save_bright: Math.max(10, Math.min(900, Math.round(Number($('cfgPowerBright').value) * 9))),
        power_save_clock_sec: Number($('cfgPowerClock').value),
        top_bar: $('cfgTopBar').checked ? 1 : 0,
        show_weather: $('cfgShowWeather').checked ? 1 : 0,
        show_city: $('cfgShowCity').checked ? 1 : 0,
        show_date: $('cfgShowDate').checked ? 1 : 0,
        show_weekday: $('cfgShowWeekday').checked ? 1 : 0,
        show_battery: $('cfgShowBattery').checked ? 1 : 0,
        show_wifi: $('cfgShowWifi').checked ? 1 : 0,
        bottom_bar: $('cfgBottomBar').checked ? 1 : 0,
        show_lunar: $('cfgShowLunar').checked ? 1 : 0,
        show_solar_term: $('cfgShowSolarTerm').checked ? 1 : 0,
        show_festival: $('cfgShowFestival').checked ? 1 : 0,
        show_festival_countdown: $('cfgShowFestivalCountdown').checked ? 1 : 0,
        show_next_alarm: $('cfgShowNextAlarm').checked ? 1 : 0,
        time_font: Number($('cfgTimeFont').value) || 0,
        time_color: $('cfgTimeColorFollow').checked ? 0 : consoleHexToRgb565($('cfgTimeColor').value),
        time_size: Number($('cfgTimeSize').value) || 0,
        show_seconds: $('cfgShowSeconds').checked ? 1 : 0,
        bottom_font_size: Number($('cfgBottomFontSize').value) || 0,
        custom_bg: Number($('cfgCustomBg').value) || 0,
        box_color: consoleHexToRgb565($('cfgBoxColor').value),
        box_alpha: Math.max(0, Math.min(100, Number($('cfgBoxAlpha').value) || 0)),
        schedule_enabled: $('schedEnabled').checked ? 1 : 0,
        schedule_items: schedItems
      };
      var r = await api('api/config', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify(payload)
      });
      if(!r.ok || r.data.ok === false) throw new Error(r.data.error || '保存失败');
      setCfgDirty(false);
      $('cfgHint').textContent = '已保存并生效';
      toast('时间设置已保存并生效');
      await fetchHub();
    }catch(e){
      toast('保存失败：' + e.message);
    }finally{
      busy = false; $('btnSaveCfg').disabled = false;
    }
  }

  /* ---------- 定时切换时钟 ---------- */
  function consoleParseSchedItems(str){
    if(!str) return [];
    return String(str).split(';').filter(function(s){ return s.length > 0; }).map(function(seg){
      var p = seg.split(',');
      return { time: p[0] || '07:00', style: p[1] || 'forest' };
    });
  }
  function consoleSchedHint(dirty){
    var h = $('schedHint');
    if(!h) return;
    var rows = document.querySelectorAll('#schedRows .sched-row');
    h.textContent = dirty ? '有未保存的修改' : ('共 ' + rows.length + ' 条；最多 8 条；关闭总开关时全部不生效');
  }
  function consoleAddSchedRow(time, style){
    var box = $('schedRows');
    if(!box) return;
    if(box.children.length >= 8){ toast('最多添加 8 条定时'); return; }
    var styles = (hub && hub.styles && hub.styles.styles) || [];
    var row = document.createElement('div');
    row.className = 'sched-row';
    row.style.cssText = 'display:flex;gap:8px;align-items:center;flex-wrap:wrap';
    var ti = document.createElement('input');
    ti.type = 'time'; ti.className = 'sched-time'; ti.value = time || '07:00';
    ti.style.cssText = 'width:130px;height:38px;background:rgba(6,11,21,.75);border:1px solid var(--line);color:var(--txt);border-radius:10px;padding:0 10px;font-size:13px';
    var se = document.createElement('select');
    se.className = 'sched-style dev-select';
    se.style.cssText = 'flex:1;min-width:140px;max-width:240px;height:38px';
    styles.forEach(function(s){
      var o = document.createElement('option');
      o.value = s.id; o.textContent = s.name;
      se.appendChild(o);
    });
    if(style) se.value = style;
    var del = document.createElement('button');
    del.type = 'button'; del.className = 'btn ghost'; del.textContent = '删除';
    del.style.cssText = 'height:38px;padding:0 12px';
    ti.addEventListener('input', function(){ setCfgDirty(true); consoleSchedHint(true); });
    se.addEventListener('change', function(){ setCfgDirty(true); consoleSchedHint(true); });
    del.addEventListener('click', function(){ row.remove(); setCfgDirty(true); consoleSchedHint(true); });
    row.appendChild(ti); row.appendChild(se); row.appendChild(del);
    box.appendChild(row);
  }
  function consoleApplyScheduleState(src){
    if(!$('schedEnabled')) return;
    $('schedEnabled').checked = Number(src.schedule_enabled == null ? 0 : src.schedule_enabled) !== 0;
    if($('schedEnabledTxt')) $('schedEnabledTxt').textContent = $('schedEnabled').checked ? '启用' : '关闭';
    var box = $('schedRows');
    if(box){
      box.innerHTML = '';
      consoleParseSchedItems(src.schedule_items || '').forEach(function(it){ consoleAddSchedRow(it.time, it.style); });
    }
    consoleSchedHint(false);
  }
  function consoleCollectScheduleItems(){
    var rows = document.querySelectorAll('#schedRows .sched-row');
    var arr = [], seen = {};
    for(var i = 0; i < rows.length; i++){
      var t = rows[i].querySelector('.sched-time').value;
      var s = rows[i].querySelector('.sched-style').value;
      if(!/^\d{2}:\d{2}$/.test(t)) throw new Error('时间格式应为 HH:MM');
      if(seen[t]) throw new Error('时间不能重复: ' + t);
      seen[t] = 1;
      arr.push(t + ',' + s);
    }
    return arr.join(';');
  }
  if($('schedEnabled')) $('schedEnabled').addEventListener('change', function(){
    if($('schedEnabledTxt')) $('schedEnabledTxt').textContent = this.checked ? '启用' : '关闭';
    setCfgDirty(true); consoleSchedHint(true);
  });
  if($('btnSchedAdd')) $('btnSchedAdd').addEventListener('click', function(){
    var styles = (hub && hub.styles && hub.styles.styles) || [];
    consoleAddSchedRow('07:00', styles.length ? styles[0].id : 'forest');
    setCfgDirty(true); consoleSchedHint(true);
  });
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

  /* ---------- 主题切换 ---------- */
  (function initTheme(){
    function applyTheme(mode){
      var light = (mode === 'light');
      document.documentElement.setAttribute('data-theme', light ? 'light' : 'dark');
      var lbl = $('themeLabel');
      if(lbl) lbl.textContent = light ? '亮色主题' : '暗色主题';
      try{ localStorage.setItem('xiaozhi_console_theme', light ? 'light' : 'dark'); }catch(e){}
    }
    var saved = 'dark';
    try{ saved = localStorage.getItem('xiaozhi_console_theme') || 'dark'; }catch(e){}
    applyTheme(saved);
    if($('btnTheme')) $('btnTheme').addEventListener('click', function(){
      var cur = document.documentElement.getAttribute('data-theme') === 'light' ? 'dark' : 'light';
      applyTheme(cur);
      toast(cur === 'light' ? '已切换到亮色主题' : '已切换到暗色主题');
    });
  })();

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
    if($('btnScan')) $('btnScan').disabled = true;
    $('btnScanTop').disabled = true;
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
      if($('btnScan')) $('btnScan').disabled = false;
      $('btnScanTop').disabled = false;
    }
  }

  if($('btnRefresh')) $('btnRefresh').addEventListener('click', function(){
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
    if(activeTab === 'music'){ musicRefresh(false); miyinLoad(); musicTfFolderLoad(); }
    if(activeTab === 'overview' && window.XZDevice && window.XZDevice.overview) window.XZDevice.overview();
    if(DEVICE_TABS.indexOf(activeTab) >= 0 && window.XZDevice && window.XZDevice.refreshActive) window.XZDevice.refreshActive();
    toast('已刷新');
  });
  if($('btnScan')) $('btnScan').addEventListener('click', scanDevices);
  $('btnScanTop').addEventListener('click', scanDevices);
  $('btnShow').addEventListener('click', showNow);
  if($('btnQuickShow')) $('btnQuickShow').addEventListener('click', showNow);
  if($('btnQuickRefresh')) $('btnQuickRefresh').addEventListener('click', function(){
    fetchHub();
    refreshPluginTabs();
    if(window.XZDevice && window.XZDevice.overview) window.XZDevice.overview();
    toast('已刷新');
  });
  document.querySelectorAll('[data-goto-tab]').forEach(function(b){
    b.addEventListener('click', function(){ switchTab(b.getAttribute('data-goto-tab')); });
  });
  if($('btnHubRefresh')) $('btnHubRefresh').addEventListener('click', async function(){
    var btn = this;
    btn.disabled = true; btn.textContent = '同步中…';
    try{
      var r = await api('api/refresh', {method:'POST'});
      if(!r.ok || (r.data && r.data.ok === false)) throw new Error((r.data && r.data.error) || '同步失败');
      hub = r.data;
      renderHub();
      await fetchHistory(true);
      if(window.XZDevice && window.XZDevice.overview) window.XZDevice.overview();
      toast('设备状态已同步到服务端缓存');
    }catch(e){ toast('同步失败：' + e.message); }
    finally{ btn.disabled = false; btn.textContent = '立即同步设备'; }
  });
  if($('btnPreviewClear')) $('btnPreviewClear').addEventListener('click', async function(){
    var btn = this;
    btn.disabled = true;
    try{
      var r = await api('api/hub/cache/clear', {method:'POST'});
      if(!r.ok || !r.data || !r.data.ok) throw new Error((r.data && r.data.error) || '清理失败');
      toast('已清理 ' + (r.data.cleared || 0) + ' 个预览缓存');
      await fetchHub();
    }catch(e){ toast('清理失败：' + e.message); }
    finally{ btn.disabled = false; }
  });
  /* ---------- 歌曲库（HA 存歌，设备按需拉取） ---------- */
  var musicSongs = [];
  var musicUploading = false;
  var musicPlayer = { id: '', title: '', pos: 0, duration: 0, playing: false, paused: false, online: false, volume: 80, lastVolume: 80, seeking: false, volumeDragging: false, busy: false, polling: false, timer: null, error: '', mode: 'order', queueSig: '' };
  var musicModeLabels = { order: '顺序播放', random: '随机播放', repeat: '列表循环', one: '单曲循环' };
  var musicSearchResults = [];
  var musicSearching = false;
  var musicFavBusy = '';
  var musicSearchDone = false;
  var musicImporting = false;
  var musicImportStop = false;
  function musicFmtSize(n){
    n = Number(n || 0);
    if(n >= 1024 * 1024) return (n / 1024 / 1024).toFixed(2) + ' MB';
    if(n >= 1024) return (n / 1024).toFixed(0) + ' KB';
    return n + ' B';
  }
  function musicFmtDur(sec){
    sec = Math.round(Number(sec || 0));
    if(!sec) return '--';
    return Math.floor(sec / 60) + ':' + ('0' + (sec % 60)).slice(-2);
  }
  function musicClock(sec){
    sec = Math.max(0, Math.floor(Number(sec || 0)));
    if(!isFinite(sec)) sec = 0;
    return Math.floor(sec / 60) + ':' + ('0' + (sec % 60)).slice(-2);
  }
  function musicSongById(id){
    for(var i = 0; i < musicSongs.length; i++){ if(musicSongs[i].id === id) return musicSongs[i]; }
    return null;
  }
  function musicSongIndex(id){
    for(var i = 0; i < musicSongs.length; i++){ if(musicSongs[i].id === id) return i; }
    return -1;
  }
  function musicPlayerSyncRows(){
    var playing = !!(musicPlayer.id && musicPlayer.playing && !musicPlayer.paused);
    var paused = !!(musicPlayer.id && musicPlayer.paused);
    document.querySelectorAll('[data-music-play]').forEach(function(btn){
      var rid = btn.getAttribute('data-music-play');
      var cur = rid === musicPlayer.id;
      var row = btn.closest('.music-row');
      if(row){
        row.classList.toggle('is-current', cur);
        row.classList.toggle('is-playing', cur && playing);
      }
      btn.textContent = cur ? (playing ? '暂停' : (paused ? '继续播放' : '播放')) : '播放';
    });
  }
  function musicPlayerUpdateTime(){
    var cur = Math.max(0, Number(musicPlayer.pos || 0));
    var dur = Math.max(0, Number(musicPlayer.duration || 0));
    if($('mpSeek') && !musicPlayer.seeking){
      $('mpSeek').value = dur > 0 ? Math.round(Math.min(cur, dur) / dur * 1000) : 0;
    }
    if($('mpCur')) $('mpCur').textContent = musicClock(cur);
    if($('mpDur')) $('mpDur').textContent = dur > 0 ? musicClock(dur) : '0:00';
  }
  function musicPlayerRender(){
    var song = musicPlayer.id ? musicSongById(musicPlayer.id) : null;
    var hasCurrent = !!(musicPlayer.id || musicPlayer.title);
    var playing = !!(musicPlayer.playing && !musicPlayer.paused);
    if($('mpTitle')){
      $('mpTitle').textContent = musicPlayer.online
        ? (song ? song.title : (musicPlayer.title || '未选择歌曲'))
        : '设备未连接';
    }
    if($('mpSub')){
      if(!musicPlayer.online){
        $('mpSub').textContent = musicPlayer.error || '请检查设备是否在线、是否休眠';
      }else if(!hasCurrent){
        $('mpSub').textContent = musicSongs.length ? '在下方歌曲列表点击「播放」，由智伴设备播放' : '歌曲库为空，请先上传歌曲';
      }else{
        var parts = [];
        if(song){
          var idx = musicSongIndex(song.id);
          parts.push((idx + 1) + ' / ' + musicSongs.length);
          parts.push((song.source === 'free' || song.source === 'miyin') ? '在线缓存' : '本地上传');
          if(song.singer) parts.push(song.singer);
          parts.push(musicFmtSize(song.size));
        }
        parts.push(playing ? '智伴播放中' : (musicPlayer.paused ? '已暂停' : '已停止'));
        $('mpSub').textContent = parts.join(' · ');
      }
    }
    if($('mpToggle')){
      $('mpToggle').disabled = !musicPlayer.online || musicPlayer.busy || (!musicPlayer.id && !musicSongs.length);
      $('mpToggle').classList.toggle('is-playing', playing);
      $('mpToggle').title = playing ? '暂停' : '播放';
    }
    if($('mpPrev')) $('mpPrev').disabled = !musicPlayer.online || musicPlayer.busy || !musicSongs.length;
    if($('mpNext')) $('mpNext').disabled = !musicPlayer.online || musicPlayer.busy || !musicSongs.length;
    if($('mpStop')) $('mpStop').disabled = !musicPlayer.online || musicPlayer.busy || !hasCurrent;
    var vol = Math.max(0, Math.min(100, Math.round(Number(musicPlayer.volume || 0))));
    if($('mpMute')) $('mpMute').classList.toggle('is-muted', vol <= 0);
    if($('mpVolume') && !musicPlayer.volumeDragging) $('mpVolume').value = vol;
    if($('mpVolTxt')) $('mpVolTxt').textContent = vol + '%';
    document.querySelectorAll('[data-mp-mode]').forEach(function(btn){
      btn.classList.toggle('active', btn.getAttribute('data-mp-mode') === (musicPlayer.mode || 'order'));
      btn.disabled = !musicPlayer.online || musicPlayer.busy;
    });
    if($('mpModeHint')) $('mpModeHint').textContent = '当前：' + (musicModeLabels[musicPlayer.mode] || musicModeLabels.order);
    musicPlayerUpdateTime();
    musicPlayerSyncRows();
    musicQueueRender();
  }
  function musicQueueRender(){
    var box = $('mpQueueList');
    if(!box) return;
    if($('mpQueueHint')){
      $('mpQueueHint').textContent = musicSongs.length
        ? ('共 ' + musicSongs.length + ' 首 · 收藏优先' + (musicSongs.length > 5 ? ' · 上下滑动查看' : ''))
        : '歌曲库为空';
    }
    var sig = musicSongs.map(function(s){ return s.id; }).join(',') + '|' + (musicPlayer.id || '') + '|' + (musicPlayer.title || '') + '|' + (musicPlayer.playing ? '1' : '0') + '|' + (musicPlayer.paused ? '1' : '0');
    if(sig === musicPlayer.queueSig) return;
    musicPlayer.queueSig = sig;
    var prevScroll = box.scrollTop || 0;
    if(!musicSongs.length){
      box.innerHTML = '<div class="hint">歌曲库为空，请先上传歌曲；设备也可播放 TF 卡本地歌曲。</div>';
      box.scrollTop = 0;
      return;
    }
    box.innerHTML = musicSongs.map(function(s, i){
      var cur = musicPlayer.id ? (s.id === musicPlayer.id) : (!musicPlayer.title ? false : s.title === musicPlayer.title);
      var isPlaying = cur && musicPlayer.playing && !musicPlayer.paused;
      var meta = [];
      if(s.singer) meta.push(s.singer);
      meta.push(musicFmtDur(s.duration));
      if(s.favorite) meta.push('★ 收藏');
      var state = isPlaying ? '播放中' : (cur ? (musicPlayer.paused ? '已暂停' : '已停止') : '');
      return '<div class="mp-queue-row' + (cur ? ' is-current' : '') + (isPlaying ? ' is-playing' : '') + '">' +
        '<button class="mp-queue-pick" type="button" data-mp-queue="' + esc(s.id) + '" title="播放这首歌">' +
          '<span class="mp-queue-idx">' + (i + 1) + '</span>' +
          '<span class="mp-queue-main">' +
            '<span class="mp-queue-title">' + (s.favorite ? '★ ' : '') + esc(s.title || '') + '</span>' +
            '<span class="mp-queue-meta">' + esc(meta.join(' · ')) + '</span>' +
          '</span>' +
          '<span class="mp-queue-state">' + state + '</span>' +
        '</button>' +
      '</div>';
    }).join('');
    box.scrollTop = prevScroll;
  }
  async function musicPlayerPoll(){
    if(musicPlayer.polling) return;
    musicPlayer.polling = true;
    try{
      var r = await api('panel/api/music/device/status');
      var d = r.data || {};
      if(!r.ok || d.ok === false){
        throw new Error(d.error || ('HTTP ' + r.status));
      }
      if(d.online === false){
        musicPlayer.online = false;
        musicPlayer.error = d.error || '设备未连接';
        musicPlayer.playing = false;
        musicPlayer.paused = false;
        musicPlayer.id = '';
        musicPlayer.title = '';
      }else{
        musicPlayer.online = true;
        musicPlayer.error = '';
        if(d.mode && musicModeLabels[d.mode]) musicPlayer.mode = d.mode;
        if(typeof d.volume === 'number' && !musicPlayer.volumeDragging){
          musicPlayer.volume = d.volume;
          if(d.volume > 0) musicPlayer.lastVolume = d.volume;
        }
        var isSong = !!d.song || !!d.library_id;
        if(isSong || d.playing){
          musicPlayer.id = d.id || '';
          musicPlayer.title = d.title || '';
          musicPlayer.playing = !!d.playing;
          musicPlayer.paused = !!d.paused;
          musicPlayer.pos = Math.max(0, Number(d.pos || 0));
          musicPlayer.duration = Math.max(0, Number(d.duration || 0));
        }else{
          musicPlayer.id = '';
          musicPlayer.title = d.title || '';
          musicPlayer.playing = !!d.playing;
          musicPlayer.paused = !!d.paused;
          musicPlayer.pos = Math.max(0, Number(d.pos || 0));
          musicPlayer.duration = Math.max(0, Number(d.duration || 0));
        }
      }
    }catch(e){
      musicPlayer.online = false;
      musicPlayer.error = (e && e.message) || '设备未连接';
      musicPlayer.playing = false;
      musicPlayer.paused = false;
    }finally{
      musicPlayer.polling = false;
      musicPlayerRender();
    }
  }
  async function musicDeviceCommand(action, extra){
    if(musicPlayer.busy) return;
    if(!musicPlayer.online){
      toast('智伴设备未连接，无法控制播放');
      musicPlayerRender();
      return;
    }
    musicPlayer.busy = true;
    musicPlayerRender();
    try{
      var payload = {action: action};
      if(extra){ for(var k in extra){ if(Object.prototype.hasOwnProperty.call(extra, k)) payload[k] = extra[k]; } }
      var r = await api('panel/api/music/device/command', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(payload)});
      var d = r.data || {};
      if(!r.ok || d.ok === false) throw new Error(d.error || ('HTTP ' + r.status));
      if(action === 'volume'){
        if(typeof d.volume === 'number'){ musicPlayer.volume = d.volume; if(d.volume > 0) musicPlayer.lastVolume = d.volume; }
      }else if(action === 'seek'){
        musicPlayer.pos = Math.max(0, Number(d.pos || (payload.pos || 0)));
      }else if(action === 'mode'){
        if(d.mode && musicModeLabels[d.mode]) musicPlayer.mode = d.mode;
        setTimeout(musicPlayerPoll, 250);
      }else{
        if(d.song){
          musicPlayer.id = d.song.id || musicPlayer.id;
          musicPlayer.title = d.song.title || musicPlayer.title;
          if(d.song.duration) musicPlayer.duration = Number(d.song.duration);
        }
        if(action === 'stop'){ musicPlayer.playing = false; musicPlayer.paused = false; musicPlayer.pos = 0; }
        setTimeout(musicPlayerPoll, 350);
        setTimeout(musicPlayerPoll, 1100);
      }
    }catch(e){
      toast('智伴播放控制失败：' + ((e && e.message) || e));
    }finally{
      musicPlayer.busy = false;
      musicPlayerRender();
    }
  }
  function musicPlayerToggle(){
    if(!musicPlayer.online || musicPlayer.busy) return;
    if(!musicPlayer.id){
      if(musicSongs.length) musicDeviceCommand('play', {id: musicSongs[0].id});
      return;
    }
    if(musicPlayer.playing || musicPlayer.paused){
      musicDeviceCommand('toggle');
    }else{
      if(musicSongById(musicPlayer.id)) musicDeviceCommand('play', {id: musicPlayer.id});
      else musicDeviceCommand('toggle');
    }
  }
  function musicPlayerStep(delta){
    if(!musicPlayer.online || musicPlayer.busy || !musicSongs.length) return;
    musicDeviceCommand(delta > 0 ? 'next' : 'prev');
  }
  function musicPlayerRowClick(id){
    if(!musicPlayer.online){ toast('智伴设备未连接，无法控制播放'); return; }
    if(musicPlayer.id === id && (musicPlayer.playing || musicPlayer.paused)){
      musicPlayerToggle();
      return;
    }
    musicDeviceCommand('play', {id: id});
  }
  function musicPlayerInit(){
    if($('musicPlayerCard') && !musicPlayer.timer){
      if($('mpToggle')) $('mpToggle').addEventListener('click', musicPlayerToggle);
      if($('mpPrev')) $('mpPrev').addEventListener('click', function(){ musicPlayerStep(-1); });
      if($('mpNext')) $('mpNext').addEventListener('click', function(){ musicPlayerStep(1); });
      if($('mpStop')) $('mpStop').addEventListener('click', function(){ musicDeviceCommand('stop'); });
      if($('mpModes')) $('mpModes').addEventListener('click', function(ev){
        var el = ev.target && ev.target.closest ? ev.target.closest('[data-mp-mode]') : null;
        if(!el) return;
        var m = el.getAttribute('data-mp-mode');
        if(!m || m === (musicPlayer.mode || 'order')) return;
        musicDeviceCommand('mode', {mode: m});
      });
      if($('mpQueueList')) $('mpQueueList').addEventListener('click', function(ev){
        var el = ev.target && ev.target.closest ? ev.target.closest('[data-mp-queue]') : null;
        if(!el) return;
        var id = el.getAttribute('data-mp-queue');
        if(id) musicPlayerRowClick(id);
      });
      if($('mpMute')) $('mpMute').addEventListener('click', function(){
        var target = musicPlayer.volume > 0 ? 0 : (musicPlayer.lastVolume || 50);
        musicDeviceCommand('volume', {volume: target});
      });
      if($('mpVolume')){
        $('mpVolume').addEventListener('input', function(){
          musicPlayer.volumeDragging = true;
          var v = Math.max(0, Math.min(100, Number(this.value) || 0));
          musicPlayer.volume = v;
          if($('mpVolTxt')) $('mpVolTxt').textContent = v + '%';
          if($('mpMute')) $('mpMute').classList.toggle('is-muted', v <= 0);
        });
        $('mpVolume').addEventListener('change', function(){
          var v = Math.max(0, Math.min(100, Number(this.value) || 0));
          musicPlayer.volumeDragging = false;
          musicDeviceCommand('volume', {volume: v});
        });
      }
      if($('mpSeek')){
        $('mpSeek').addEventListener('input', function(){
          musicPlayer.seeking = true;
          var dur = Math.max(0, Number(musicPlayer.duration || 0));
          if($('mpCur')) $('mpCur').textContent = musicClock(dur * (Number(this.value) || 0) / 1000);
        });
        $('mpSeek').addEventListener('change', function(){
          var dur = Math.max(0, Number(musicPlayer.duration || 0));
          var pos = Math.round(dur * (Number(this.value) || 0) / 1000);
          musicPlayer.seeking = false;
          if(dur > 0) musicDeviceCommand('seek', {pos: pos});
          else musicPlayerUpdateTime();
        });
      }
      musicPlayer.timer = setInterval(function(){
        if(activeTab === 'music' && !document.hidden) musicPlayerPoll();
      }, 1500);
      musicPlayerPoll();
    }
    musicPlayerRender();
  }
  function musicPlayerAfterList(){
    renderMusicList();
    renderMusicFavorites();
    renderMusicSearchResults();
    musicPlayerRender();
  }
  function renderMusicFavorites(){
    var box = $('musicFavList');
    if(!box) return;
    var favs = musicSongs.filter(function(s){ return !!s.favorite; });
    var prevScroll = box.scrollTop || 0;
    if($('musicFavHint')) $('musicFavHint').textContent = favs.length
      ? ('共 ' + favs.length + ' 首' + (favs.length > 4 ? ' · 上下滑动查看' : '') + ' · 语音点歌优先')
      : '暂无收藏';
    if(!favs.length){
      box.innerHTML = '<div class="hint">还没有收藏歌曲。可以在上方搜索后点「收藏」加入。</div>';
      box.scrollTop = 0;
      return;
    }
    box.innerHTML = favs.map(function(s, i){
      var tag = (s.source === 'free' || s.source === 'miyin') ? '在线缓存' : '本地上传';
      var extra = s.singer ? (' · ' + s.singer) : '';
      return '<div class="music-row">' +
        '<div class="music-main">' +
          '<div class="music-title">★ ' + (i + 1) + '. ' + esc(s.title) + '</div>' +
          '<div class="hint">' + esc(tag + extra) + ' · ' + musicFmtSize(s.size) + ' · 时长 ' + musicFmtDur(s.duration) + '</div>' +
        '</div>' +
        '<div class="music-actions">' +
          '<button class="btn sm mp-row-play" type="button" data-music-play="' + esc(s.id) + '">播放</button>' +
          '<button class="btn sm ghost" type="button" data-music-unfav="' + esc(s.id) + '" data-music-title="' + esc(s.title) + '">取消收藏</button>' +
        '</div>' +
      '</div>';
    }).join('');
    box.scrollTop = prevScroll;
    box.querySelectorAll('[data-music-play]').forEach(function(btn){
      btn.addEventListener('click', function(){ musicPlayerRowClick(btn.getAttribute('data-music-play')); });
    });
    box.querySelectorAll('[data-music-unfav]').forEach(function(btn){
      btn.addEventListener('click', function(){
        musicFavoriteRemove(btn.getAttribute('data-music-unfav'), btn.getAttribute('data-music-title') || '');
      });
    });
    musicPlayerSyncRows();
  }
  function renderMusicSearchResults(){
    var box = $('musicSearchResult');
    if(!box) return;
    if(musicSearching){
      box.innerHTML = '<span class="hint">正在搜索在线歌曲，请稍候…</span>';
      return;
    }
    if(!musicSearchDone){
      box.innerHTML = '<span class="hint">输入歌名搜索，点「收藏」即可加入收藏夹</span>';
      return;
    }
    if(!musicSearchResults.length){
      box.innerHTML = '<span class="hint">没有搜索到匹配歌曲，换个关键词试试</span>';
      return;
    }
    box.innerHTML = musicSearchResults.map(function(c, i){
      var meta = [];
      if(c.artist) meta.push(c.artist);
      if(c.album) meta.push(c.album);
      if(c.source_name) meta.push(c.source_name);
      if(c.duration) meta.push('时长 ' + musicFmtDur(c.duration));
      var busy = musicFavBusy === String(i);
      var btn = c.favorite
        ? '<button class="btn sm" type="button" disabled>已收藏</button>'
        : '<button class="btn sm primary" type="button" data-music-fav="' + i + '"' + (busy ? ' disabled' : '') + '>' + (busy ? '收藏中…' : '收藏') + '</button>';
      return '<div class="music-row music-search-item">' +
        '<div class="music-main">' +
          '<div class="music-title">' + esc(c.title || '未知歌曲') + '</div>' +
          '<div class="hint">' + esc(meta.join(' · ')) + '</div>' +
        '</div>' +
        '<div class="music-actions">' + btn + '</div>' +
      '</div>';
    }).join('');
    box.querySelectorAll('[data-music-fav]').forEach(function(btn){
      btn.addEventListener('click', function(){ musicFavoriteAdd(Number(btn.getAttribute('data-music-fav'))); });
    });
  }
  async function musicSearch(){
    if(musicSearching) return;
    var q = ($('musicSearchInput') && $('musicSearchInput').value || '').trim();
    if(!q){ toast('请输入要搜索的歌名或歌手'); return; }
    musicSearching = true;
    musicSearchDone = true;
    musicSearchResults = [];
    var searchFailed = false;
    if($('musicSearchBtn')) $('musicSearchBtn').disabled = true;
    renderMusicSearchResults();
    try{
      var r = await api('panel/api/music/search?q=' + encodeURIComponent(q));
      var d = r.data || {};
      if(!r.ok || d.ok === false) throw new Error(d.error || ('HTTP ' + r.status));
      musicSearchResults = d.results || [];
      if(!musicSearchResults.length) toast('没有搜索到匹配歌曲，换个关键词试试');
    }catch(e){
      searchFailed = true;
      musicSearchResults = [];
      var box = $('musicSearchResult');
      if(box) box.innerHTML = '<div class="music-probe-fail">搜索失败：' + esc(e && e.message || e) + '</div>';
      toast('搜索失败：' + (e && e.message || e));
    }finally{
      musicSearching = false;
      if($('musicSearchBtn')) $('musicSearchBtn').disabled = false;
      if(!searchFailed) renderMusicSearchResults();
    }
  }
  async function musicFavoriteAdd(idx){
    var c = musicSearchResults[idx];
    if(!c || musicFavBusy !== '') return;
    musicFavBusy = String(idx);
    renderMusicSearchResults();
    try{
      var r = await api('panel/api/music/favorite/add', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({candidate: c})});
      var d = r.data || {};
      if(!r.ok || d.ok === false) throw new Error(d.error || ('HTTP ' + r.status));
      c.favorite = true;
      if(d.song && d.song.id) c.library_id = d.song.id;
      toast('已收藏《' + (c.title || '') + '》，语音点歌会优先播放');
      await musicRefresh(false);
    }catch(e){
      toast('收藏失败：' + (e && e.message || e));
    }finally{
      musicFavBusy = '';
      renderMusicSearchResults();
      musicPlayerRender();
    }
  }
  async function musicFavoriteRemove(id, title){
    if(!id) return;
    try{
      var r = await api('panel/api/music/favorite/remove', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id: id})});
      var d = r.data || {};
      if(!r.ok || d.ok === false) throw new Error(d.error || ('HTTP ' + r.status));
      musicSearchResults.forEach(function(c){ if(c.library_id === id) c.favorite = false; });
      toast('已取消收藏《' + (title || '') + '》');
      await musicRefresh(false);
    }catch(e){
      toast('取消收藏失败：' + (e && e.message || e));
    }
  }
  function musicImportParse(text){
    var raw = String(text || '').replace(/\r/g, '').split('\n');
    var out = [], pending = '', seen = {};
    function pushLine(v){
      v = String(v || '').trim();
      if(!v) return;
      var k = v.toLowerCase().replace(/\s+/g, ' ');
      if(!seen[k]){ seen[k] = 1; out.push(v); }
    }
    raw.forEach(function(line){
      line = line.trim();
      if(!line) return;
      if(line.indexOf('#EXTINF:') === 0){
        var comma = line.indexOf(',');
        if(comma >= 0){
          var info = line.slice(comma + 1).trim();
          if(info) pending = info;
        }
        return;
      }
      if(line.charAt(0) === '#') return;
      if(/^https?:\/\//i.test(line) || /\.(mp3|wav|flac|m4a|ogg|aac|opus)(\?|$)/i.test(line)){
        if(pending){ pushLine(pending); pending = ''; }
        else {
          var base = line.split(/[\\/]/).pop().split('?')[0].replace(/\.[^.]+$/, '');
          try{ base = decodeURIComponent(base); }catch(e){}
          if(base) pushLine(base);
        }
        return;
      }
      if(pending){ pushLine(pending); pending = ''; }
      else pushLine(line);
    });
    if(pending) pushLine(pending);
    return out.slice(0, 100);
  }
  function musicImportFileRead(){
    var input = $('musicImportFile');
    var file = input && input.files && input.files[0];
    if(!file) return;
    var reader = new FileReader();
    reader.onload = function(){
      var buf = reader.result || new ArrayBuffer(0);
      var text = '';
      try{ text = new TextDecoder('utf-8', {fatal:false}).decode(buf); }catch(e){ text = ''; }
      if(!text || text.indexOf('\uFFFD') >= 0){
        try{
          var g = new TextDecoder('gbk').decode(buf);
          if(g.indexOf('\uFFFD') < 0 || !text) text = g;
        }catch(e){}
      }
      var lines = musicImportParse(text);
      if($('musicImportText')) $('musicImportText').value = lines.join('\n');
      if($('musicImportStatus')) $('musicImportStatus').textContent = lines.length ? ('已读取 ' + lines.length + ' 首，点击「开始导入收藏」') : '文件里没有可识别的歌曲';
      if($('musicImportResult')) $('musicImportResult').innerHTML = '';
    };
    reader.readAsArrayBuffer(file);
  }
  function musicImportRenderResults(results){
    var box = $('musicImportResult');
    if(!box) return;
    box.innerHTML = results.map(function(x){
      if(x.ok){
        return '<div class="music-import-ok">✓ ' + esc(x.query) + ' → 已收藏《' + esc(x.title || '') + '》' + (x.already ? '（已存在）' : '') + '</div>';
      }
      return '<div class="music-import-fail">✗ ' + esc(x.query) + '：' + esc(x.error || '失败') + '</div>';
    }).join('');
  }
  function musicImportExtractUrls(text){
    var re = /https?:\/\/[^\s"'<>，,；;]+/gi;
    var found = [], seen = {};
    var m;
    while((m = re.exec(String(text || ''))) !== null){
      var u = m[0].replace(/[)\]}.,;，。；、]+$/g, '');
      if(!/music\.163\.com\/.*playlist|163cn\.tv\/|kuwo\.cn\/.*playlist|kuwo\.cn\/.*[?&](pid|id)=/i.test(u)) continue;
      if(!seen[u]){ seen[u] = 1; found.push(u); }
    }
    return found;
  }
  async function musicImportStart(){
    if(musicImporting) return;
    var btn = $('musicImportBtn'), stopBtn = $('musicImportStop'), status = $('musicImportStatus');
    var box = $('musicImportResult');
    var raw = ($('musicImportText') && $('musicImportText').value) || '';
    var urls = musicImportExtractUrls(raw);
    if(urls.length){
      musicImporting = true;
      if(btn) btn.disabled = true;
      if(status) status.textContent = '正在解析歌单链接…';
      if(box) box.innerHTML = '';
      var outLines = [], urlResults = [];
      var rawLines = raw.replace(/\r/g, '').split('\n');
      try{
        for(var li = 0; li < rawLines.length; li++){
          var rawLine = rawLines[li];
          var lineUrls = musicImportExtractUrls(rawLine);
          if(!lineUrls.length){
            if(rawLine.trim()) outLines.push(rawLine.trim());
            continue;
          }
          for(var ui = 0; ui < lineUrls.length; ui++){
            var u = lineUrls[ui];
            if(status) status.textContent = '正在解析歌单链接：' + (ui + 1) + '/' + lineUrls.length;
            try{
              var fr = await api('panel/api/music/playlist/fetch', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({url: u})});
              var fd = fr.data || {};
              if(!fr.ok || fd.ok === false) throw new Error(fd.error || ('HTTP ' + fr.status));
              var trs = fd.tracks || [];
              trs.forEach(function(t){ var q = t.query || t.title || ''; if(q) outLines.push(q); });
              urlResults.push({ok:true, query:(fd.name || '歌单') + '（' + trs.length + ' 首）', title:(fd.platform === 'netease' ? '网易云' : '酷我') + '歌单'});
            }catch(e){
              urlResults.push({ok:false, query:u, error:(e && e.message || String(e))});
            }
          }
        }
        var merged = musicImportParse(outLines.join('\n'));
        if($('musicImportText')) $('musicImportText').value = merged.join('\n');
        musicImportRenderResults(urlResults);
        if(status) status.textContent = merged.length ? ('链接解析完成，共 ' + merged.length + ' 首，开始逐首导入…') : '没有解析到可导入的歌曲';
      }finally{
        musicImporting = false;
        if(btn) btn.disabled = false;
      }
      if(!musicImportParse(($('musicImportText') && $('musicImportText').value) || '').length){
        toast('没有解析到可导入的歌曲');
        return;
      }
      raw = ($('musicImportText') && $('musicImportText').value) || '';
    }
    var lines = musicImportParse(raw);
    if(!lines.length){ toast('请粘贴歌单链接/歌单文本，或选择 .txt / .m3u / .m3u8 文件'); return; }
    if($('musicImportText')) $('musicImportText').value = lines.join('\n');
    musicImporting = true;
    musicImportStop = false;
    if(btn) btn.disabled = true;
    if(stopBtn){ stopBtn.hidden = false; stopBtn.disabled = false; }
    var ok = 0, already = 0, fail = 0, results = [], stopped = false;
    if(box) box.innerHTML = '';
    try{
      for(var i = 0; i < lines.length; i++){
        if(musicImportStop){ stopped = true; break; }
        var line = lines[i];
        if(status) status.textContent = '正在导入 ' + (i + 1) + '/' + lines.length + '：' + line;
        try{
          var r = await api('panel/api/music/favorite/import', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({query: line})});
          var d = r.data || {};
          if(!r.ok || d.ok === false) throw new Error(d.error || ('HTTP ' + r.status));
          var song = d.song || {};
          results.push({ok:true, query:line, title:song.title || line, already:!!d.already});
          if(d.already) already++; else ok++;
        }catch(e){
          results.push({ok:false, query:line, error:(e && e.message || String(e))});
          fail++;
        }
        musicImportRenderResults(results);
        if(status) status.textContent = '已处理 ' + (i + 1) + '/' + lines.length + '：成功 ' + ok + '，已存在 ' + already + '，失败 ' + fail;
      }
      if(status){
        if(stopped) status.textContent = '已停止：成功 ' + ok + '，已存在 ' + already + '，失败 ' + fail + '，未处理 ' + (lines.length - ok - already - fail);
        else status.textContent = '导入完成：成功 ' + ok + '，已存在 ' + already + '，失败 ' + fail;
      }
      toast('歌单导入完成：新增 ' + ok + ' 首，失败 ' + fail + ' 首');
      await musicRefresh(false);
    }finally{
      musicImporting = false;
      musicImportStop = false;
      if(btn) btn.disabled = false;
      if(stopBtn){ stopBtn.hidden = true; stopBtn.disabled = false; }
    }
  }
  function renderMusicList(){
    var box = $('musicList');
    if(!box) return;
    var onlineSongs = musicSongs.filter(function(s){ return s.source === 'free' || s.source === 'miyin'; });
    if($('miyinCacheSummary')){
      $('miyinCacheSummary').textContent = onlineSongs.length
        ? ('在线缓存：' + onlineSongs.length + ' 首 · 最近：' + onlineSongs.slice(-3).map(function(s){ return s.title + (s.singer ? (' - ' + s.singer) : ''); }).join('、'))
        : '在线缓存：暂无（在线点歌成功后会自动出现在歌曲列表和这里）';
    }
    var listSongs = musicSongs.filter(function(s){ return !s.favorite; });
    var prevScroll = box.scrollTop || 0;
    if($('musicLibHint')){
      $('musicLibHint').textContent = !musicSongs.length ? '暂无歌曲'
        : (!listSongs.length ? '全部歌曲均已收藏' : ('共 ' + listSongs.length + ' 首未收藏' + (listSongs.length > 4 ? ' · 上下滑动查看' : '') + ' · 已收藏在收藏夹'));
    }
    if(!musicSongs.length){
      box.innerHTML = '<div class="hint">还没有上传歌曲。上传后智伴说“唱首歌/唱XX”即可播放；无 HAOS 用户可改用设备 /var/upgrade/music/ 目录。</div>';
      box.scrollTop = 0;
      return;
    }
    if(!listSongs.length){
      box.innerHTML = '<div class="hint">歌曲库中的歌曲都已收藏，可在上方「收藏夹」管理；取消收藏后会重新回到这里。</div>';
      box.scrollTop = 0;
      return;
    }
    box.innerHTML = listSongs.map(function(s, i){
      var src = BASE + 'panel/api/music/file/' + encodeURIComponent(s.id);
      var aliases = (s.aliases && s.aliases.length) ? ('别名：' + s.aliases.join('、')) : '';
      var tag = (s.source === 'free' || s.source === 'miyin') ? ('在线缓存' + (s.singer ? (' · ' + s.singer) : '')) : '本地上传';
      return '<div class="music-row">' +
        '<div class="music-main">' +
          '<div class="music-title">' + (i + 1) + '. ' + esc(s.title) + '</div>' +
          '<div class="hint">' + musicFmtSize(s.size) + ' · 时长 ' + musicFmtDur(s.duration) + ' · ' + esc(tag) + (aliases ? ' · ' + esc(aliases) : '') + '</div>' +
        '</div>' +
        '<div class="music-actions">' +
          '<button class="btn sm mp-row-play" type="button" data-music-play="' + esc(s.id) + '">播放</button>' +
          '<button class="btn sm danger" type="button" data-music-del="' + esc(s.id) + '" data-music-title="' + esc(s.title) + '">删除</button>' +
        '</div>' +
      '</div>';
    }).join('');
    box.scrollTop = prevScroll;
    box.querySelectorAll('[data-music-play]').forEach(function(btn){
      btn.addEventListener('click', function(){ musicPlayerRowClick(btn.getAttribute('data-music-play')); });
    });
    box.querySelectorAll('[data-music-del]').forEach(function(btn){
      btn.addEventListener('click', function(){
        musicDelete(btn.getAttribute('data-music-del'), btn.getAttribute('data-music-title') || '');
      });
    });
    musicPlayerSyncRows();
  }
  async function musicRefresh(showToast){
    try{
      var r = await api('panel/api/music/list');
      if(!r.ok || (r.data && r.data.ok === false)) throw new Error((r.data && r.data.error) || '加载失败');
      musicSongs = (r.data && r.data.songs) || [];
      musicPlayerAfterList();
      if(showToast) toast('歌曲列表已刷新');
    }catch(e){
      var box = $('musicList');
      if(box) box.innerHTML = '<div class="hint">歌曲列表加载失败：' + esc(e.message) + '</div>';
    }
  }
  async function musicUpload(){
    if(musicUploading) return;
    var input = $('musicFiles');
    var files = input && input.files ? Array.prototype.slice.call(input.files) : [];
    if(!files.length){ toast('请先选择音频文件'); return; }
    musicUploading = true;
    if($('btnMusicUpload')) $('btnMusicUpload').disabled = true;
    var status = $('musicStatus');
    var okCount = 0, failList = [];
    try{
      for(var i = 0; i < files.length; i++){
        var f = files[i];
        if(status) status.textContent = '正在上传 ' + (i + 1) + '/' + files.length + '：' + f.name + '（服务端转码中…）';
        var fd = new FormData();
        fd.append('file', f, f.name);
        try{
          var r = await api('panel/api/music/upload', {method:'POST', body: fd});
          if(!r.ok || (r.data && r.data.ok === false)) throw new Error((r.data && r.data.error) || ('HTTP ' + r.status));
          okCount++;
        }catch(e){
          failList.push(f.name + '：' + e.message);
        }
      }
      if(status) status.textContent = '上传完成：成功 ' + okCount + ' 首' + (failList.length ? ('，失败 ' + failList.length + ' 首（' + failList.join('；') + '）') : '');
      if(failList.length) toast('部分歌曲上传失败：' + failList[0]);
      else toast('已上传 ' + okCount + ' 首歌曲');
      if(input) input.value = '';
      await musicRefresh(false);
    }finally{
      musicUploading = false;
      if($('btnMusicUpload')) $('btnMusicUpload').disabled = false;
    }
  }
  async function musicDelete(id, title){
    if(!id) return;
    if(!window.confirm('确定删除歌曲《' + (title || id) + '》吗？')) return;
    try{
      var r = await api('panel/api/music/delete', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id: id})});
      if(!r.ok || (r.data && r.data.ok === false)) throw new Error((r.data && r.data.error) || '删除失败');
      toast('已删除《' + (title || id) + '》');
      await musicRefresh(false);
    }catch(e){ toast('删除失败：' + e.message); }
  }
  async function musicTfFolderLoad(){
    var box = $('musicTfFolder');
    if(!box) return;
    if($('musicTfFolderStatus')) $('musicTfFolderStatus').textContent = '正在读取…';
    try{
      var r = await api('panel/api/music/tf_folder');
      var d = r.data || {};
      if(!r.ok || d.ok === false) throw new Error(d.error || ('HTTP ' + r.status));
      box.value = d.text || '';
      if($('musicTfFolderStatus')) $('musicTfFolderStatus').textContent = d.online === false ? '设备未连接' : (box.value ? '已设置自定义文件夹' : '当前使用默认目录');
    }catch(e){
      if($('musicTfFolderStatus')) $('musicTfFolderStatus').textContent = '读取失败：' + ((e && e.message) || e);
    }
  }
  async function musicTfFolderSave(text){
    var box = $('musicTfFolder');
    var btn = $('musicTfFolderSave'), resetBtn = $('musicTfFolderReset');
    if(btn) btn.disabled = true;
    if(resetBtn) resetBtn.disabled = true;
    if($('musicTfFolderStatus')) $('musicTfFolderStatus').textContent = '正在保存…';
    try{
      var r = await api('panel/api/music/tf_folder', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({text: text || ''})});
      var d = r.data || {};
      if(!r.ok || d.ok === false) throw new Error(d.error || ('HTTP ' + r.status));
      if(box) box.value = d.text || '';
      if($('musicTfFolderStatus')) $('musicTfFolderStatus').textContent = (d.text ? '已保存，重新进入设备音乐界面后按新目录扫描' : '已恢复默认目录');
      toast(d.text ? 'TF 音乐文件夹已保存' : '已恢复默认 TF 文件夹');
    }catch(e){
      if($('musicTfFolderStatus')) $('musicTfFolderStatus').textContent = '保存失败：' + ((e && e.message) || e);
      toast('保存 TF 文件夹失败：' + ((e && e.message) || e));
    }finally{
      if(btn) btn.disabled = false;
      if(resetBtn) resetBtn.disabled = false;
    }
  }
  musicPlayerInit();
  if($('musicSearchBtn')) $('musicSearchBtn').addEventListener('click', musicSearch);
  if($('musicSearchInput')) $('musicSearchInput').addEventListener('keydown', function(e){ if(e.key === 'Enter'){ e.preventDefault(); musicSearch(); } });
  if($('musicImportFile')) $('musicImportFile').addEventListener('change', musicImportFileRead);
  if($('musicImportBtn')) $('musicImportBtn').addEventListener('click', musicImportStart);
  if($('musicImportStop')) $('musicImportStop').addEventListener('click', function(){
    musicImportStop = true;
    this.disabled = true;
    if($('musicImportStatus')) $('musicImportStatus').textContent = '正在停止，等待当前歌曲处理完…';
  });
  if($('btnMusicUpload')) $('btnMusicUpload').addEventListener('click', musicUpload);
  if($('btnMusicRefresh')) $('btnMusicRefresh').addEventListener('click', function(){ musicRefresh(true); });
  if($('musicTfFolderSave')) $('musicTfFolderSave').addEventListener('click', function(){ var box = $('musicTfFolder'); musicTfFolderSave(box ? box.value : ''); });
  if($('musicTfFolderReset')) $('musicTfFolderReset').addEventListener('click', function(){ var box = $('musicTfFolder'); if(box) box.value = ''; musicTfFolderSave(''); });

  /* ---------- 在线歌源：觅音 ---------- */
  var miyinCfg = null;
  function miyinSetStatus(msg){ var el = $('miyinStatus'); if(el) el.textContent = msg || ''; }
  function miyinSyncEnabledTxt(){
    var on = $('miyinEnabled') && $('miyinEnabled').checked;
    if($('miyinEnabledTxt')) $('miyinEnabledTxt').textContent = on ? '开启' : '关闭';
  }
  function miyinSyncProviderUi(){
    var p = ($('miyinProvider') && $('miyinProvider').value) || 'auto';
    var isFree = (p === 'free');
    var hints = {
      free: '内置免费源：无需服务器和令牌，自动使用酷我 / 网易云 / 酷狗公开接口；VIP 或版权受限歌曲可能匹配到翻唱/伴奏。',
      auto: '自动识别 qwex888/miyin 或 MiyinMusic 接口；也可以直接选择内置免费源。',
      qwex: '填 qwex/miyin 的网页直连地址（Docker/反代端口如 http://IP:18980）和网页访问口令；不要填飞牛 /app/miyin 网关或 mcp_ 令牌。',
      miyinmusic: '填 MiyinMusic 直连地址（如 http://IP:3000，接口根路径 /api/v1）和 myk_ 设备密钥。'
    };
    if($('miyinBaseWrap')) $('miyinBaseWrap').style.display = isFree ? 'none' : '';
    if($('miyinKeyWrap')) $('miyinKeyWrap').style.display = isFree ? 'none' : '';
    if($('miyinClearKey')) $('miyinClearKey').style.display = (isFree || !(miyinCfg && miyinCfg.has_key)) ? 'none' : '';
    if($('miyinProviderHint')) $('miyinProviderHint').textContent = hints[p] || hints.auto;
    if($('miyinMeta')){
      if(isFree){ $('miyinMeta').textContent = ''; $('miyinMeta').style.display = 'none'; }
      else {
        $('miyinMeta').style.display = '';
        $('miyinMeta').textContent = (miyinCfg && miyinCfg.has_key) ? ('已保存口令/密钥：' + (miyinCfg.api_key_masked || '已设置') + '（不会明文返回）') : '尚未保存访问口令 / 设备密钥';
      }
    }
  }
  function miyinApplyConfig(cfg){
    miyinCfg = cfg || {};
    if($('miyinEnabled')) $('miyinEnabled').checked = !!miyinCfg.enabled;
    if($('miyinProvider')) $('miyinProvider').value = miyinCfg.provider || 'auto';
    if($('miyinBase')) $('miyinBase').value = miyinCfg.base_url || '';
    if($('miyinPlatform')) $('miyinPlatform').value = miyinCfg.platform || 'auto';
    if($('miyinQuality')) $('miyinQuality').value = miyinCfg.quality || '128k';
    if($('miyinFallback')) $('miyinFallback').checked = !!miyinCfg.fallback;
    if($('miyinKey')){
      $('miyinKey').value = '';
      $('miyinKey').placeholder = miyinCfg.has_key ? ('已保存 ' + (miyinCfg.api_key_masked || '口令') + '，留空保持不变') : 'qwex 填访问口令（未设可留空）；MiyinMusic 填 myk_ 设备密钥';
    }
    miyinSyncProviderUi();
    miyinSyncEnabledTxt();
    if(($('miyinProvider') && $('miyinProvider').value) === 'free') miyinSetStatus('内置免费源已就绪，点击「测试连接」检查音源');
  }
  async function miyinLoad(){
    try{
      var r = await api('panel/api/music/miyin');
      var d = r.data || {};
      if(!r.ok || d.ok === false || !d.config){
        miyinSetStatus('读取觅音设置失败：' + (d.error || ('HTTP ' + r.status)));
        return;
      }
      miyinApplyConfig(d.config);
    }catch(e){ miyinSetStatus('读取觅音设置失败：' + (e && e.message || e)); }
  }
  function miyinCollectBody(includeSecrets){
    var body = {
      enabled: !!($('miyinEnabled') && $('miyinEnabled').checked),
      provider: ($('miyinProvider') && $('miyinProvider').value) || 'auto',
      base_url: ($('miyinBase') && $('miyinBase').value || '').trim(),
      platform: ($('miyinPlatform') && $('miyinPlatform').value) || 'auto',
      quality: ($('miyinQuality') && $('miyinQuality').value) || '128k',
      fallback: !!($('miyinFallback') && $('miyinFallback').checked)
    };
    if(includeSecrets){
      var k = ($('miyinKey') && $('miyinKey').value || '').trim();
      if(k) body.api_key = k;
    }
    return body;
  }
  async function miyinSave(){
    var btn = $('miyinSave'); if(btn) btn.disabled = true;
    miyinSetStatus('保存中…');
    try{
      var r = await api('panel/api/music/miyin', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(miyinCollectBody(true))});
      var d = r.data || {};
      if(!r.ok || d.ok === false || !d.config) throw new Error(d.error || ('HTTP ' + r.status));
      miyinApplyConfig(d.config);
      miyinSetStatus('已保存');
      toast('觅音在线歌源设置已保存');
    }catch(e){ miyinSetStatus('保存失败：' + (e && e.message || e)); toast('保存失败：' + (e && e.message || e)); }
    finally{ if(btn) btn.disabled = false; }
  }
  async function miyinTest(){
    var btn = $('miyinTest'); if(btn) btn.disabled = true;
    miyinSetStatus('正在连接测试…');
    try{
      var r = await api('panel/api/music/miyin/test', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(miyinCollectBody(true))});
      var d = r.data || {};
      if(!r.ok || d.ok === false) throw new Error(d.error || ('HTTP ' + r.status));
      var info = d.info || {};
      var perms = Array.isArray(info.permissions) ? info.permissions.join(', ') : '';
      var plats = Array.isArray(info.platforms) ? info.platforms.join(', ') : '';
      var pname = info.provider === 'free' ? '内置免费源' : (info.provider === 'qwex' ? 'qwex/miyin' : (info.provider === 'miyinmusic' ? 'MiyinMusic' : ''));
      var msg = '连接成功' + (pname ? (' · ' + pname) : '') + (info.username ? (' · ' + info.username) : '') + (info.sources != null ? (' · 音源 ' + info.sources + ' 个') : '') + (perms ? (' · 权限 ' + perms) : '') + (plats ? (' · 平台 ' + plats) : '');
      if(info.warning) msg += ' · ' + info.warning;
      miyinSetStatus(msg);
      toast('觅音连接成功');
    }catch(e){ miyinSetStatus('连接失败：' + (e && e.message || e)); toast('觅音连接失败：' + (e && e.message || e)); }
    finally{ if(btn) btn.disabled = false; }
  }
  function miyinRenderProbeResult(d){
    var box = $('miyinProbeResult'); if(!box) return;
    var html = '';
    if(d && d.ok && d.entry){
      html += '<div class="music-probe-ok">✓ 测试成功：' + esc(d.entry.title || '') +
        (d.entry.singer ? (' - ' + esc(d.entry.singer)) : '') +
        (d.elapsed_ms ? (' · 用时 ' + (d.elapsed_ms / 1000).toFixed(1) + 's') : '') + '，已自动缓存到歌曲库</div>';
    } else {
      html += '<div class="music-probe-fail">✗ 测试失败：' + esc((d && d.error) || '未找到可播放歌曲') +
        (d && d.elapsed_ms ? (' · 用时 ' + (d.elapsed_ms / 1000).toFixed(1) + 's') : '') + '</div>';
    }
    var steps = (d && d.steps) || [];
    if(steps.length){
      html += '<div class="music-probe-steps">' + steps.map(function(st){
        return '<div class="music-probe-step ' + (st.ok ? 'ok' : 'fail') + '">' +
          '<span class="dot">' + (st.ok ? '✓' : '✗') + '</span>' +
          '<span class="name">' + esc(st.step || '') + (st.source ? (' · ' + esc(st.source)) : '') + '</span>' +
          '<span class="detail">' + esc(st.detail || '') + '</span>' +
        '</div>';
      }).join('') + '</div>';
    }
    box.innerHTML = html;
  }
  async function miyinProbe(){
    var q = ($('miyinProbeQuery') && $('miyinProbeQuery').value || '').trim();
    if(!q){ toast('请输入要测试的歌名'); return; }
    var btn = $('miyinProbeBtn'); if(btn) btn.disabled = true;
    var box = $('miyinProbeResult'); if(box) box.innerHTML = '<span class="hint">正在测试在线点歌，请稍候…</span>';
    try{
      var r = await api('panel/api/music/miyin/probe', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({query:q})});
      var d = r.data || {};
      miyinRenderProbeResult(d);
      if(r.ok && d.ok){
        toast('在线点歌测试成功：' + ((d.entry && d.entry.title) || ''));
        await musicRefresh(false);
      } else {
        toast('在线点歌测试失败：' + (d.error || ('HTTP ' + r.status)));
      }
    }catch(e){
      if(box) box.innerHTML = '<div class="music-probe-fail">测试请求失败：' + esc(e && e.message || e) + '</div>';
      toast('测试请求失败：' + (e && e.message || e));
    }finally{ if(btn) btn.disabled = false; }
  }
  if($('miyinEnabled')) $('miyinEnabled').addEventListener('change', miyinSyncEnabledTxt);
  if($('miyinProvider')) $('miyinProvider').addEventListener('change', function(){ miyinSetStatus(''); miyinSyncProviderUi(); });
  if($('miyinSave')) $('miyinSave').addEventListener('click', miyinSave);
  if($('miyinProbeBtn')) $('miyinProbeBtn').addEventListener('click', miyinProbe);
  if($('miyinProbeQuery')) $('miyinProbeQuery').addEventListener('keydown', function(e){ if(e.key === 'Enter'){ e.preventDefault(); miyinProbe(); } });
  if($('miyinTest')) $('miyinTest').addEventListener('click', miyinTest);
  if($('miyinClearKey')) $('miyinClearKey').addEventListener('click', async function(){
    if(!window.confirm('确定清除已保存的觅音访问口令 / 设备令牌吗？')) return;
    try{
      var r = await api('panel/api/music/miyin', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({clear_key: true})});
      var d = r.data || {};
      if(!r.ok || d.ok === false || !d.config) throw new Error(d.error || ('HTTP ' + r.status));
      miyinApplyConfig(d.config);
      miyinSetStatus('已清除已保存口令/令牌');
      toast('已清除觅音口令');
    }catch(e){ miyinSetStatus('清除失败：' + (e && e.message || e)); toast('清除失败：' + (e && e.message || e)); }
  });
  miyinLoad();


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

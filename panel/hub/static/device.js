/* 设备管理板块（原 Panel 重做并按板块拆分，原生融合进小智控制台） */
(function(){
  'use strict';

  var XZ = null, BASE = '', api = null, esc = null, $ = null, toast = null, pill = null, getHub = null;
  var state = {
    active: 'overview',
    connected: false,
    host: '',
    filesPath: '/var/upgrade',
    logsSource: '1',
    repoCache: null,
    eyes: null,
    demoTimer: null,
    demoBusy: false,
    updateCheck: null,
    updateCheckedAt: 0,
    updateChecking: false,
    updateBusy: false,
    updateError: '',
    updateConfig: { auto_all: false, plugins: {} },
    repoProxy: { mode: 'direct', custom: '', presets: [] },
    netTesting: false,
    netResult: '',
    assistantTimer: null,
    pluginSort: false
  };

  var PLUGIN_META = {
    battery: { cn: '电池守护', desc: '电池采样记录、电压/电流估算与低电关机守护' },
    files: { cn: '文件管理', desc: '设备文件浏览、下载、上传与清理' },
    lights: { cn: '灯控管理', desc: '屏幕亮度、呼吸头灯、按键背灯各自独立控制（按键背灯总开关关闭后任何场景不点亮）' },
    procs: { cn: '进程管理', desc: '设备进程清单查看与启停控制' },
    alarm: { cn: '闹钟提醒', desc: '闹钟、倒计时、定时提醒、日程提醒、节日提醒（语音或网页添加/删除/修改）' },
    radio: { cn: '收音机', desc: '网络电台：116 个电台、滑动选台、后台播放；停用或卸载后桌面入口自动隐藏' },
    wake_reply: { cn: '唤醒回复', desc: '唤醒后播放人声回复或内置消息提示音（5 种固定可选，不随机）' },
    wakecfg: { cn: '唤醒词设置', desc: '远程读取/修改主唤醒词、自定义唤醒词与阈值' },
    eyes: { cn: '表情包管理', desc: '眼睛表情包风格切换（原厂动画 / 凯伦像素眼 / OLED 灵动大眼）' },
    music: { cn: '音乐播放器', desc: 'HA 歌单 + TF 卡本地音乐；支持顺序/随机/列表循环/单曲循环和自定义 TF 音乐文件夹' }
  };

  var ALARM_HOLIDAYS = [
    ['春节','CN:chunjie'], ['元宵节','CN:yuanxiao'], ['清明节','CN:qingming'], ['端午节','CN:duanwu'],
    ['中秋节','CN:zhongqiu'], ['除夕','CN:chuxi'],
    ['元旦','01-01'], ['情人节','02-14'], ['妇女节','03-08'], ['植树节','03-12'],
    ['劳动节','05-01'], ['青年节','05-04'], ['儿童节','06-01'], ['建党节','07-01'],
    ['建军节','08-01'], ['教师节','09-10'], ['国庆节','10-01'], ['平安夜','12-24'], ['圣诞节','12-25']
  ];

  function panelApi(path, opts){
    var full = 'panel' + path;
    return api(full, opts);
  }
  function jsonOpts(method, body){
    return { method: method || 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(body || {}) };
  }
  function sectionBody(){ return $('devBody-' + state.active); }
  function bind(id, fn){
    var el = $(id);
    if(el) el.addEventListener('click', fn);
  }
  function busyBtn(el, on, text){
    if(!el) return;
    el.disabled = !!on;
    if(text) el.textContent = text;
  }
  (function initPluginHelpTip(){
    var tip = null, active = null;
    function ensureTip(){ if(tip) return tip; tip = document.createElement('div'); tip.className = 'plugin-tip'; document.body.appendChild(tip); return tip; }
    function show(el){
      var txt = el.getAttribute('data-plugin-tip') || ''; if(!txt) return;
      var t = ensureTip(); t.textContent = txt; t.style.display = 'block';
      var r = el.getBoundingClientRect();
      var w = Math.min(260, Math.max(160, window.innerWidth - 16));
      t.style.maxWidth = w + 'px';
      t.style.left = Math.max(8, Math.min(window.innerWidth - w - 8, r.left)) + 'px';
      var top = r.bottom + 6;
      if(top + t.offsetHeight > window.innerHeight - 8) top = Math.max(8, r.top - t.offsetHeight - 6);
      t.style.top = top + 'px';
      active = el;
    }
    function hide(){ if(tip) tip.style.display = 'none'; active = null; }
    document.addEventListener('mouseover', function(e){ var el = e.target && e.target.closest ? e.target.closest('.plugin-help') : null; if(el) show(el); });
    document.addEventListener('mouseout', function(e){ var el = e.target && e.target.closest ? e.target.closest('.plugin-help') : null; if(el && (!e.relatedTarget || !el.contains(e.relatedTarget))) hide(); });
    document.addEventListener('click', function(e){ var el = e.target && e.target.closest ? e.target.closest('.plugin-help') : null; if(el){ e.preventDefault(); e.stopPropagation(); if(active === el) hide(); else show(el); } else if(active){ hide(); } });
    window.addEventListener('scroll', hide, true);
  })();
  var PLUGIN_ORDER_KEY = 'xz_dev_plugin_order_v1';
  function loadPluginOrder(){ try{ var a = JSON.parse(localStorage.getItem(PLUGIN_ORDER_KEY) || '[]'); return Array.isArray(a) ? a : []; }catch(e){ return []; } }
  function savePluginOrder(arr){ try{ localStorage.setItem(PLUGIN_ORDER_KEY, JSON.stringify(arr)); }catch(e){} }
  function applyPluginOrder(list){
    var order = loadPluginOrder(); if(!order.length) return list.slice();
    return list.slice().sort(function(a,b){
      var ia = order.indexOf(a.name), ib = order.indexOf(b.name);
      if(ia < 0) ia = 9999; if(ib < 0) ib = 9999;
      return ia - ib;
    });
  }
  function fmtSize(n){
    n = Number(n || 0);
    if(n < 1024) return n + ' B';
    if(n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    return (n / 1024 / 1024).toFixed(1) + ' MB';
  }
  function wakeFormHtml(prefix, w){
    var p = prefix || '';
    function id(s){ return p + s; }
    return '<div class="dev-form-grid">' +
      '<label class="cfg-field">主唤醒词<input id="' + id('Main') + '" type="text" value="' + esc(w.main_word || '') + '" placeholder="zhi ban zhi ban" autocomplete="off"></label>' +
      '<label class="cfg-field">主阈值<input id="' + id('MainTh') + '" type="text" inputmode="decimal" value="' + esc(w.main_thresh || '') + '" placeholder="0.28" autocomplete="off"></label>' +
      '<label class="cfg-field">自定义唤醒词<input id="' + id('Custom') + '" type="text" value="' + esc(w.custom_words || '') + '" placeholder="xiao zhi xiao zhi,ni hao xiao zhi" autocomplete="off"></label>' +
      '<label class="cfg-field">自定义阈值<input id="' + id('CustomTh') + '" type="text" value="' + esc(w.custom_thresh || '') + '" placeholder="0.34,0.36" autocomplete="off"></label>' +
      '</div>' +
      '<div class="inline-actions" style="margin-top:10px"><button class="btn sm primary" id="' + id('Save') + '" type="button">保存</button><button class="btn sm" id="' + id('Reset') + '" type="button">恢复默认</button><span class="hint">保存后重启生效</span></div>';
  }
  function validateWakeForm(mw, mt, cw, ct){
    mw = (mw || '').trim(); mt = (mt || '').trim(); cw = (cw || '').trim(); ct = (ct || '').trim();
    if(!/^[a-z]+(?: [a-z]+)*$/.test(mw)) return '主唤醒词只能是小写拼音字母和空格（如 zhi ban zhi ban）';
    var mv = Number(mt); if(!mt || !isFinite(mv) || mv < 0 || mv > 1) return '主阈值必须是 0 到 1 之间的数字（如 0.28）';
    if(cw){
      var ws = cw.split(',').map(function(s){ return s.trim(); });
      if(ws.length > 8) return '自定义唤醒词最多 8 个';
      for(var i = 0; i < ws.length; i++) if(!/^[a-z]+(?: [a-z]+)*$/.test(ws[i])) return '自定义唤醒词只能是小写拼音字母和空格，并用英文逗号分隔';
      var ts = ct ? ct.split(',').map(function(s){ return s.trim(); }) : [];
      if(ts.length !== ws.length) return '自定义阈值数量必须与自定义唤醒词一致（当前 ' + ws.length + ' 个词、' + ts.length + ' 个阈值）';
      for(var j = 0; j < ts.length; j++){ var v = Number(ts[j]); if(!ts[j] || !isFinite(v) || v < 0 || v > 1) return '自定义阈值必须是 0 到 1 之间的数字'; }
    } else if(ct){ return '未填写自定义唤醒词时，自定义阈值请留空'; }
    return '';
  }
  function fmtUptime(s){
    s = Number(s || 0);
    var d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
    if(d > 0) return d + '天 ' + h + '小时';
    if(h > 0) return h + '小时 ' + m + '分';
    return m + '分钟';
  }
  function fmtMinutes(m){
    m = Math.floor(Number(m || 0));
    if(m <= 0) return '--';
    var h = Math.floor(m / 60), mm = m % 60;
    return h > 0 ? (h + ' 小时 ' + mm + ' 分钟') : (mm + ' 分钟');
  }
  function fmtTime(ts){
    if(!ts) return '--';
    try { return new Date(Number(ts) * 1000).toLocaleString(); } catch(e){ return '--'; }
  }
  function setConn(on, host){
    var p = $('devConnPill'), t = $('devConnText');
    if(p){
      p.textContent = on ? '已连接' : '未连接';
      p.className = 'pill ' + (on ? 'ok' : 'bad');
    }
    if(t){
      t.textContent = on
        ? ('已连接设备 ' + (host || state.host || '') + ' · 设备管理按板块整合在控制台内')
        : '未连接设备管理服务；请确认已安装并启动 Panel 后端 (:3000)';
    }
  }
  async function ensureConnected(force){
    if(state.connected && !force) return true;
    var r = await panelApi('/api/status');
    if(r.ok && r.data && !r.data.error){
      state.connected = true;
      if(!state.host && r.data.wifi_ip) state.host = r.data.wifi_ip;
      setConn(true, state.host);
      return true;
    }
    if(!state.host){
      var hub = getHub ? getHub() : null;
      if(hub && hub.device_host) state.host = hub.device_host;
    }
    if(!state.host){
      var hr = await api('api/hub');
      if(hr && hr.data && hr.data.device_host) state.host = hr.data.device_host;
    }
    if(state.host){
      var c = await panelApi('/api/connect', jsonOpts('POST', { host: state.host }));
      if(c.ok && c.data && !c.data.error && (c.data.xwebd_connected || c.data.ok === true)){
        state.connected = true;
        setConn(true, state.host);
        return true;
      }
    }
    state.connected = false;
    setConn(false, state.host);
    return false;
  }

  function stopDemoTimer(){
    if(state.demoTimer){ clearInterval(state.demoTimer); state.demoTimer = null; }
  }
  function stopAssistantLive(){
    if(state.assistantTimer){ clearInterval(state.assistantTimer); state.assistantTimer = null; }
  }
  async function activate(name){
    if(!name || name === 'overview'){
      stopDemoTimer();
      stopAssistantLive();
      await ensureConnected(false);
      await renderOverviewPanel();
      return;
    }
    if(name !== 'plugins') stopDemoTimer();
    if(name !== 'assistant') stopAssistantLive();
    state.active = name;
    await ensureConnected(false);
    if(window.XZCore && window.XZCore.refreshPluginTabs) window.XZCore.refreshPluginTabs();
    await renderActive();
  }
  async function overview(){
    stopDemoTimer();
    stopAssistantLive();
    await ensureConnected(false);
    await renderOverviewPanel();
  }
  async function refresh(force){
    if(force) state.connected = false;
    await ensureConnected(force);
    await renderActive();
  }
  async function refreshActive(){
    if(state.active && state.active !== 'overview'){ await refresh(true); }
    else { state.connected = false; await ensureConnected(true); await renderOverviewPanel(); }
  }
  async function renderActive(){
    var body = sectionBody();
    if(!body) return;
    body.innerHTML = '<div class="dev-loading">加载中…</div>';
    try{
      if(!state.connected){
        body.innerHTML = '<div class="card"><div class="dev-banner bad">设备管理服务未连接。请确认 Panel 后端已启动，并检查设备 IP 配置。</div>' +
          '<button class="btn primary" id="devRetryConn" type="button">重新连接</button></div>';
        bind('devRetryConn', function(){ refresh(true); });
        return;
      }
      if(state.active === 'plugins') await renderPlugins();
      else if(state.active === 'assistant') await renderAssistant();
      else if(state.active === 'files') await renderFiles();
      else if(state.active === 'logs') await renderLogs();
      else if(state.active === 'processes') await renderProcesses();
      else if(state.active === 'system') await renderSystem();
    }catch(e){
      body.innerHTML = '<div class="card"><div class="dev-banner bad">加载失败：' + esc(e && e.message || e) + '</div></div>';
    }
  }

  /* ==================== 概览里的设备运行状态（原设备状态板块融合） ==================== */
  async function renderOverviewPanel(){
    var box = $('overviewDeviceStatus');
    if(!box) return;
    if(!state.connected){
      box.innerHTML = '<div class="card" style="margin-top:14px"><div class="dev-banner warn">设备管理服务未连接；请确认 Panel 后端已启动。</div></div>';
      return;
    }
    box.innerHTML = '<div class="dev-loading">加载设备运行状态…</div>';
    try{
      var rs = await Promise.all([
        panelApi('/api/status'),
        panelApi('/api/plugin/battery/status'),
        panelApi('/api/xwebd/diag')
      ]);
      var st = (rs[0].data && !rs[0].data.error) ? rs[0].data : {};
      var bt = (rs[1].data && !rs[1].data.error) ? rs[1].data : {};
      var diag = (rs[2].data && !rs[2].data.error) ? rs[2].data : {};
      var tempC = Number(st.temp_c);
      var loadStr = st.load_avg ? String(st.load_avg).split(/\s+/).slice(0, 3).join(' ') : '';
      var envTxt = (isFinite(tempC) && tempC > 0) ? (tempC.toFixed(1) + '°C') : (loadStr ? ('负载 ' + loadStr) : '--');
      var memTotal = Number(st.mem_total_kb || 0), memFree = Number(st.mem_free_kb || 0), memCached = Number(st.mem_cached_kb || 0);
      var memUsed = Math.max(0, memTotal - memFree - memCached);
      var memPct = memTotal > 0 ? Math.max(0, Math.min(100, Math.round(memUsed * 100 / memTotal))) : 0;
      var diskTotal = Number(st.disk_total_kb || 0), diskFree = Number(st.disk_free_kb || 0);
      var diskUsed = diskTotal > 0 ? Math.max(0, diskTotal - diskFree) : 0;
      var diskPct = diskTotal > 0 ? Math.max(0, Math.min(100, Math.round(diskUsed * 100 / diskTotal))) : 0;
      var items = [
        ['设备型号', st.model || '--'],
        ['CPU', st.cpu || '--'],
        ['CPU 占用', (st.cpu_usage != null ? st.cpu_usage + '%' : '--')],
        ['环境 / 负载', envTxt],
        ['运行时间', fmtUptime(st.uptime_s)],
        ['语音助手', st.assistant_running ? ('运行中 ' + (st.assistant_version || '')) : (st.assistant_installed ? '未运行' : '未安装')],
        ['xwebd 自检', diag.summary || ((diag.items && diag.items.length) ? (diag.items.length + ' 项') : '--')],
        ['内核', (st.kernel || '--').split(' ').slice(0, 3).join(' ') || '--']
      ];
      var statsHtml = items.map(function(x){
        return '<div class="dev-stat"><div class="k">' + esc(x[0]) + '</div><div class="v">' + esc(x[1]) + '</div></div>';
      }).join('');
      function meterCls(pct){ return pct >= 90 ? ' bad' : (pct >= 75 ? ' warn' : ''); }
      function meterRow(label, pct, detail){
        return '<div class="dev-meter"><div class="dev-meter-head"><span>' + esc(label) + ' ' + esc(pct + '%') + '</span><b>' + esc(detail) + '</b></div>' +
          '<div class="dev-meter-track"><div class="dev-meter-fill' + meterCls(pct) + '" style="width:' + pct + '%"></div></div></div>';
      }
      var meterHtml = '<div class="dev-meter-list">' +
        meterRow('内存占用', memPct, memTotal > 0 ? (fmtSize(memUsed * 1024) + ' / ' + fmtSize(memTotal * 1024)) : '--') +
        meterRow('存储占用', diskPct, diskTotal > 0 ? (fmtSize(diskUsed * 1024) + ' / ' + fmtSize(diskTotal * 1024)) : '--') +
        '</div>';
      var batteryHtml = '';
      if(bt.voltage_uv){
        var v = (Number(bt.voltage_uv) / 1000000).toFixed(2) + ' V';
        var i = (Math.abs(Number(bt.current_ua || 0)) / 1000).toFixed(0) + ' mA';
        var brows = [];
        brows.push(['电池状态', (bt.charging ? '充电中' : '放电/待机') + (bt.status ? '（' + bt.status + '）' : '')]);
        brows.push(['当前电量', (bt.capacity != null ? bt.capacity : '--') + '%']);
        brows.push(['电池电压', v]);
        brows.push(['电池电流', i]);
        if(bt.est_full_mah > 0) brows.push(['估算容量', bt.est_full_mah + ' mAh']);
        if(bt.charging && bt.est_charge_min > 0) brows.push(['预计充满', fmtMinutes(bt.est_charge_min)]);
        else if(!bt.charging && bt.est_remain_min > 0) brows.push(['预计可用', fmtMinutes(bt.est_remain_min)]);
        if(bt.fake_low_flag) brows.push(['低电标记', '已触发']);
        batteryHtml = '<div class="plugin-detail" style="margin-top:10px"><div style="font-weight:800;color:var(--accent);margin-bottom:4px">电池详情</div>' +
          brows.map(function(r){ return '<div class="dev-line"><span>' + esc(r[0]) + '</span><b>' + esc(r[1]) + '</b></div>'; }).join('') + '</div>';
      }
      var diagHtml = '';
      if(diag.items && diag.items.length){
        diagHtml = '<details class="plugin-detail" style="margin-top:10px"><summary style="cursor:pointer;font-weight:700;color:var(--accent)">查看 xwebd 自检明细（' + diag.items.length + ' 项）</summary>' +
          '<ul class="diag-list" style="margin-top:8px">' + diag.items.map(function(it){
            return '<li><span>' + esc(it.name) + '</span><b class="' + (it.ok ? 'ok' : 'bad') + '">' + esc(it.message || (it.ok ? '正常' : '异常')) + '</b></li>';
          }).join('') + '</ul></details>';
      }
      box.innerHTML =
        '<div class="card" style="margin-top:14px">' +
          '<div class="card-head"><h2>设备运行状态</h2>' +
            '<div class="inline-actions"><span class="hint">' + esc((st.kernel || '').split(' ').slice(0, 3).join(' ')) + '</span>' +
            '<button class="btn sm ghost" id="ovDevRefresh" type="button">刷新</button></div>' +
          '</div>' +
          '<div class="dev-grid">' + statsHtml + '</div>' + meterHtml +
          batteryHtml + diagHtml +
        '</div>';
      bind('ovDevRefresh', function(){ renderOverviewPanel(); });
    }catch(e){
      box.innerHTML = '<div class="card" style="margin-top:14px"><div class="dev-banner bad">设备运行状态读取失败：' + esc(e && e.message || e) + '</div></div>';
    }
  }

  /* ==================== 插件与表情包 ==================== */
  async function renderPlugins(forceRepo){
    stopDemoTimer();
    state.alarmEditId = null;
    var rs = await Promise.all([
      panelApi('/api/plugins'),
      panelApi('/api/plugin/eyes/status'),
      panelApi('/api/services'),
      panelApi('/api/backlight'),
      panelApi('/api/plugin/wakecfg/config'),
      panelApi('/api/plugin/battery/status'),
      panelApi('/api/plugin/battery/config'),
      panelApi('/api/plugins/repo/settings'),
      panelApi('/api/plugin/alarm/list').catch(function(){ return {}; }),
      panelApi('/api/plugin/wake_reply/config').catch(function(){ return {}; }),
      panelApi('/api/music/tf_folder').catch(function(){ return null; }),
      panelApi('/api/music/device/status').catch(function(){ return null; })
    ]);
    var installedDoc = (rs[0].data && !rs[0].data.error) ? rs[0].data : {};
    var installed = installedDoc.plugins || [];
    if(window.XZCore && window.XZCore.applyPluginTabs) window.XZCore.applyPluginTabs(installed.map(function(p){ return p.name; }));
    var repo = state.repoCache || null;
    var repoErr = '';
    var eyes = (rs[1].data && !rs[1].data.error) ? rs[1].data : null;
    var svcs = (rs[2].data && !rs[2].data.error) ? rs[2].data : {};
    var bl = (rs[3].data && !rs[3].data.error) ? rs[3].data : {};
    var wake = (rs[4].data && !rs[4].data.error) ? rs[4].data : {};
    var batt = (rs[5].data && !rs[5].data.error) ? rs[5].data : {};
    var bcfg = (rs[6].data && !rs[6].data.error) ? rs[6].data : {};
    var repoSettings = (rs[7].data && !rs[7].data.error) ? rs[7].data : {mode:'direct', custom:'', presets:[]};
    var alarmDoc = (rs[8] && rs[8].data && !rs[8].data.error) ? rs[8].data : null;
    var wakeReply = (rs[9] && rs[9].data && !rs[9].data.error) ? rs[9].data : {};
    var musicFolderDoc = (rs[10] && rs[10].data && !rs[10].data.error) ? rs[10].data : {};
    var musicDevDoc = (rs[11] && rs[11].data && !rs[11].data.error) ? rs[11].data : {};
    state.repoProxy = { mode: repoSettings.mode || 'direct', custom: repoSettings.custom || '', presets: repoSettings.presets || [] };
    state.eyes = eyes;
    var installedMap = {};
    installed.forEach(function(p){ installedMap[p.name] = p; });
    var installedView = applyPluginOrder(installed.slice());

    function alarmKindName(k){ return k === 'countdown' ? '倒计时' : (k === 'reminder' ? '定时提醒' : (k === 'annual' ? '节日提醒' : '闹钟')); }
    function pad2(n){ n = Math.max(0, Math.floor(Number(n) || 0)); return (n < 10 ? '0' : '') + n; }
    function fmtDur(sec){
      sec = Math.max(0, Math.floor(Number(sec) || 0));
      var h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
      return (h > 0 ? (h + ':' + pad2(m)) : pad2(m)) + ':' + pad2(s);
    }
    function alarmDaysText(mask){
      mask = Number(mask) || 0;
      if(mask === 0) return '仅一次';
      if(mask === 127) return '每天';
      if(mask === 62) return '工作日';
      if(mask === 65) return '周末';
      var names = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'], out = [];
      for(var i = 0; i < 7; i++) if(mask & (1 << i)) out.push(names[i]);
      return out.length ? out.join('、') : '仅一次';
    }
    function alarmDesc(it, now){
      if(it.kind === 'countdown'){
        if(Number(it.timer_mode) === 1){
          var el = Number(it.timer_running) === 1
            ? Number(it.timer_accum || 0) + Math.max(0, now - Number(it.timer_start || now))
            : Number(it.timer_paused || 0);
          return (Number(it.timer_running) === 1 ? '正计时中 ' : '正计时已暂停 ') + fmtDur(el);
        }
        if(it.enabled && Number(it.timer_running) === 0 && Number(it.timer_paused) > 0)
          return '已暂停 剩余 ' + fmtDur(it.timer_paused);
        var rem = Math.max(0, Number(it.epoch || 0) - now);
        return it.enabled ? ('剩余 ' + fmtDur(rem)) : '已结束';
      }
      if(it.kind === 'reminder') return (it.date || '') + ' ' + (it.time || '');
      if(it.kind === 'annual'){
        var ad = String(it.date || '');
        if(typeof it.days_left === 'number' && it.days_left >= 0){
          var nd = String(it.next_date || '').slice(5);
          return (it.days_left === 0 ? '今天' : ('还有 ' + it.days_left + ' 天')) +
            (nd ? (' · ' + nd) : '') + (it.time ? (' ' + it.time) : '');
        }
        if(ad.indexOf('CN:') === 0) return '每年 ' + (it.title || ad.slice(3)) + ' ' + (it.time || '') + '（农历/节气）';
        return '每年 ' + ad + ' ' + (it.time || '');
      }
      if(Number(it.epoch) > 0){
        var d = new Date(Number(it.epoch) * 1000);
        return (d.getMonth() + 1) + '月' + d.getDate() + '日 ' + (it.time || '');
      }
      return alarmDaysText(it.days) + ' ' + (it.time || '');
    }
    function renderAlarmSection(doc){
      var items = (doc && doc.items) || [];
      var now = (doc && doc.now) || Math.floor(Date.now() / 1000);
      var rows = items.map(function(it){
        return '<div class="alarm-item"><div class="alarm-main"><b>' + esc(it.title || alarmKindName(it.kind)) + '</b> ' +
          pill(alarmKindName(it.kind), 'muted') + ' <span class="hint">' + esc(alarmDesc(it, now)) + '</span></div>' +
          '<div class="inline-actions" style="margin:0"><label class="hint nowrap" style="display:inline-flex;align-items:center;gap:5px"><input class="dev-switch" type="checkbox" data-alarm-toggle="' + it.id + '"' + (it.enabled ? ' checked' : '') + '>启用</label>' +
          '<button class="btn sm" data-alarm-edit="' + it.id + '" type="button">编辑</button>' +
          '<button class="btn sm danger" data-alarm-del="' + it.id + '" type="button">删除</button></div></div>';
      }).join('');
      var acfg = (doc && doc.config) || {};
      var voiceOn = acfg.voice_enable !== 0;
      var chimeOn = acfg.chime_enable !== 0;
      var customOn = acfg.custom_chime_enable === 1;
      var customExists = acfg.custom_chime_exists === 1;
      var ttsReady = acfg.tts_ready === 1;
      return '<div class="plugin-detail plugin-settings alarm-panel">' +
        '<div class="plugin-set-row"><span>内容语音播报</span><input id="devAlarmVoice" class="dev-switch" type="checkbox"' + (voiceOn ? ' checked' : '') + '></div>' +
        '<div class="plugin-set-row"><span>响铃提示音</span><input id="devAlarmChime" class="dev-switch" type="checkbox"' + (chimeOn ? ' checked' : '') + '></div>' +
        '<div class="plugin-set-row"><span>自定义提示音</span><input id="devAlarmCustom" class="dev-switch" type="checkbox"' + (customOn ? ' checked' : '') + '></div>' +
        '<div class="dev-form-grid" style="margin-top:8px">' +
          '<label class="cfg-field">类型<select id="devAlarmKind"><option value="alarm">闹钟</option><option value="countdown">倒计时</option><option value="reminder">定时/日程提醒</option><option value="annual">节日提醒</option></select></label>' +
          '<label class="cfg-field">名称<input id="devAlarmTitle" type="text" placeholder="例如 起床 / 喝水"></label>' +
          '<label class="cfg-field alarm-f" data-kinds="alarm,reminder">时间<input id="devAlarmTime" type="time" value="07:30"></label>' +
          '<label class="cfg-field alarm-f" data-kinds="countdown">倒计时<span class="dev-hms-row"><input id="devAlarmH" type="number" min="0" max="167" value="0" aria-label="小时"><span>时</span><input id="devAlarmM" type="number" min="0" max="59" value="10" aria-label="分钟"><span>分</span><input id="devAlarmS" type="number" min="0" max="59" value="0" aria-label="秒"><span>秒</span></span></label>' +
          '<label class="cfg-field alarm-f" data-kinds="reminder">提醒日期<input id="devAlarmDate" type="date"></label>' +
          '<div class="cfg-field alarm-f" data-kinds="alarm">重复<div class="dev-repeat-wrap"><div class="dev-repeat-row" id="devAlarmRepeat">' +
            [['0','仅一次'],['127','每天'],['62','工作日'],['65','周末'],['custom','自定义']].map(function(m){
              return '<label class="dev-repeat-chip"><input type="radio" name="devAlarmRepeat" value="' + m[0] + '"' + (m[0] === '127' ? ' checked' : '') + '><span>' + m[1] + '</span></label>';
            }).join('') +
          '</div><div class="dev-weekday-row" id="devAlarmWeekRow" hidden>' +
            ['日','一','二','三','四','五','六'].map(function(dn, idx){
              return '<label class="dev-day-chip"><input type="checkbox" name="devAlarmWd" value="' + (1 << idx) + '"><span>' + dn + '</span></label>';
            }).join('') +
          '</div></div></div>' +
          '<label class="cfg-field alarm-f" data-kinds="annual">选择节日<select id="devAlarmHoliday"><option value="">自定义</option>' + ALARM_HOLIDAYS.map(function(h){ var lbl = esc(h[0]) + (h[1].indexOf('CN:') === 0 ? '（中国节日）' : '（' + h[1] + '）'); return '<option value="' + esc(h[0] + '|' + h[1]) + '">' + lbl + '</option>'; }).join('') + '</select></label>' +
          '<label class="cfg-field alarm-f" data-kinds="annual" id="devAlarmMDRow">自定义月-日<input id="devAlarmMD" type="text" placeholder="10-01"></label>' +
        '</div>' +
        '<div class="inline-actions" style="margin-top:8px"><button class="btn sm primary" id="devAlarmSave" type="button">添加定时</button>' +
          '<button class="btn sm ghost" id="devAlarmReset" type="button">清空编辑</button>' +
          '<span class="hint" id="devAlarmHint"></span></div>' +
        '<div class="alarm-list">' + (rows || '<div class="hint" style="padding:4px 2px">暂无定时，添加一个闹钟或倒计时吧</div>') + '</div>' +
      '</div>';
    }

    var installedHtml = installedView.length ? '<div class="plugin-grid">' + installedView.map(function(p, pidx){
      var meta = PLUGIN_META[p.name] || { cn: p.name, desc: '设备插件' };
      var statusPill = p.disabled ? pill('已停用','bad') : (p.online ? pill('运行中','ok') : pill('离线','warn'));
      var extra = '';
      if(p.name === 'eyes' && eyes){
        var curStyle = eyes.style || '';
        var styleList = Array.isArray(eyes.styles) ? eyes.styles : [];
        var packs = [
          { id: '', name: '原厂动画', desc: '系统默认表情' },
          { id: 'karen', name: '凯伦像素眼', desc: '18 种情绪像素眼' },
          { id: 'oled', name: 'OLED 灵动大眼', desc: '18 种情绪平滑矢量大眼' }
        ];
        packs = packs.filter(function(pk){ return pk.id === '' || styleList.indexOf(pk.id) >= 0; });
        styleList.forEach(function(sid){ if(sid && !packs.some(function(pk){ return pk.id === sid; })) packs.push({ id: sid, name: sid, desc: sid }); });
        var packHtml = packs.map(function(pk){
          var has = pk.id === '' || styleList.indexOf(pk.id) >= 0;
          var on = curStyle === pk.id;
          var btn = pk.id === ''
            ? '<button class="btn sm' + (on ? '' : ' primary') + '" data-eyes-reset="1" type="button"' + (on ? ' disabled' : '') + '>' + (on ? '使用中' : '切换') + '</button>'
            : '<button class="btn sm' + (on ? '' : ' primary') + '" data-eyes-apply="' + pk.id + '" type="button"' + (on || !has ? ' disabled' : '') + '>' + (on ? '使用中' : (has ? '切换' : '未安装')) + '</button>';
          var delBtn = (pk.id !== '' && has) ? '<button class="btn sm danger" data-eyes-delete="' + pk.id + '" type="button">删除</button>' : '';
          return '<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;background:rgba(6,11,21,.55);border:1px solid ' + (on ? 'var(--accent)' : 'var(--line2, rgba(255,255,255,.12))') + ';border-radius:10px;padding:8px;min-width:0">' +
            '<div style="min-width:0;display:flex;align-items:center;gap:6px;flex-wrap:wrap"><b style="font-size:12px">' + esc(pk.name) + '</b>' + (on ? pill('当前','ok') : (has ? pill('可用','muted') : pill('未安装','warn'))) + '<button type="button" class="plugin-help" data-plugin-tip="' + esc(pk.desc || pk.name) + '" aria-label="风格说明">?</button></div>' +
            '<div style="display:flex;gap:6px;flex-wrap:wrap;flex:0 0 auto">' + btn + delBtn + '</div></div>';
        }).join('');
        var curName = curStyle === 'karen' ? '凯伦像素眼' : (curStyle === 'oled' ? 'OLED 灵动大眼' : '原厂动画');
        extra = '<div class="plugin-detail" style="display:flex;align-items:center;gap:8px;flex-wrap:wrap"><span class="pill ok" style="font-size:13px;padding:4px 10px;font-weight:800">当前风格：' + esc(curName) + '</span><span class="hint">已挂载 ' + esc(eyes.mounted != null ? eyes.mounted : '--') + ' 个文件' +
          (eyes.merged ? ' · 目录合并生效' : '') + '</span></div>' +
          '<details class="plugin-fold"><summary>表情风格切换</summary><div style="display:flex;flex-direction:column;gap:7px;margin:8px 0">' + packHtml + '</div></details>';
      }
      if(p.name === 'lights'){
        var blRaw = Number(bl.brightness != null ? bl.brightness : 400);
        var blPct = Math.max(1, Math.min(100, Math.round(blRaw / 9)));
        var persistOn = Number(bl.enable || 0) === 1;
        var ledOn = !!(svcs.led && svcs.led.enabled);
        var keyOn = !!(svcs.key_backlight && svcs.key_backlight.enabled === true);
        extra = '<details class="plugin-fold"><summary>灯控设置</summary><div class="plugin-detail plugin-settings">' +
          '<div class="plugin-set-row"><span>屏幕亮度</span><input id="plgBlSlider" type="range" min="1" max="100" step="1" value="' + blPct + '"><output id="plgBlOut">' + blPct + '%</output></div>' +
          '<div class="plugin-set-row"><span>持久生效</span><input id="plgBlPersist" class="dev-switch" type="checkbox"' + (persistOn ? ' checked' : '') + '></div>' +
          '<div class="plugin-set-row"><span title="只受自身开关控制，不受息屏/时钟影响">呼吸头灯</span><input id="plgLed" class="dev-switch" type="checkbox"' + (ledOn ? ' checked' : '') + '></div>' +
          '<div class="plugin-set-row"><span title="总开关：关闭后任何场景都不点亮；开启后随息屏/唤醒自动控制">按键背灯</span><input id="plgKeyBl" class="dev-switch" type="checkbox"' + (keyOn ? ' checked' : '') + '></div>' +
          '</div></details>';
      }
      if(p.name === 'alarm'){
        extra += '<details class="plugin-fold"><summary>闹钟与定时设置</summary>' + renderAlarmSection(alarmDoc) + '</details>';
      }
      if(p.name === 'wakecfg' && wake && wake.available !== false && wake.main_word !== undefined){
        extra += '<details class="plugin-fold"><summary>唤醒词设置</summary><div class="plugin-detail plugin-settings">' + wakeFormHtml('plgWake', wake) + '</div></details>';
      }
      if(p.name === 'wake_reply' && wakeReply && wakeReply.tones && wakeReply.tones.length){
        var wrMode = wakeReply.mode === 'voice' ? 'voice' : 'tone';
        var wrToneMode = wrMode === 'tone';
        var wrTone = Number(wakeReply.tone || 1);
        var wrToneOpts = wakeReply.tones.map(function(t){
          return '<option value="' + esc(t.id) + '"' + (Number(t.id) === wrTone ? ' selected' : '') + '>' + esc(t.name) + '</option>';
        }).join('');
        extra += '<details class="plugin-fold"><summary>唤醒回复设置</summary><div class="plugin-detail plugin-settings">' +
          '<div class="dev-form-grid">' +
            '<label class="cfg-field">回复方式<select id="plgWakeReplyMode"><option value="tone"' + (wrMode === 'tone' ? ' selected' : '') + '>消息提示音</option><option value="voice"' + (wrMode === 'voice' ? ' selected' : '') + '>人声回复</option></select></label>' +
            '<label class="cfg-field" id="plgWakeReplyToneField" style="' + (wrToneMode ? '' : 'opacity:.55;') + '">提示音<select id="plgWakeReplyTone"' + (wrToneMode ? '' : ' disabled') + '>' + wrToneOpts + '</select></label>' +
          '</div>' +
          '<div class="inline-actions" style="margin-top:8px"><button class="btn sm primary" id="plgWakeReplySave" type="button">保存</button><button class="btn sm" id="plgWakeReplyPreview" type="button"' + (wrToneMode ? '' : ' disabled') + '>试听</button><span class="hint" id="plgWakeReplyHint">' + (wrToneMode ? '5 种固定提示音，不随机' : '人声模式不使用提示音') + '</span></div>' +
          '<div class="hint" style="margin-top:4px">卸载插件后自动回退人声回复</div>' +
        '</div></details>';
      }
      if(p.name === 'battery' && batt && batt.voltage_uv > 0){
        var bv = (Number(batt.voltage_uv) / 1000000).toFixed(2) + ' V';
        var bc = (Math.abs(Number(batt.current_ua || 0)) / 1000).toFixed(0) + ' mA';
        var fullPromptOn = Number(bcfg.full_prompt_enable != null ? bcfg.full_prompt_enable : 1) !== 0;
        extra += '<details class="plugin-fold"><summary>电池与提示音设置</summary><div class="plugin-detail plugin-settings">' +
          '<div class="plugin-set-row"><span>电池电压</span><b>' + esc(bv) + '</b></div>' +
          '<div class="plugin-set-row"><span>电流</span><b>' + esc(bc) + '</b></div>' +
          '<div class="plugin-set-row"><span>电量</span><b>' + esc(batt.capacity != null ? batt.capacity : '--') + '%' + (batt.charging ? ' · 充电中' : '') + '</b></div>' +
          (batt.est_full_mah > 0 ? '<div class="plugin-set-row"><span>估算容量</span><b>' + esc(batt.est_full_mah) + ' mAh</b></div>' : '') +
          '<div class="plugin-set-row"><span>满电提示音</span><input id="plgBattFullPrompt" class="dev-switch" type="checkbox"' + (fullPromptOn ? ' checked' : '') + '></div>' +
          '</div></details>';
      }
      if(p.name === 'music'){
        var mf = typeof musicFolderDoc.text === 'string' ? musicFolderDoc.text : '';
        var mm = (musicDevDoc && musicDevDoc.mode) ? musicDevDoc.mode : 'order';
        var modeDefs = [['order','顺序播放'],['random','随机播放'],['repeat','列表循环'],['one','单曲循环']];
        var modeOpts = modeDefs.map(function(x){ return '<option value="' + x[0] + '"' + (x[0] === mm ? ' selected' : '') + '>' + x[1] + '</option>'; }).join('');
        extra += '<details class="plugin-fold"><summary>音乐设置</summary><div class="plugin-detail plugin-settings">' +
          '<label class="cfg-field">播放模式<select id="plgMusicMode">' + modeOpts + '</select></label>' +
          '<label class="cfg-field">TF 卡音乐文件夹<textarea id="plgMusicFolder" rows="2" placeholder="/mnt/udisk/music">' + esc(mf) + '</textarea></label>' +
          '<div class="inline-actions" style="margin-top:4px"><button class="btn sm primary" id="plgMusicSave" type="button">保存音乐设置</button><button class="btn sm" id="plgMusicReset" type="button">恢复默认文件夹</button><span class="hint" id="plgMusicHint">留空扫描默认目录</span></div>' +
          '<div class="hint">TF 路径支持 /mnt/ 下任意文件夹或 /var/upgrade/music，每行一个（最多 8 个）；保存后设备音乐界面实时生效。</div>' +
        '</div></details>';
      }
      var extraBtns = '';
      if(p.name === 'files') extraBtns += '<button class="btn sm primary" data-open-tab="files" type="button">进入</button>';
      if(p.name === 'procs') extraBtns += '<button class="btn sm primary" data-open-tab="processes" type="button">进入</button>';
      var tipText = meta.desc || '设备插件';
      if(p.name === 'alarm') tipText = '闹钟 / 倒计时 / 定时提醒 / 节日提醒。倒计时支持时、分、秒（最长 7 天）；闹钟重复支持仅一次、每天、工作日、周末，也可点「自定义」勾选星期几；节日提醒会显示距离下一个节日的天数，到节日设定时间提醒。内容语音播报：接入 HA 后到点播报自定义名称；未接入时用内置类型提示音，均不占设备存储。自定义提示音：上传 /var/upgrade/alarm_custom.mp3 或 alarm_custom.wav（WAV 16-bit PCM 或 MP3，建议 16kHz 单声道，≤512KB）后开启开关。语音可添加：设一个明天早上7点的闹钟/倒计时10分钟/提醒我下午3点喝水。';
      if(p.name === 'wakecfg') tipText = '唤醒词设置：主唤醒词用小写拼音和空格（默认 zhi ban zhi ban / 阈值 0.28）；自定义唤醒词英文逗号分隔（如 xiao zhi xiao zhi,ni hao xiao zhi），阈值数量一一对应（如 0.34,0.36），每项 0~1；修改后需重启设备生效；填错可点恢复默认。';
      if(p.name === 'wake_reply') tipText = '唤醒回复：可选人声回复或消息提示音；提示音内置 5 种固定音效，不随机，可试听并切换。卸载插件后自动回退人声回复。';
      if(p.name === 'radio') tipText = '收音机：116 个网络电台，上下滑动平滑选台、左右滑动切分类，播放时自动息屏后台继续；停用后桌面「收音机」入口也会自动隐藏。';
      if(p.name === 'music') tipText += '。展开「音乐设置」可设置播放模式和 TF 卡自定义音乐文件夹。';
      var sortBar = state.pluginSort ? ('<div class="plugin-sort-bar"><button class="btn sm" data-dev-plugin-move="up" data-plugin-name="' + esc(p.name) + '" type="button"' + (pidx === 0 ? ' disabled' : '') + '>↑ 上移</button><button class="btn sm" data-dev-plugin-move="down" data-plugin-name="' + esc(p.name) + '" type="button"' + (pidx === installedView.length - 1 ? ' disabled' : '') + '>↓ 下移</button></div>') : '';
      return '<div class="plugin-card" data-plugin-card="' + esc(p.name) + '">' + sortBar +
        '<h3>' + esc(meta.cn) + ' <span class="pid">' + esc(p.name) + '</span> ' + statusPill + '<button type="button" class="plugin-help" data-plugin-tip="' + esc(tipText) + '" aria-label="插件说明">?</button></h3>' +
        '<div class="plugin-tags">' +
          (p.pid ? '<span class="pill muted">PID ' + esc(p.pid) + '</span>' : '') +
          (p.mem_kb ? '<span class="pill muted">' + esc(p.mem_kb) + ' KB</span>' : '') +
          (p.restarts ? '<span class="pill warn">重启 ' + esc(p.restarts) + ' 次</span>' : '') +
        '</div>' + extra +
        '<div class="plugin-actions">' +
          extraBtns +
          '<button class="btn sm' + (p.disabled ? ' primary' : '') + '" data-plugin-toggle="' + esc(p.name) + '" data-plugin-disabled="' + (p.disabled ? '1' : '0') + '" type="button">' + (p.disabled ? '启用' : '停用') + '</button>' +
          '<button class="btn sm danger" data-plugin-remove="' + esc(p.name) + '" type="button">卸载</button>' +
        '</div>' +
      '</div>';
    }).join('') + '</div>' : '<div class="sub">暂无已安装插件</div>';

    function buildRepoHtml(repo, repoErr){
      var repoHtml = '';
      if(repo && repo.plugins && repo.plugins.length){
      repoHtml = '<div class="plugin-grid">' + repo.plugins.map(function(p){
        var mf = p.manifest || {};
        var isInstalled = !!(installedMap[p.plugin_name || p.id]);
        var typeLabel = p.type === 'eyes_style' ? '表情包风格包' : (p.type === 'sticker_pack' ? '表情包资源包' : 'xwplug 插件');
        var tags = ['v' + (p.version || '--'), typeLabel];
        if(p.files_count) tags.push(p.files_count + (p.type === 'sticker_pack' ? ' 张表情' : ' 个动画'));
        if(p.stickers_count) tags.push(p.stickers_count + ' 张表情包');
        if(p.sticker_packs_count) tags.push(p.sticker_packs_count + ' 组表情包');
        if(p.size) tags.push(fmtSize(p.size));
        var packs = Array.isArray(mf.sticker_packs) ? mf.sticker_packs : [];
        if(!packs.length && Array.isArray(mf.stickers) && mf.stickers.length){
          packs = [{ id: 'stickers', name: '像素眼表情包', stickers: mf.stickers }];
        }
        var stickerHtml = '';
        packs.forEach(function(pack){
          var stickers = (pack && pack.stickers) || [];
          if(!stickers.length) return;
          var title = (pack.name || '表情包') + ' · ' + stickers.length + ' 张预览';
          stickerHtml += '<details class="plugin-detail"><summary style="cursor:pointer;font-weight:700;color:var(--accent)">' + esc(title) + '</summary>' +
            '<div class="sticker-grid">' + stickers.map(function(st){
              var name = String(st.path || '').split('/').pop();
              var label = name.replace(/\.[^.]+$/, '');
              var rel = p.id + '/' + st.path;
              return '<div class="sticker"><img loading="lazy" alt="' + esc(label) + '" src="' + BASE + 'panel/api/plugins/repo/asset?path=' + encodeURIComponent(rel) + '"><span>' + esc(label) + '</span></div>';
            }).join('') + '</div></details>';
        });
        var btnLabel = p.type === 'sticker_pack' ? (isInstalled ? '重新安装表情包' : '安装表情包') : (isInstalled ? '更新 / 重新安装' : '安装到设备');
        return '<div class="plugin-card' + (isInstalled ? ' installed-yes' : '') + '">' +
          '<h3>' + esc(p.name || p.id) + ' ' + (isInstalled ? pill('已安装','ok') : pill('未安装','muted')) + '</h3>' +
          '<div class="plugin-tags">' + tags.map(function(t){ return '<span class="pill muted">' + esc(t) + '</span>'; }).join('') + '</div>' +
          (function(){
            var desc = p.description || mf.description || '';
            return desc ? '<details class="plugin-detail plugin-intro"><summary>查看插件介绍</summary><div class="plugin-meta" style="margin:4px 0 0">' + esc(desc) + '</div></details>' : '';
          })() +
          stickerHtml +
          '<div class="plugin-actions">' +
            '<button class="btn sm primary" data-repo-install="' + esc(p.id) + '" type="button">' + btnLabel + '</button>' +
          '</div>' +
          '<div class="repo-install-progress" data-repo-progress="' + esc(p.id) + '" style="display:none;margin-top:8px">' +
            '<div style="height:6px;border-radius:3px;background:rgba(255,255,255,.12);overflow:hidden"><div data-repo-progress-bar="1" style="height:100%;width:0%;background:var(--accent,#4aa3ff);transition:width .2s"></div></div>' +
            '<div data-repo-progress-text="1" style="font-size:12px;color:var(--text-muted,#9aa7bd);margin-top:4px">准备中... 0%</div>' +
          '</div>' +
        '</div>';
      }).join('') + '</div>';
    }else{
      repoHtml = '<div class="dev-banner warn">' + esc(repoErr || '插件仓库暂无可安装插件') + '</div>';
      }
      return repoHtml;
    }
    var repoHtml = repo ? buildRepoHtml(repo, '') : '<div class="dev-loading">正在读取插件仓库…</div>';

    var body = sectionBody();
    var repoPresets = (repoSettings.presets && repoSettings.presets.length) ? repoSettings.presets : [
      {id:'direct', name:'GitHub 直连', prefix:''},
      {id:'ghproxy', name:'ghproxy.net', prefix:'https://ghproxy.net/'},
      {id:'ghproxy_com', name:'gh-proxy.com', prefix:'https://gh-proxy.com/'},
      {id:'ghfast', name:'ghfast.top', prefix:'https://ghfast.top/'}
    ];
    var repoProxyMode = repoSettings.mode || 'direct';
    var repoProxyOpts = repoPresets.map(function(p){
      return '<option value="' + esc(p.id) + '"' + (p.id === repoProxyMode ? ' selected' : '') + '>' + esc(p.name) + '</option>';
    }).join('') + '<option value="custom"' + (repoProxyMode === 'custom' ? ' selected' : '') + '>自定义代理</option>';
    var customRowStyle = repoProxyMode === 'custom' ? '' : ' style="display:none"';
    body.innerHTML =
      '<div class="card dev-card">' +
        '<div class="card-head"><h2>已安装插件</h2><div class="inline-actions"><span class="hint">' + (state.pluginSort ? '使用 ↑ ↓ 调整位置，顺序保存在本机浏览器' : 'xwebd 插件网关 · 灯控与扩展设置') + '</span><button class="btn sm' + (state.pluginSort ? ' primary' : ' ghost') + '" id="devPlgSortToggle" type="button">' + (state.pluginSort ? '完成排序' : '调整顺序') + '</button><button class="btn sm ghost" id="devPlgRefresh" type="button">刷新</button></div></div>' +
        '<div id="devEyesStatus"></div>' +
        installedHtml +
      '</div>' +
      '<div class="card dev-card">' +
        '<div class="card-head"><h2>插件仓库 · 可安装</h2><div class="inline-actions">' +
          '<span class="hint" id="devRepoMeta">' + esc(repo && repo.repo ? repo.repo : 'firkerword/xiaozhi-zhiban') + (repo && repo.updated ? ' · ' + repo.updated : '') + '</span>' +
          '<select id="plgGhProxyMode" class="log-select" title="GitHub 下载线路（系统更新共用）">' + repoProxyOpts + '</select>' +
          '<button class="btn sm ghost" id="devRepoRefresh" type="button">刷新插件源</button>' +
        '</div></div>' +
        '<div class="inline-actions plugin-proxy-custom" id="plgGhProxyCustomRow"' + customRowStyle + '>' +
          '<input id="plgGhProxyCustom" class="log-select" type="text" value="' + esc(repoSettings.custom || '') + '" placeholder="https://代理前缀/ 或 https://代理/{url}" style="flex:1;min-width:180px">' +
          '<button class="btn sm primary" id="plgGhProxySave" type="button">保存自定义代理</button>' +
          '<span class="hint">支持前缀或 {url} 占位符</span>' +
        '</div>' +
        '<div id="devRepoBox">' + repoHtml + '</div>' +
      '</div>';

    bind('devPlgRefresh', function(){ renderActive(); });
    bind('devPlgSortToggle', function(){ state.pluginSort = !state.pluginSort; renderActive(); });
    body.querySelectorAll('[data-dev-plugin-move]').forEach(function(btn){ btn.addEventListener('click', function(){
      var name = btn.getAttribute('data-plugin-name');
      var names = installedView.map(function(x){ return x.name; });
      var i = names.indexOf(name);
      if(i < 0) return;
      var j = (btn.getAttribute('data-dev-plugin-move') === 'up') ? i - 1 : i + 1;
      if(j < 0 || j >= names.length) return;
      var tmp = names[i]; names[i] = names[j]; names[j] = tmp;
      savePluginOrder(names);
      renderActive();
    });});
    bind('devRepoRefresh', function(){ loadRepo(true); });
    function bindRepoInstall(scope){
      if(!scope) return;
      scope.querySelectorAll('[data-repo-install]').forEach(function(btn){
        btn.addEventListener('click', async function(){
          var id = btn.getAttribute('data-repo-install');
          if(!confirm('确定从插件仓库安装/更新「' + id + '」到设备？')) return;
          var oldText = btn.textContent;
          var card = btn.closest('.plugin-card');
          var prog = card ? card.querySelector('[data-repo-progress]') : null;
          var bar = prog ? prog.querySelector('[data-repo-progress-bar]') : null;
          var txt = prog ? prog.querySelector('[data-repo-progress-text]') : null;
          if(prog) prog.style.display = 'block';
          if(bar) bar.style.width = '0%';
          if(txt) txt.textContent = '准备安装... 0%';
          busyBtn(btn, true, '安装中...');
          var taskId = 'pi' + Date.now().toString(36) + Math.random().toString(36).slice(2, 10);
          var poll = setInterval(async function(){
            try{
              var pr = await panelApi('/api/plugins/repo/install/progress?task_id=' + encodeURIComponent(taskId));
              if(pr && pr.ok && pr.data && pr.data.ok !== false){
                var pct = Math.max(0, Math.min(100, Number(pr.data.progress || 0)));
                if(bar) bar.style.width = pct + '%';
                if(txt) txt.textContent = (pr.data.status || '安装中...') + ' ' + pct + '%';
              }
            }catch(e){}
          }, 300);
          var r = await panelApi('/api/plugins/repo/install', jsonOpts('POST', {id:id, task_id:taskId}));
          clearInterval(poll);
          if(r.ok && r.data && r.data.ok){
            if(bar) bar.style.width = '100%';
            if(txt) txt.textContent = '安装完成 100%';
            busyBtn(btn, false, oldText);
            toast('安装完成：' + id + (r.data.style ? '（风格 ' + r.data.style + ' 已应用）' : ''));
            renderPlugins(false);
          }else{
            busyBtn(btn, false, oldText);
            if(txt) txt.textContent = '安装失败';
            toast('安装失败：' + ((r.data && r.data.error) || ('HTTP ' + r.status)));
          }
        });
      });
    }
    async function loadRepo(force){
      var seq = (state.repoSeq = (state.repoSeq || 0) + 1);
      var box = $('devRepoBox');
      if(!box) return;
      if(!state.repoCache) box.innerHTML = '<div class="dev-loading">正在读取插件仓库…</div>';
      try{
        var rr = await panelApi('/api/plugins/repo' + (force ? '?refresh=1' : ''));
        if(seq !== state.repoSeq) return;
        var rdata = (rr.data && !rr.data.error) ? rr.data : null;
        var rerr = (rr.data && rr.data.error) || (!rr.ok ? '无法连接插件仓库' : '');
        if(rdata){
          state.repoCache = rdata;
          var cur = $('devRepoBox');
          if(cur){ cur.innerHTML = buildRepoHtml(rdata, ''); bindRepoInstall(cur); }
          var meta = $('devRepoMeta');
          if(meta) meta.textContent = (rdata.repo || 'firkerword/xiaozhi-zhiban') + (rdata.updated ? ' · ' + rdata.updated : '');
        }else{
          if(state.repoCache && force){ toast('刷新插件仓库失败：' + rerr); return; }
          var cur2 = $('devRepoBox');
          if(cur2) cur2.innerHTML = buildRepoHtml(null, rerr);
        }
      }catch(e){
        if(seq !== state.repoSeq) return;
        var cur3 = $('devRepoBox');
        if(cur3 && !state.repoCache) cur3.innerHTML = buildRepoHtml(null, '无法连接插件仓库: ' + (e && e.message || e));
      }
    }
    body.querySelectorAll('[data-plugin-toggle]').forEach(function(btn){
      btn.addEventListener('click', async function(){
        var name = btn.getAttribute('data-plugin-toggle');
        var disabled = btn.getAttribute('data-plugin-disabled') !== '1';
        var actionText = disabled ? '停用' : '启用';
        if(disabled && !confirm('确定停用插件「' + name + '」？停用后不会启动该插件，桌面入口（如收音机）也会隐藏；可随时重新启用。')) return;
        busyBtn(btn, true, actionText + '中…');
        var r = await panelApi('/api/plugins/toggle', jsonOpts('POST', {name:name, disabled:disabled}));
        busyBtn(btn, false, actionText);
        if(r.ok && r.data && !r.data.error && r.data.ok !== false){ toast(actionText + '成功：' + name); renderActive(); }
        else toast(actionText + '失败：' + ((r.data && r.data.error) || '未知错误'));
      });
    });
    body.querySelectorAll('[data-plugin-remove]').forEach(function(btn){
      btn.addEventListener('click', async function(){
        var name = btn.getAttribute('data-plugin-remove');
        if(!confirm('确定卸载插件「' + name + '」？')) return;
        busyBtn(btn, true, '卸载中…');
        var r = await panelApi('/api/plugins/remove', jsonOpts('POST', {name:name}));
        busyBtn(btn, false, '卸载');
        if(r.ok && !r.data.error){ toast('已卸载插件 ' + name); renderActive(); }
        else toast('卸载失败：' + ((r.data && r.data.error) || '未知错误'));
      });
    });
    body.querySelectorAll('[data-eyes-apply]').forEach(function(btn){
      btn.addEventListener('click', async function(){
        var style = btn.getAttribute('data-eyes-apply');
        busyBtn(btn, true, '切换中…');
        var r = await panelApi('/api/plugin/eyes/apply', jsonOpts('POST', {style:style}));
        busyBtn(btn, false, '切换');
        if(r.ok && !r.data.error && r.data.ok !== false){ var styleName = style === 'oled' ? 'OLED 灵动大眼' : (style === 'karen' ? '凯伦像素眼' : style); toast('已切换表情包：' + styleName); renderActive(); }
        else toast('切换失败：' + ((r.data && r.data.error) || '未知错误'));
      });
    });
    body.querySelectorAll('[data-eyes-reset]').forEach(function(btn){
      btn.addEventListener('click', async function(){
        if(!confirm('确定恢复原厂动画？将卸载当前表情包挂载。')) return;
        busyBtn(btn, true, '恢复中…');
        var r = await panelApi('/api/plugin/eyes/reset', jsonOpts('POST', {}));
        busyBtn(btn, false, '恢复原厂动画');
        if(r.ok && !r.data.error && r.data.ok !== false){ toast('已恢复原厂动画'); renderActive(); }
        else toast('恢复失败：' + ((r.data && r.data.error) || '未知错误'));
      });
    });
    body.querySelectorAll('[data-eyes-delete]').forEach(function(btn){
      btn.addEventListener('click', async function(){
        var style = btn.getAttribute('data-eyes-delete');
        var styleName = style === 'oled' ? 'OLED 灵动大眼' : (style === 'karen' ? '凯伦像素眼' : style);
        var curWarn = (state.eyes && state.eyes.style === style) ? '当前正在使用，删除后会恢复原厂动画。' : '';
        if(!confirm('确定删除表情包「' + styleName + '」？' + curWarn)) return;
        busyBtn(btn, true, '删除中...');
        var r = await panelApi('/api/plugin/eyes/delete', jsonOpts('POST', {style:style}));
        busyBtn(btn, false, '删除');
        if(r.ok && r.data && !r.data.error && r.data.ok !== false){ toast('已删除表情包：' + styleName); renderActive(); }
        else toast('删除失败：' + ((r.data && r.data.error) || '未知错误'));
      });
    });

    body.querySelectorAll('[data-open-tab]').forEach(function(btn){
      btn.addEventListener('click', function(){
        var tab = btn.getAttribute('data-open-tab');
        var tb = document.querySelector('.tab[data-tab="' + tab + '"]');
        if(tb) tb.click();
      });
    });
    (function initAlarmControls(){
      var kindSel = $('devAlarmKind');
      if(!kindSel) return;
      function repeatMode(){
        var r = body.querySelector('input[name="devAlarmRepeat"]:checked');
        return r ? r.value : '127';
      }
      function setRepeatMode(mode){
        body.querySelectorAll('input[name="devAlarmRepeat"]').forEach(function(r){ r.checked = (r.value === mode); });
      }
      function syncAlarmFields(){
        var k = kindSel.value;
        var hol = $('devAlarmHoliday');
        var annualCustom = k === 'annual' && (!hol || !hol.value);
        body.querySelectorAll('.alarm-f').forEach(function(el){
          var show = (el.getAttribute('data-kinds') || '').split(',').indexOf(k) >= 0;
          if(el.id === 'devAlarmMDRow') show = show && annualCustom;
          el.hidden = !show;
        });
        var weekRow = $('devAlarmWeekRow');
        if(weekRow) weekRow.hidden = !(k === 'alarm' && repeatMode() === 'custom');
        var titleEl = $('devAlarmTitle');
        if(titleEl){
          titleEl.placeholder = k === 'countdown' ? '例如 番茄钟 / 煮面' :
            (k === 'reminder' ? '例如 吃药 / 开会' : (k === 'annual' ? '例如 国庆节 / 生日' : '例如 起床 / 喝水'));
        }
      }
      function resetAlarmForm(){
        state.alarmEditId = null;
        $('devAlarmTitle').value = '';
        $('devAlarmTime').value = '07:30';
        $('devAlarmH').value = '0'; $('devAlarmM').value = '10'; $('devAlarmS').value = '0';
        setRepeatMode('127');
        body.querySelectorAll('input[name="devAlarmWd"]').forEach(function(c){ c.checked = false; });
        var dEl = $('devAlarmDate'); if(dEl) dEl.value = '';
        var md = $('devAlarmMD'); if(md) md.value = '';
        var hs = $('devAlarmHoliday'); if(hs) hs.value = '';
        var sv = $('devAlarmSave'); if(sv) sv.textContent = '添加定时';
        var hint = $('devAlarmHint'); if(hint) hint.textContent = '按类型填写后添加';
        syncAlarmFields();
      }
      kindSel.addEventListener('change', syncAlarmFields);
      body.querySelectorAll('input[name="devAlarmRepeat"]').forEach(function(r){ r.addEventListener('change', syncAlarmFields); });
      syncAlarmFields();
      function bindAlarmCfg(id, key, label){
        var el = $(id); if(!el) return;
        el.addEventListener('change', async function(){
          var body = {}; body[key] = el.checked ? 1 : 0;
          try{
            var r = await panelApi('/api/plugin/alarm/config', jsonOpts('POST', body));
            if(!r.ok || (r.data && r.data.error)) throw new Error((r.data && r.data.error) || '设置失败');
            toast((el.checked ? '已开启' : '已关闭') + label);
          }catch(e){ el.checked = !el.checked; toast('设置失败：' + e.message); }
        });
      }
      bindAlarmCfg('devAlarmVoice', 'voice_enable', '内容语音播报');
      bindAlarmCfg('devAlarmChime', 'chime_enable', '响铃提示音');
      bindAlarmCfg('devAlarmCustom', 'custom_chime_enable', '自定义提示音');
      var holSel = $('devAlarmHoliday');
      if(holSel) holSel.addEventListener('change', function(){
        var v = holSel.value;
        if(v){
          var parts = v.split('|');
          var tEl = $('devAlarmTitle'), mdEl = $('devAlarmMD');
          if(tEl) tEl.value = parts[0] || '';
          if(mdEl) mdEl.value = parts[1] || '';
        }
        syncAlarmFields();
      });
      bind('devAlarmReset', resetAlarmForm);
      bind('devAlarmSave', async function(){
        var btn = $('devAlarmSave'); var kind = kindSel.value;
        var payload = { kind: kind, title: ($('devAlarmTitle').value || '').trim() };
        if(kind === 'countdown'){
          var hh = Math.floor(Number($('devAlarmH').value) || 0);
          var mm = Math.floor(Number($('devAlarmM').value) || 0);
          var ss = Math.floor(Number($('devAlarmS').value) || 0);
          if(hh < 0 || mm < 0 || ss < 0 || hh > 167 || mm > 59 || ss > 59){ toast('倒计时范围：小时 0-167，分钟/秒 0-59'); return; }
          var totalSec = hh * 3600 + mm * 60 + ss;
          if(totalSec <= 0){ toast('请填写大于 0 的倒计时时长'); return; }
          if(totalSec > 604800){ toast('倒计时最长为 7 天'); return; }
          payload.minutes = 0;
          payload.seconds = totalSec;
        }
        else if(kind === 'reminder'){ payload.date = $('devAlarmDate').value; payload.time = $('devAlarmTime').value; }
        else if(kind === 'annual'){
          var hsel = $('devAlarmHoliday');
          var hv = hsel ? hsel.value : '';
          if(hv){
            var hp = hv.split('|');
            payload.date = hp[1];
            if(!payload.title) payload.title = hp[0];
          } else {
            payload.date = ($('devAlarmMD').value || '').trim();
          }
          payload.time = $('devAlarmTime').value;
        }
        else {
          payload.time = $('devAlarmTime').value;
          var rm = repeatMode();
          if(rm === 'custom'){
            var mask = 0;
            body.querySelectorAll('input[name="devAlarmWd"]:checked').forEach(function(c){ mask |= Number(c.value); });
            if(!mask){ toast('自定义重复请至少选择一天'); return; }
            payload.days = mask;
          } else payload.days = Number(rm);
        }
        if(state.alarmEditId != null) payload.id = state.alarmEditId;
        busyBtn(btn, true, '保存中…');
        try{
          var r = await panelApi(state.alarmEditId != null ? '/api/plugin/alarm/update' : '/api/plugin/alarm/add', jsonOpts('POST', payload));
          if(!r.ok || (r.data && r.data.error)) throw new Error((r.data && r.data.error) || '保存失败');
          toast(state.alarmEditId != null ? '定时已修改' : '定时已添加');
          state.alarmEditId = null;
          renderActive();
        }catch(e){ busyBtn(btn, false, state.alarmEditId != null ? '保存修改' : '添加定时'); toast('保存失败：' + e.message); }
      });
      body.querySelectorAll('[data-alarm-toggle]').forEach(function(sw){
        sw.addEventListener('change', async function(){
          var id = Number(sw.getAttribute('data-alarm-toggle'));
          try{
            var r = await panelApi('/api/plugin/alarm/toggle', jsonOpts('POST', {id:id, enabled: sw.checked ? 1 : 0}));
            if(!r.ok || (r.data && r.data.error)) throw new Error((r.data && r.data.error) || '操作失败');
            toast(sw.checked ? '已启用定时' : '已停用定时'); renderActive();
          }catch(e){ sw.checked = !sw.checked; toast('操作失败：' + e.message); }
        });
      });
      body.querySelectorAll('[data-alarm-del]').forEach(function(b){
        b.addEventListener('click', async function(){
          var id = Number(b.getAttribute('data-alarm-del'));
          if(!confirm('确定删除这个定时提醒？')) return;
          busyBtn(b, true, '删除中…');
          try{
            var r = await panelApi('/api/plugin/alarm/delete', jsonOpts('POST', {id:id}));
            if(!r.ok || (r.data && r.data.error)) throw new Error((r.data && r.data.error) || '删除失败');
            toast('已删除定时'); renderActive();
          }catch(e){ busyBtn(b, false, '删除'); toast('删除失败：' + e.message); }
        });
      });
      body.querySelectorAll('[data-alarm-edit]').forEach(function(b){
        b.addEventListener('click', function(){
          var id = Number(b.getAttribute('data-alarm-edit'));
          var items = (alarmDoc && alarmDoc.items) || [];
          var it = null; for(var i = 0; i < items.length; i++) if(items[i].id === id) it = items[i];
          if(!it) return;
          state.alarmEditId = id;
          kindSel.value = it.kind || 'alarm';
          $('devAlarmTitle').value = it.title || '';
          if(it.time) $('devAlarmTime').value = it.time;
          if(it.kind === 'countdown'){
            var now = (alarmDoc && alarmDoc.now) || Math.floor(Date.now() / 1000);
            var rem = (Number(it.timer_running) === 0 && Number(it.timer_paused) > 0)
              ? Number(it.timer_paused)
              : Math.max(0, Number(it.epoch || 0) - now);
            rem = Math.max(1, Math.round(rem));
            $('devAlarmH').value = Math.floor(rem / 3600);
            $('devAlarmM').value = Math.floor((rem % 3600) / 60);
            $('devAlarmS').value = rem % 60;
          } else if(it.kind === 'reminder'){ $('devAlarmDate').value = it.date || ''; }
          else if(it.kind === 'annual'){
            $('devAlarmMD').value = it.date || '';
            var hsel = $('devAlarmHoliday');
            if(hsel){
              hsel.value = '';
              for(var hi = 0; hi < ALARM_HOLIDAYS.length; hi++){
                if(ALARM_HOLIDAYS[hi][1] === it.date){ hsel.value = ALARM_HOLIDAYS[hi][0] + '|' + ALARM_HOLIDAYS[hi][1]; break; }
              }
              syncAlarmFields();
            }
          }
          else {
            var dval = Number(it.days) || 0;
            var mode = [0, 127, 62, 65].indexOf(dval) >= 0 ? String(dval) : 'custom';
            setRepeatMode(mode);
            body.querySelectorAll('input[name="devAlarmWd"]').forEach(function(c){
              c.checked = (mode === 'custom') && ((dval & Number(c.value)) !== 0);
            });
          }
          syncAlarmFields();
          $('devAlarmSave').textContent = '保存修改';
          $('devAlarmHint').textContent = '正在编辑定时 #' + id;
          if(kindSel.scrollIntoView) kindSel.scrollIntoView({behavior:'smooth', block:'center'});
        });
      });
    })();
    var demoRes = {};
    function initDemoTest(body){
      var panel = $('demoTestPanel'), list = $('demoDiagList'); if(!panel || !list) return;
      var items = [
        {key:'online', name:'插件进程'},
        {key:'ping', name:'ping 通信'},
        {key:'echo', name:'echo 回显'},
        {key:'crash', name:'崩溃隔离'}
      ];
      function sleep(ms){ return new Promise(function(res){ setTimeout(res, ms); }); }
      async function dget(path, opts){
        var r = await panelApi(path, opts);
        if(!r.ok || !r.data || r.data.error) throw new Error((r.data && r.data.error) || ('HTTP ' + r.status));
        return r.data;
      }
      function renderRows(){
        list.innerHTML = items.map(function(it){
          return '<div class="diag-item diag-item-pending" data-demo-item="' + it.key + '"><span class="diag-item-icon">–</span><span class="diag-item-name">' + esc(it.name) + '</span><span class="diag-item-msg">未检测</span></div>';
        }).join('');
      }
      function setItem(key, st, msg){
        var el = list.querySelector('[data-demo-item="' + key + '"]'); if(!el) return;
        var cls = 'diag-item ' + (st === 'ok' ? 'diag-item-ok' : (st === 'fail' ? 'diag-item-fail' : 'diag-item-pending'));
        if(el.className !== cls) el.className = cls;
        var ic = el.querySelector('.diag-item-icon');
        if(ic && ic.getAttribute('data-state') !== st){
          ic.setAttribute('data-state', st);
          ic.innerHTML = st === 'running' ? '<span class="diag-icon-spinner"></span>' : (st === 'ok' ? '✓' : (st === 'fail' ? '✗' : '–'));
        }
        var m = el.querySelector('.diag-item-msg');
        if(m && m.textContent !== msg) m.textContent = msg;
      }
      function apply(key, r){ demoRes[key] = r; setItem(key, r.ok ? 'ok' : 'fail', r.msg); }
      function summary(){
        var stEl = $('demoTestState'); if(!stEl) return;
        var safeOk = demoRes.online && demoRes.online.ok && demoRes.ping && demoRes.ping.ok && demoRes.echo && demoRes.echo.ok;
        var crashFail = demoRes.crash && !demoRes.crash.ok;
        var txt = crashFail ? '存在异常' : (safeOk ? (demoRes.crash && demoRes.crash.ok ? '全部通过' : '安全项通过') : '存在异常');
        var color = txt === '存在异常' ? 'var(--bad)' : 'var(--ok)';
        if(stEl.textContent !== txt) stEl.textContent = txt;
        if(stEl.style.color !== color) stEl.style.color = color;
      }
      function stamp(){ var t = $('demoTestTime'); if(t) t.textContent = '最近 ' + new Date().toLocaleTimeString(); }
      async function checkOnline(){
        try{
          var d = await dget('/api/plugins'); var arr = d.plugins || [], p = null;
          for(var i=0;i<arr.length;i++){ if(arr[i].name === 'demo'){ p = arr[i]; break; } }
          if(!p) return {ok:false, msg:'未找到'};
          if(p.disabled) return {ok:false, msg:'已停用'};
          if(!p.online) return {ok:false, msg:'离线'};
          return {ok:true, msg:'通过'};
        }catch(e){ return {ok:false, msg:'读取失败'}; }
      }
      async function checkPing(verbose){
        try{
          var t0 = Date.now(); var d = await dget('/api/plugin/demo/ping'); var ms = Date.now() - t0;
          if(!d || d.ok !== true || d.plugin !== 'demo') return {ok:false, msg:'返回异常'};
          return {ok:true, msg:'通过' + (verbose ? ' ' + ms + 'ms' : '')};
        }catch(e){ return {ok:false, msg:'失败'}; }
      }
      async function checkEcho(verbose){
        try{
          var t0 = Date.now();
          var d = await dget('/api/plugin/demo/echo', jsonOpts('POST', {msg:'hello', source:'test'}));
          var ms = Date.now() - t0;
          if(!d || d.plugin !== 'demo' || d.method !== 'POST') return {ok:false, msg:'字段异常'};
          var b = String(d.body || '');
          if(b.indexOf('hello') < 0 || b.indexOf('test') < 0) return {ok:false, msg:'内容不一致'};
          return {ok:true, msg:'通过' + (verbose ? ' ' + ms + 'ms' : '')};
        }catch(e){ return {ok:false, msg:'失败'}; }
      }
      async function runSafe(manual){
        var stEl = $('demoTestState');
        if(manual){
          renderRows();
          if(demoRes.crash) apply('crash', demoRes.crash);
          ['online','ping','echo'].forEach(function(k){ setItem(k, 'running', '检测中…'); });
          if(stEl){ stEl.textContent = '检测中…'; stEl.style.color = 'var(--accent)'; }
          await sleep(100); apply('online', await checkOnline());
          await sleep(100); apply('ping', await checkPing(true));
          await sleep(100); apply('echo', await checkEcho(true));
        }else{
          apply('online', await checkOnline());
          var p = await checkPing(false);
          var prevP = demoRes.ping;
          if(p.ok && prevP && prevP.ok){ demoRes.ping = p; } else { apply('ping', p); }
          var e = await checkEcho(false);
          var prevE = demoRes.echo;
          if(e.ok && prevE && prevE.ok){ demoRes.echo = e; } else { apply('echo', e); }
        }
        summary(); stamp();
      }
      async function runCrash(){
        setItem('crash', 'running', '测试中…');
        var before = 0;
        try{ var d0 = await dget('/api/plugins'); var arr0 = d0.plugins || []; for(var i=0;i<arr0.length;i++){ if(arr0[i].name === 'demo'){ before = arr0[i].restarts || 0; break; } } }catch(e){}
        var t0 = Date.now();
        try{ await Promise.race([panelApi('/api/plugin/demo/crash').catch(function(){}), sleep(2500)]); }catch(e){}
        var recovered = false, after = before;
        for(var k=0;k<24;k++){
          await sleep(500);
          try{
            var dp = await dget('/api/plugin/demo/ping');
            if(dp && dp.ok === true){
              try{ var d1 = await dget('/api/plugins'); var arr1 = d1.plugins || []; for(var j=0;j<arr1.length;j++){ if(arr1[j].name === 'demo'){ after = arr1[j].restarts || 0; break; } } }catch(e){}
              recovered = true; break;
            }
          }catch(e){}
        }
        var sec = ((Date.now() - t0) / 1000).toFixed(1);
        if(recovered){
          var okMsg = '通过 ' + sec + 's 恢复' + (after > before ? ' · 重启' : '');
          demoRes.crash = {ok:true, msg:okMsg};
          setItem('crash', 'ok', okMsg);
        }else{
          demoRes.crash = {ok:false, msg:'未恢复'};
          setItem('crash', 'fail', '未恢复');
        }
        summary(); stamp();
      }
      async function runAll(){
        if(state.demoBusy) return;
        state.demoBusy = true;
        var btn = body.querySelector('[data-demo-test]');
        if(btn) busyBtn(btn, true, '测试中…');
        try{
          await runSafe(true);
          await runCrash();
          apply('online', await checkOnline());
          summary(); stamp();
        }catch(e){
          demoRes.crash = {ok:false, msg:'测试异常'};
          setItem('crash', 'fail', '测试异常');
          summary(); stamp();
        }finally{
        state.demoBusy = false;
        if(btn) busyBtn(btn, false, '完整自检');
        }
      }
      async function autoRefresh(){
        if(state.demoBusy || document.hidden) return;
        if(window.XZCore && window.XZCore.getActiveTab && window.XZCore.getActiveTab() !== 'plugins') return;
        if(!$('demoTestPanel')) return;
        state.demoBusy = true;
        try{ await runSafe(false); }catch(e){}finally{ state.demoBusy = false; }
      }
      function openDemoFold(){ var pn = $('demoTestPanel'); var fd = pn && pn.closest ? pn.closest('details') : null; if(fd) fd.open = true; }
      if(body.querySelector('[data-demo-test]')) body.querySelectorAll('[data-demo-test]').forEach(function(btn){ btn.addEventListener('click', function(){ if(state.demoBusy) return; openDemoFold(); runAll(); }); });
      body.querySelectorAll('[data-demo-safe]').forEach(function(btn){ btn.addEventListener('click', async function(){
        if(state.demoBusy) return;
        state.demoBusy = true; openDemoFold(); busyBtn(btn, true, '检测中…');
        try{ await runSafe(true); }catch(e){}
        finally{ state.demoBusy = false; busyBtn(btn, false, '安全检测'); }
      });});
      renderRows();
      state.demoBusy = true;
      runSafe(true).catch(function(){}).then(function(){ state.demoBusy = false; });
      state.demoTimer = setInterval(autoRefresh, 10000);
    }
    initDemoTest(body);
    bind('plgMusicSave', async function(){
      var btn = $('plgMusicSave'), ta = $('plgMusicFolder'), sel = $('plgMusicMode'), hint = $('plgMusicHint');
      if(!ta || !sel) return;
      busyBtn(btn, true, '保存中…');
      try{
        var r1 = await panelApi('/api/music/tf_folder', jsonOpts('POST', {text: ta.value || ''}));
        if(!r1.ok || (r1.data && r1.data.ok === false)) throw new Error((r1.data && r1.data.error) || ('HTTP ' + r1.status));
        if(r1.data && typeof r1.data.text === 'string') ta.value = r1.data.text;
        var r2 = await panelApi('/api/music/device/command', jsonOpts('POST', {action:'mode', mode: sel.value}));
        if(!r2.ok || (r2.data && r2.data.ok === false)) throw new Error((r2.data && r2.data.error) || ('HTTP ' + r2.status));
        if(hint) hint.textContent = '已保存 · ' + sel.options[sel.selectedIndex].text + (ta.value ? ' · 自定义文件夹' : ' · 默认文件夹');
        toast('音乐设置已保存');
      }catch(e){
        var msg = (e && e.message) || String(e);
        if(hint) hint.textContent = '保存失败：' + msg;
        toast('保存失败：' + msg);
      }finally{ busyBtn(btn, false, '保存音乐设置'); }
    });
    bind('plgMusicReset', function(){
      var ta = $('plgMusicFolder');
      if(ta) ta.value = '';
      var btn = $('plgMusicSave');
      if(btn) btn.click();
    });
    var blSl = $('plgBlSlider'), blOut = $('plgBlOut');
    if(blSl){
      blSl.addEventListener('input', function(){ if(blOut) blOut.textContent = blSl.value + '%'; });
      blSl.addEventListener('change', async function(){
        var pct = Math.max(1, Math.min(100, Number(blSl.value) || 1));
        var val = Math.max(10, Math.min(900, Math.round(pct * 9)));
        var r = await panelApi('/api/backlight', jsonOpts('PUT', {brightness:val}));
        if(r.ok && r.data && !r.data.error){
          var shown = Math.max(1, Math.min(100, Math.round(Number(r.data.brightness != null ? r.data.brightness : val) / 9)));
          blSl.value = shown; if(blOut) blOut.textContent = shown + '%';
          toast('屏幕亮度已调整为 ' + shown + '%');
        }else{
          toast('亮度调整失败：' + ((r.data && r.data.error) || '未知错误'));
        }
      });
    }
    function onCheck(id, fn){ var el = $(id); if(el) el.addEventListener('change', fn); }
    onCheck('plgBlPersist', async function(){
      var el = $('plgBlPersist'), on = el.checked;
      var r = await panelApi('/api/backlight', jsonOpts('PUT', {enable:on?1:0}));
      if(r.ok && r.data && !r.data.error){
        if(blSl && r.data.brightness != null){
          var shown = Math.max(1, Math.min(100, Math.round(Number(r.data.brightness) / 9)));
          blSl.value = shown; if(blOut) blOut.textContent = shown + '%';
        }
        toast(on ? '已开启亮度持久化' : '已关闭亮度持久化');
      }else{ el.checked = !on; toast('设置失败：' + ((r.data && r.data.error) || '未知错误')); }
    });
    onCheck('plgLed', async function(){
      var el = $('plgLed'), on = el.checked;
      var r = await panelApi('/api/services/toggle', jsonOpts('POST', {service:'led', action:on?'enable':'disable'}));
      if(r.ok && r.data && !r.data.error) toast((on?'已开启':'已关闭')+'呼吸头灯');
      else { el.checked = !on; toast('设置失败：' + ((r.data && r.data.error) || '未知错误')); }
    });
    onCheck('plgKeyBl', async function(){
      var el = $('plgKeyBl'), on = el.checked;
      var r = await panelApi('/api/services/toggle', jsonOpts('POST', {service:'key_backlight', action:on?'enable':'disable'}));
      if(r.ok && r.data && !r.data.error) toast((on?'已开启':'已关闭')+'按键背灯总开关');
      else { el.checked = !on; toast('设置失败：' + ((r.data && r.data.error) || '未知错误')); }
    });
    onCheck('plgBattFullPrompt', async function(){
      var el = $('plgBattFullPrompt'), on = el.checked;
      var r = await panelApi('/api/plugin/battery/config', jsonOpts('POST', {full_prompt_enable:on?1:0}));
      if(r.ok && r.data && !r.data.error) toast(on ? '已开启满电提示音' : '已关闭满电提示音');
      else { el.checked = !on; toast('设置失败：' + ((r.data && r.data.error) || '未知错误')); }
    });
    function syncWakeReplyUI(){
      var modeSel = $('plgWakeReplyMode'), toneSel = $('plgWakeReplyTone');
      if(!modeSel || !toneSel) return;
      var toneOn = modeSel.value !== 'voice';
      toneSel.disabled = !toneOn;
      var field = $('plgWakeReplyToneField');
      if(field) field.style.opacity = toneOn ? '' : '.55';
      var pv = $('plgWakeReplyPreview');
      if(pv) pv.disabled = !toneOn;
      var hint = $('plgWakeReplyHint');
      if(hint) hint.textContent = toneOn ? '5 种固定提示音，不随机' : '人声模式不使用提示音';
    }
    onCheck('plgWakeReplyMode', syncWakeReplyUI);
    syncWakeReplyUI();
    bind('plgWakeReplyPreview', async function(){
      var btn = $('plgWakeReplyPreview');
      var sel = $('plgWakeReplyTone');
      if(!sel){ toast('提示音列表未加载'); return; }
      busyBtn(btn, true, '试听中…');
      try{
        var r = await panelApi('/api/plugin/wake_reply/preview', jsonOpts('POST', {tone:Number(sel.value) || 1}));
        busyBtn(btn, false, '试听');
        if(r.ok && !(r.data && r.data.error)) toast('正在试听提示音');
        else toast('试听失败：' + ((r.data && r.data.error) || '未知错误'));
      }catch(e){ busyBtn(btn, false, '试听'); toast('试听失败：' + e.message); }
    });
    bind('plgWakeReplySave', async function(){
      var btn = $('plgWakeReplySave');
      var modeSel = $('plgWakeReplyMode'), toneSel = $('plgWakeReplyTone');
      if(!modeSel || !toneSel){ toast('设置项未加载'); return; }
      busyBtn(btn, true, '保存中…');
      try{
        var r = await panelApi('/api/plugin/wake_reply/config', jsonOpts('POST', {mode:modeSel.value, tone:Number(toneSel.value) || 1}));
        busyBtn(btn, false, '保存');
        if(r.ok && !(r.data && r.data.error) && !(r.data && r.data.ok === false)){
          toast(modeSel.value === 'voice' ? '已保存：唤醒后使用人声回复' : '已保存：唤醒后使用提示音');
          renderActive();
        } else toast('保存失败：' + ((r.data && r.data.error) || '未知错误'));
      }catch(e){ busyBtn(btn, false, '保存'); toast('保存失败：' + e.message); }
    });
    bind('plgWakeSave', async function(){
      var b = $('plgWakeSave');
      var mw = ($('plgWakeMain').value || '').trim(), mt = ($('plgWakeMainTh').value || '').trim();
      var cw = ($('plgWakeCustom').value || '').trim(), ct = ($('plgWakeCustomTh').value || '').trim();
      var verr = validateWakeForm(mw, mt, cw, ct);
      if(verr){ toast(verr); return; }
      busyBtn(b, true, '保存中…');
      try{
        var r = await panelApi('/api/plugin/wakecfg/config', jsonOpts('POST', {main_word:mw, main_thresh:mt, custom_words:cw, custom_thresh:ct}));
        busyBtn(b, false, '保存唤醒词');
        if(r.ok && r.data && r.data.ok !== false && !r.data.error){
          toast(r.data.restart_required ? '唤醒词已保存，重启设备后生效' : '设置未变化');
        } else toast('保存失败：' + ((r.data && r.data.error) || '未知错误'));
      }catch(e){ busyBtn(b, false, '保存唤醒词'); toast('保存失败：' + e.message); }
    });
    bind('plgWakeReset', async function(){
      if(!confirm('确定恢复默认唤醒词？\n主唤醒词：zhi ban zhi ban（智伴智伴）\n主阈值：0.28\n自定义唤醒词：清空\n保存后需重启设备生效。')) return;
      var b = $('plgWakeReset'); busyBtn(b, true, '恢复中…');
      try{
        var r = await panelApi('/api/plugin/wakecfg/config', jsonOpts('POST', {main_word:'zhi ban zhi ban', main_thresh:'0.28', custom_words:'', custom_thresh:''}));
        busyBtn(b, false, '恢复默认');
        if(r.ok && r.data && r.data.ok !== false && !r.data.error){ toast('已恢复默认唤醒词，重启设备后生效'); renderActive(); }
        else toast('恢复失败：' + ((r.data && r.data.error) || '未知错误'));
      }catch(e){ busyBtn(b, false, '恢复默认'); toast('恢复失败：' + e.message); }
    });
    var proxyModeSel = $('plgGhProxyMode'), proxyCustomRow = $('plgGhProxyCustomRow');
    function syncProxyCustomRow(){ if(proxyModeSel && proxyCustomRow) proxyCustomRow.style.display = proxyModeSel.value === 'custom' ? '' : 'none'; }
    async function savePluginProxySettings(mode, custom, btn){
      if(btn) busyBtn(btn, true, '保存中…');
      try{
        var r = await panelApi('/api/plugins/repo/settings', jsonOpts('POST', { mode: mode, custom: custom || '' }));
        if(!r.ok || !r.data || r.data.error || r.data.ok === false) throw new Error((r.data && r.data.error) || ('HTTP ' + r.status));
        toast('GitHub 代理设置已保存：' + (r.data.proxy_prefix || '直连 GitHub'));
        state.repoCache = null;
        state.updateCheck = null;
        state.repoProxy = { mode: r.data.mode || mode, custom: r.data.custom || custom || '', presets: r.data.presets || repoSettings.presets || [] };
        loadRepo(true);
      }catch(e){
        toast('保存失败：' + (e.message || '未知错误'));
      }finally{ if(btn) busyBtn(btn, false, '保存自定义代理'); }
    }
    if(proxyModeSel) proxyModeSel.addEventListener('change', function(){
      syncProxyCustomRow();
      if(proxyModeSel.value !== 'custom'){
        savePluginProxySettings(proxyModeSel.value, (state.repoProxy && state.repoProxy.custom) || '', null);
      }
    });
    syncProxyCustomRow();
    bind('plgGhProxySave', async function(){
      var customEl = $('plgGhProxyCustom');
      savePluginProxySettings(proxyModeSel ? proxyModeSel.value : 'custom', customEl ? customEl.value.trim() : '', this);
    });
    bindRepoInstall($('devRepoBox'));
    loadRepo(forceRepo);
  }

  /* ==================== 语音助手 ==================== */
  async function renderAssistant(){
    var rs = await Promise.all([
      panelApi('/api/assistant/status'),
      panelApi('/api/assistant/config'),
      panelApi('/api/plugin/wakecfg/config'),
      panelApi('/api/services')
    ]);
    var st = (rs[0].data && !rs[0].data.error) ? rs[0].data : {};
    var cfg = (rs[1].data && !rs[1].data.error) ? rs[1].data : {};
    var wake = (rs[2].data && !rs[2].data.error) ? rs[2].data : {};
    var svcs = (rs[3].data && !rs[3].data.error) ? rs[3].data : {};
    var wakeOk = !!(wake && wake.available !== false && wake.main_word !== undefined);
    var listening = cfg.listening_mode || 'autostop';
    var aec = cfg.aec_mode || 'local';
    var volume = (cfg.volume != null && cfg.volume >= 0) ? cfg.volume : 20;
    var volumePct = Math.max(0, Math.min(100, Math.round(Number(volume) * 100 / 40)));
    var ul = cfg.use_limit || {};
    var sched = ul.sched || {};
    var daysMask = (sched.days != null ? sched.days : 127);
    var dayNames = ['日','一','二','三','四','五','六'];
    var dayHtml = dayNames.map(function(dn, idx){
      return '<label class="dev-day-chip"><input type="checkbox" class="dev-day" value="' + (1 << idx) + '"' + ((daysMask & (1 << idx)) ? ' checked' : '') + '><span>' + dn + '</span></label>';
    }).join('');
    var schedNote = sched.enable ? (sched.in_span === 0 ? ' · 当前处于禁止时段' : ' · 当前在可用时段') : '';
    var limitStat = '';
    if(ul.enable){
      var spent = Math.floor((ul.spent_sec || 0) / 60);
      var remain = Math.max(0, Math.floor((ul.remain_sec || 0) / 60));
      limitStat = '今日已用 ' + spent + ' 分钟 / 上限 ' + (ul.minutes || 0) + ' 分钟，剩余 ' + remain + ' 分钟';
      if(ul.locked) limitStat += '（已达限锁定）';
    }else{
      limitStat = '今日已用 ' + Math.floor((ul.spent_sec || 0) / 60) + ' 分钟（限制未启用）';
    }
    limitStat += schedNote;
    function parseSpanCsv(csv){
      return String(csv || '').split(',').map(function(s){
        s = s.trim();
        var m = s.match(/^(\d{2}):?(\d{2})-(\d{2}):?(\d{2})$/);
        if(!m) return null;
        var ah = Number(m[1]), am = Number(m[2]), bh = Number(m[3]), bm = Number(m[4]);
        if(ah > 23 || bh > 23 || am > 59 || bm > 59 || (ah === bh && am === bm)) return null;
        return { start: m[1] + ':' + m[2], end: m[3] + ':' + m[4] };
      }).filter(Boolean).slice(0, 4);
    }
    var initialSpans = parseSpanCsv(sched.spans || '');
    var precacheOn = !!(svcs.audio_precache && svcs.audio_precache.enabled);
    var mcpSet = !!(cfg.mcp_endpoint && String(cfg.mcp_endpoint).trim());
    var body = $('devBody-assistant');
    body.innerHTML =
        '<div class="card dev-card">' +
          '<div class="card-head"><h2>语音助手状态</h2>' + (st.running ? pill('运行中','ok') : pill('未运行','warn')) + '</div>' +
          '<div class="dev-grid">' +
            '<div class="dev-stat"><div class="k">版本</div><div class="v">' + esc(st.version || '--') + '</div></div>' +
            '<div class="dev-stat"><div class="k">状态</div><div class="v">' + esc(st.state || '--') + '</div></div>' +
            '<div class="dev-stat"><div class="k">PID</div><div class="v">' + esc(st.pid || '--') + '</div></div>' +
            '<div class="dev-stat"><div class="k">激活状态</div><div class="v">' + (st.activated ? '已激活' : '待激活') + '</div></div>' +
            '<div class="dev-stat"><div class="k">激活码</div><div class="v" id="devAsstActCode">' + esc(st.activation_code || (st.activated ? '已激活' : '未获取')) + '</div></div>' +
            '<div class="dev-stat"><div class="k">官方会话服务</div><div class="v">' + esc(cfg.ws_url || st.ws_url || '--') + '</div></div>' +
          '</div>' +
          (!st.activated ? '<div class="dev-banner info" style="margin-top:10px">首次配置连接：请在小智平台绑定设备，激活码 <b>' + esc(st.activation_code || '未获取') + '</b></div>' : '') +
          '<div class="inline-actions assistant-actions" style="margin-top:12px">' +
            '<button class="btn sm" id="devAsstWake" type="button">唤醒助手</button>' +
            '<button class="btn sm" id="devAsstAbort" type="button">中止对话</button>' +
            '<button class="btn sm" id="devAsstCopyAct" type="button">复制激活码</button>' +
            '<button class="btn sm" id="devAsstActivate" type="button">' + (st.activated ? '刷新激活状态' : '获取激活码') + '</button>' +
            '<button class="btn sm ghost" id="devAsstRefresh" type="button">刷新</button>' +
          '</div>' +
        '</div>' +
        '<div class="card dev-card">' +
          '<div class="card-head"><h2>实时对话</h2><span class="hint" id="devLiveHint">本页打开时自动刷新语音识别与回复</span></div>' +
          '<div class="live-box">' +
            '<div class="live-row"><span class="live-tag">你</span><span class="live-text empty" id="devLiveAsr">等待语音输入…</span></div>' +
            '<div class="live-row"><span class="live-tag tts">助手</span><span class="live-text empty" id="devLiveTts">等待助手回复…</span></div>' +
          '</div>' +
        '</div>' +
        '<div class="card dev-card">' +
          '<div class="card-head"><h2>基础与聆听参数</h2><span class="hint">保存后写入设备配置</span></div>' +
          '<div class="dev-form-grid">' +
            '<label class="cfg-field">监听模式<select id="devAsstMode">' +
              '<option value="autostop"' + (listening === 'autostop' ? ' selected' : '') + '>AutoStop 一问一答</option>' +
              '<option value="realtime"' + (listening === 'realtime' ? ' selected' : '') + '>Realtime 实时打断</option>' +
            '</select></label>' +
            '<label class="cfg-field">AEC 回声消除<select id="devAsstAec">' +
              '<option value="local"' + (aec === 'local' ? ' selected' : '') + '>本地 AEC</option>' +
              '<option value="cloud"' + (aec === 'cloud' ? ' selected' : '') + '>云端 AEC</option>' +
            '</select></label>' +
            '<label class="cfg-field">Sair 日志级别<select id="devAsstLog">' +
              ['DEBUG','INFO','WARN','ERROR'].map(function(lv){ return '<option value="' + lv + '"' + ((cfg.log_level || 'INFO') === lv ? ' selected' : '') + '>' + lv + '</option>'; }).join('') +
            '</select></label>' +
            '<label class="cfg-field">监听超时（秒）<input id="devAsstListen" type="number" min="5" max="120" value="' + esc(Math.round((cfg.listen_timeout || 30000) / 1000)) + '"></label>' +
            '<label class="cfg-field">会话超时（秒）<input id="devAsstSession" type="number" min="30" max="1800" value="' + esc(Math.round((cfg.session_timeout || 300000) / 1000)) + '"></label>' +
            '<label class="cfg-field">唤醒冷却（秒）<input id="devAsstCooldown" type="number" min="1" max="30" value="' + esc(Math.round((cfg.wakeup_cooldown || 3000) / 1000)) + '"></label>' +
            '<label class="cfg-field">WS 心跳（秒）<input id="devAsstPing" type="number" min="5" max="120" value="' + esc(Math.round((cfg.ws_ping_interval || 25000) / 1000)) + '"></label>' +
            '<label class="cfg-field">息屏空闲（秒）<input id="devAsstScreenOff" type="number" min="0" max="3600" value="' + esc(cfg.screen_off_idle_sec != null ? cfg.screen_off_idle_sec : 0) + '"></label>' +
            '<label class="cfg-field">DNS 缓存（分钟）<input id="devAsstDns" type="number" min="0" max="1440" value="' + esc(cfg.dns_cache_ttl_min != null ? cfg.dns_cache_ttl_min : 30) + '"></label>' +
            '<label class="cfg-field">自定义 WS 地址<input id="devAsstCustomWs" type="text" value="' + esc(svcs.custom_ws_url || '') + '" placeholder="' + (cfg.ws_url ? '留空使用官方默认：' + esc(cfg.ws_url) : '留空恢复官方默认') + '"></label>' +
            '<label class="cfg-field">MCP 接入点（留空保持）<input id="devAsstMcp" type="password" value="" placeholder="' + (mcpSet ? '已配置，留空保持不变' : '未配置，可粘贴新的 MCP 地址') + '" autocomplete="new-password"></label>' +
            '<label class="cfg-field">开机推送<span class="cfg-switch-line"><span>启用开机推送</span><input id="devAsstBootPush" class="dev-switch" type="checkbox"' + (!cfg.boot_push_disable ? ' checked' : '') + '></span></label>' +
            '<label class="cfg-field">音频预缓存<span class="cfg-switch-line"><span>开启语音预缓存</span><input id="devAsstPrecache" class="dev-switch" type="checkbox"' + (precacheOn ? ' checked' : '') + '></span></label>' +
          '</div>' +
          '<div class="cfg-field" style="margin-top:12px">音量' +
            '<div class="dev-range"><input id="devAsstVolume" type="range" min="0" max="100" step="1" value="' + esc(volumePct) + '"><output id="devAsstVolumeOut">' + esc(volumePct) + '%</output></div>' +
          '</div>' +
          '<div class="inline-actions" style="margin-top:12px"><button class="btn primary sm" id="devAsstSave" type="button">保存助手设置</button></div>' +
        '</div>' +
      '<div class="card dev-card">' +
        '<div class="card-head"><h2>每日使用时长限制</h2><span class="hint">' + esc(limitStat) + '</span></div>' +
        '<div class="dev-form-grid cols3">' +
          '<label class="cfg-field">启用限制<span class="cfg-switch-line"><span>启用每日时长限制</span><input id="devUlEnable" class="dev-switch" type="checkbox"' + (ul.enable ? ' checked' : '') + '></span></label>' +
          '<label class="cfg-field">每日上限（分钟）<input id="devUlMinutes" type="number" min="1" max="1440" value="' + esc(ul.minutes || 60) + '"></label>' +
          '<label class="cfg-field">允许延迟工具<span class="cfg-switch-line"><span>允许语音临时延迟</span><input id="devUlDelay" class="dev-switch" type="checkbox"' + (ul.delay_tool ? ' checked' : '') + '></span></label>' +
        '</div>' +
        '<div class="dev-schedule-panel">' +
          '<div class="dev-schedule-head"><h3>可用时段限制（时段外锁定）</h3><label class="dev-sched-switch"><input id="devUlSched" class="dev-switch" type="checkbox"' + (sched.enable ? ' checked' : '') + '>启用时段锁</label></div>' +
          '<div class="dev-schedule-grid">' +
            '<div class="cfg-field">允许使用星期<div class="dev-weekday-row">' + dayHtml + '</div>' +
              '<div class="dev-weekday-tools"><button class="btn sm" type="button" data-day-preset="all">每天</button><button class="btn sm" type="button" data-day-preset="work">工作日</button><button class="btn sm" type="button" data-day-preset="weekend">周末</button><button class="btn sm" type="button" data-day-preset="none">清空</button></div>' +
              '<div class="hint">未勾选的星期全天锁定；未添加时段时仅按星期限制</div>' +
            '</div>' +
            '<div class="cfg-field">允许使用时段<div class="dev-span-list" id="devUlSpanList"></div>' +
              '<div class="inline-actions" style="margin-top:6px"><button class="btn sm" id="devUlAddSpan" type="button">添加时段</button><span class="hint">最多 4 段，跨午夜如 22:00–07:00 也支持</span></div>' +
            '</div>' +
          '</div>' +
        '</div>' +
        '<div class="inline-actions" style="margin-top:12px"><button class="btn sm primary" id="devUlSave" type="button">保存时长限制</button></div>' +
      '</div>' +
      '<div class="card dev-card">' +
        '<div class="card-head"><h2>唤醒词设置 <button type="button" class="plugin-help" data-plugin-tip="主唤醒词用小写拼音和空格（默认 zhi ban zhi ban / 阈值 0.28）；自定义唤醒词英文逗号分隔（如 xiao zhi xiao zhi,ni hao xiao zhi），阈值数量一一对应（如 0.34,0.36），每项 0~1；修改后需重启设备生效，填错可点恢复默认。" aria-label="唤醒词说明">?</button></h2><span class="hint">' + (wakeOk ? '保存后重启生效' : '未检测到 wakecfg 插件') + '</span></div>' +
        (wakeOk ? wakeFormHtml('devWake', wake)
          : '<div class="dev-banner warn">设备端未安装 wakecfg 插件，可在「插件」页安装。</div>') +
      '</div>';
    var volEl = $('devAsstVolume'), volOut = $('devAsstVolumeOut');
    if(volEl && volOut) volEl.addEventListener('input', function(){ volOut.textContent = volEl.value + '%'; });
    stopAssistantLive();
    async function tickLive(){
      if(!window.XZCore || !window.XZCore.getActiveTab || window.XZCore.getActiveTab() !== 'assistant' || document.hidden) return;
      try{
        var lr = await panelApi('/api/assistant/live');
        var ld = (lr.data && !lr.data.error) ? lr.data : {};
        var asrEl = $('devLiveAsr'), ttsEl = $('devLiveTts');
        if(asrEl){
          var at = String(ld.asr || '');
          asrEl.textContent = at || '等待语音输入…';
          asrEl.classList.toggle('empty', !at);
        }
        if(ttsEl){
          var tt = String(ld.tts || '');
          ttsEl.textContent = tt || '等待助手回复…';
          ttsEl.classList.toggle('empty', !tt);
        }
      }catch(e){}
    }
    tickLive();
    state.assistantTimer = setInterval(tickLive, 1500);
    function renderUlSpans(spans){
      var wrap = $('devUlSpanList');
      if(!wrap) return;
      if(!spans.length){
        wrap.innerHTML = '<div class="dev-span-empty">未添加时段（仅按星期限制）</div>';
        return;
      }
      wrap.innerHTML = spans.map(function(sp, idx){
        return '<div class="dev-span-row">' +
          '<input class="dev-span-input" type="time" value="' + esc(sp.start) + '" data-span-start aria-label="开始时间">' +
          '<span class="dev-span-sep">至</span>' +
          '<input class="dev-span-input" type="time" value="' + esc(sp.end) + '" data-span-end aria-label="结束时间">' +
          '<button class="btn sm danger" type="button" data-span-del="' + idx + '">删除</button></div>';
      }).join('');
      wrap.querySelectorAll('[data-span-del]').forEach(function(b){
        b.addEventListener('click', function(){
          var cur = collectUlSpans();
          cur.splice(Number(b.getAttribute('data-span-del')), 1);
          renderUlSpans(cur);
        });
      });
    }
    function collectUlSpans(){
      var wrap = $('devUlSpanList');
      if(!wrap) return [];
      return Array.from(wrap.querySelectorAll('.dev-span-row')).map(function(row){
        return {
          start: ((row.querySelector('[data-span-start]') || {}).value || ''),
          end: ((row.querySelector('[data-span-end]') || {}).value || '')
        };
      });
    }
    renderUlSpans(initialSpans);
    bind('devUlAddSpan', function(){
      var spans = collectUlSpans();
      if(spans.length >= 4){ toast('最多添加 4 个时段'); return; }
      spans.push({ start: '16:00', end: '20:00' });
      renderUlSpans(spans);
    });
    body.querySelectorAll('[data-day-preset]').forEach(function(b){
      b.addEventListener('click', function(){
        var preset = b.getAttribute('data-day-preset');
        var mask = preset === 'all' ? 127 : (preset === 'work' ? 62 : (preset === 'weekend' ? 65 : 0));
        body.querySelectorAll('.dev-day').forEach(function(cb){ cb.checked = !!(mask & Number(cb.value)); });
      });
    });
    bind('devAsstRefresh', function(){ renderActive(); });
    bind('devAsstCopyAct', function(){
      var txt = ($('devAsstActCode') || {}).textContent || '';
      if(!txt || txt === '未获取' || txt === '已激活'){ toast('暂无激活码可复制'); return; }
      try{
        if(navigator.clipboard && navigator.clipboard.writeText){ navigator.clipboard.writeText(txt); toast('激活码已复制'); return; }
      }catch(e){}
      var ta = document.createElement('textarea'); ta.value = txt; ta.style.position = 'fixed'; ta.style.opacity = '0';
      document.body.appendChild(ta); ta.select();
      try{ document.execCommand('copy'); toast('激活码已复制'); }catch(e){ toast('复制失败'); }
      document.body.removeChild(ta);
    });
    bind('devAsstActivate', async function(){
      var r = await panelApi('/api/assistant/activate', jsonOpts('POST', {}));
      if(r.ok && r.data && !r.data.error){
        toast('已发送获取激活信息指令');
        await new Promise(function(res){ setTimeout(res, 1600); });
        renderActive();
      }else{
        toast('操作失败：' + ((r.data && r.data.error) || '未知错误'));
      }
    });
    bind('devAsstWake', async function(){
      var r = await panelApi('/api/assistant/wakeup', jsonOpts('POST', {}));
      if(r.ok && !r.data.error) toast('已发送唤醒指令'); else toast('唤醒失败：' + ((r.data && r.data.error) || '未知错误'));
    });
    bind('devAsstAbort', async function(){
      var r = await panelApi('/api/assistant/abort', jsonOpts('POST', {}));
      if(r.ok && !r.data.error) toast('已中止当前对话'); else toast('操作失败：' + ((r.data && r.data.error) || '未知错误'));
    });
    bind('devAsstSave', async function(){
      var btn = $('devAsstSave');
      var payload = {
        listening_mode: $('devAsstMode').value,
        aec_mode: $('devAsstAec').value,
        log_level: $('devAsstLog').value,
        boot_push_disable: $('devAsstBootPush').checked ? 0 : 1,
        volume: Math.round(Number($('devAsstVolume').value) * 40 / 100),
        listen_timeout: Number($('devAsstListen').value) * 1000,
        session_timeout: Number($('devAsstSession').value) * 1000,
        wakeup_cooldown: Number($('devAsstCooldown').value) * 1000,
        ws_ping_interval: Number($('devAsstPing').value) * 1000,
        screen_off_idle_sec: Number($('devAsstScreenOff').value),
        dns_cache_ttl_min: Number($('devAsstDns').value),
        custom_ws_url: ($('devAsstCustomWs').value || '').trim()
      };
      var mcpVal = ($('devAsstMcp').value || '').trim();
      if(mcpVal) payload.mcp_endpoint = mcpVal;
      busyBtn(btn, true, '保存中…');
      try{
        var r = await panelApi('/api/assistant/config', jsonOpts('PUT', payload));
        if(!r.ok || r.data.error) throw new Error((r.data && r.data.error) || '保存失败');
        var wantPre = $('devAsstPrecache').checked;
        if(wantPre !== precacheOn){
          var sr = await panelApi('/api/services/toggle', jsonOpts('POST', {service:'audio_precache', action: wantPre ? 'enable' : 'disable'}));
          if(!sr.ok || (sr.data && sr.data.error)) throw new Error((sr.data && sr.data.error) || '预缓存设置失败');
        }
        toast('助手设置已保存'); renderActive();
      }catch(e){
        busyBtn(btn, false, '保存助手设置');
        toast('保存失败：' + e.message);
      }
    });
    bind('devUlSave', async function(){
      var btn = $('devUlSave');
      var enable = $('devUlEnable').checked, schedOn = $('devUlSched').checked;
      var minutes = Number($('devUlMinutes').value);
      if(!isFinite(minutes) || minutes < 1 || minutes > 1440){ toast('每日上限需为 1–1440 分钟'); return; }
      var mask = 0;
      body.querySelectorAll('.dev-day').forEach(function(cb){ if(cb.checked) mask |= Number(cb.value); });
      var spans = collectUlSpans();
      var norm = [], seen = {};
      for(var i = 0; i < spans.length; i++){
        var st = spans[i].start, en = spans[i].end;
        if(!st || !en){ toast('请完整填写每个时段的开始和结束时间'); return; }
        var a = st.replace(':', ''), b = en.replace(':', '');
        if(!/^\d{4}$/.test(a) || !/^\d{4}$/.test(b)){ toast('时间格式无效'); return; }
        var ah = Number(a.slice(0, 2)), am = Number(a.slice(2)), bh = Number(b.slice(0, 2)), bm = Number(b.slice(2));
        if(ah > 23 || bh > 23 || am > 59 || bm > 59 || a === b){ toast('时段起止时间无效（开始和结束不能相同）'); return; }
        var key = a + '-' + b;
        if(seen[key]) continue;
        seen[key] = 1;
        norm.push({ a: a, b: b });
      }
      norm.sort(function(x, y){ return Number(x.a) - Number(y.a); });
      if(schedOn && !mask){ toast('启用时段锁时请至少选择一个允许使用的星期'); return; }
      if(schedOn && !norm.length){ toast('启用时段锁时请至少添加一个可用时段'); return; }
      var spansField = [schedOn ? 1 : 0, mask].concat(norm.map(function(x){ return x.a + '-' + x.b; })).join(',');
      var payload = {
        use_limit_enable: enable ? 1 : 0,
        use_limit_minutes: minutes,
        use_limit_delay_tool: $('devUlDelay').checked ? 1 : 0,
        use_limit_spans: spansField
      };
      busyBtn(btn, true, '保存中…');
      try{
        var r = await panelApi('/api/assistant/config', jsonOpts('PUT', payload));
        if(!r.ok || r.data.error) throw new Error((r.data && r.data.error) || '保存失败');
        toast('每日使用时长限制已保存'); renderActive();
      }catch(e){
        busyBtn(btn, false, '保存时长限制');
        toast('保存失败：' + e.message);
      }
    });
    bind('devWakeSave', async function(){
      var btn = $('devWakeSave');
      var mw = ($('devWakeMain').value || '').trim(), mt = ($('devWakeMainTh').value || '').trim();
      var cw = ($('devWakeCustom').value || '').trim(), ct = ($('devWakeCustomTh').value || '').trim();
      var verr = validateWakeForm(mw, mt, cw, ct);
      if(verr){ toast(verr); return; }
      busyBtn(btn, true, '保存中…');
      try{
        var r = await panelApi('/api/plugin/wakecfg/config', jsonOpts('POST', {main_word:mw, main_thresh:mt, custom_words:cw, custom_thresh:ct}));
        busyBtn(btn, false, '保存唤醒词');
        if(r.ok && r.data && r.data.ok !== false && !r.data.error){
          toast(r.data.restart_required ? '唤醒词已保存，重启设备后生效' : '设置未变化');
        } else toast('保存失败：' + ((r.data && r.data.error) || '未知错误'));
      }catch(e){ busyBtn(btn, false, '保存唤醒词'); toast('保存失败：' + e.message); }
    });
    bind('devWakeReset', async function(){
      if(!confirm('确定恢复默认唤醒词？\n主唤醒词：zhi ban zhi ban（智伴智伴）\n主阈值：0.28\n自定义唤醒词：清空\n保存后需重启设备生效。')) return;
      var btn = $('devWakeReset'); busyBtn(btn, true, '恢复中…');
      try{
        var r = await panelApi('/api/plugin/wakecfg/config', jsonOpts('POST', {main_word:'zhi ban zhi ban', main_thresh:'0.28', custom_words:'', custom_thresh:''}));
        busyBtn(btn, false, '恢复默认');
        if(r.ok && r.data && r.data.ok !== false && !r.data.error){ toast('已恢复默认唤醒词，重启设备后生效'); renderActive(); }
        else toast('恢复失败：' + ((r.data && r.data.error) || '未知错误'));
      }catch(e){ busyBtn(btn, false, '恢复默认'); toast('恢复失败：' + e.message); }
    });
  }

  /* ==================== 文件 ==================== */
  async function renderFiles(){
    var r = await panelApi('/api/files?path=' + encodeURIComponent(state.filesPath));
    var data = (r.data && !r.data.error) ? r.data : {};
    if(r.data && r.data.error){
      state.filesPath = '/var/upgrade';
      r = await panelApi('/api/files?path=' + encodeURIComponent(state.filesPath));
      data = (r.data && !r.data.error) ? r.data : {};
    }
    var files = data.files || [];
    var rows = files.map(function(f){
      var full = (state.filesPath.replace(/\/+$/, '') + '/' + f.name).replace(/\/+/g, '/');
      var nameCell = f.is_dir
        ? '<button class="link-btn" data-dir="' + esc(full) + '" type="button">📁 ' + esc(f.name) + '</button>'
        : '<a href="' + BASE + 'panel/api/files/download?path=' + encodeURIComponent(full) + '" target="_blank" rel="noopener">' + esc(f.name) + '</a>';
      return '<tr>' +
        '<td class="file-name">' + nameCell + '</td>' +
        '<td class="num">' + (f.is_dir ? '目录' : esc(fmtSize(f.size))) + '</td>' +
        '<td class="num">' + esc(fmtTime(f.mtime)) + '</td>' +
        '<td class="num">' + (f.is_dir ? '' : '<button class="btn sm danger" data-del-file="' + esc(full) + '" type="button">删除</button>') + '</td>' +
      '</tr>';
    }).join('');
    var spaceHint = (data.free_kb != null)
      ? ('可用 ' + fmtSize(Number(data.free_kb) * 1024) + ' / 总计 ' + fmtSize(Number(data.total_kb || 0) * 1024) + (data.truncated ? ' · 列表已截断' : ''))
      : '仅允许 /var/upgrade 等安全目录';
    var body = sectionBody();
    body.innerHTML =
      '<div class="card dev-card">' +
        '<div class="card-head"><h2>设备文件</h2><span class="hint">' + esc(spaceHint) + '</span></div>' +
        '<div class="inline-actions" style="margin-bottom:12px">' +
          '<input id="devFilePath" type="text" value="' + esc(state.filesPath) + '" style="flex:1 1 240px;min-width:0;background:rgba(6,11,21,.75);border:1px solid var(--line);color:var(--txt);border-radius:10px;padding:9px 11px;font-size:13px;outline:none">' +
          '<button class="btn sm primary" id="devFileGo" type="button">前往</button>' +
          '<button class="btn sm" id="devFileUp" type="button">上一级</button>' +
          '<button class="btn sm ghost" id="devFileRefresh" type="button">刷新</button>' +
          '<button class="btn sm" id="devFileCleanup" type="button">清理垃圾文件</button>' +
        '</div>' +
        '<div class="inline-actions" style="margin-bottom:12px">' +
          '<input id="devFileInput" type="file" style="font-size:12px;color:var(--dim)">' +
          '<button class="btn sm" id="devFileUpload" type="button">上传到当前目录</button>' +
        '</div>' +
        '<div class="table-wrap"><table class="dev-table"><thead><tr><th>名称</th><th style="text-align:right">大小</th><th style="text-align:right">修改时间</th><th style="text-align:right">操作</th></tr></thead><tbody>' +
        (rows || '<tr><td colspan="4" style="color:var(--dim);text-align:center;padding:18px">空目录</td></tr>') +
        '</tbody></table></div>' +
      '</div>';
    function goto(p){ state.filesPath = p || '/var/upgrade'; renderActive(); }
    bind('devFileGo', function(){ goto(($('devFilePath').value || '').trim() || '/var/upgrade'); });
    bind('devFileUp', function(){
      var p = state.filesPath.replace(/\/+$/, '');
      var i = p.lastIndexOf('/');
      goto(i > 0 ? p.slice(0, i) : '/');
    });
    bind('devFileRefresh', function(){ renderActive(); });
    bind('devFileCleanup', async function(){
      if(!confirm('确定清理设备垃圾文件？将清理旧版残留/临时文件，并裁剪超大日志。')) return;
      var btn = $('devFileCleanup'); busyBtn(btn, true, '清理中…');
      try{
        var cr = await panelApi('/api/files/cleanup', jsonOpts('POST', {}));
        var cd = (cr && cr.data) || {};
        if(!cr.ok || cd.error) throw new Error(cd.error || ('HTTP ' + cr.status));
        var bytes = Math.max(0, Number(cd.cleaned_bytes) || 0);
        var freed = bytes >= 1048576 ? (bytes / 1048576).toFixed(2) + ' MB' : (bytes / 1024).toFixed(1) + ' KB';
        toast('清理完成，释放 ' + freed);
        renderActive();
      }catch(e){ busyBtn(btn, false, '清理垃圾文件'); toast('清理失败：' + e.message); }
    });
    bind('devFileUpload', async function(){
      var inp = $('devFileInput'), btn = $('devFileUpload');
      if(!inp || !inp.files || !inp.files.length){ toast('请先选择文件'); return; }
      var file = inp.files[0];
      if(files.some(function(f){ return !f.is_dir && f.name === file.name; }) && !confirm('当前目录已存在同名文件「' + file.name + '」，确定覆盖吗？')) return;
      var fd = new FormData();
      fd.append('file', file, file.name);
      busyBtn(btn, true, '上传中…');
      try{
        var resp = await fetch(BASE + 'panel/api/files/upload?path=' + encodeURIComponent(state.filesPath), { method:'POST', body: fd });
        var text = await resp.text();
        var jd = {};
        try{ jd = text ? JSON.parse(text) : {}; }catch(e){ jd = {error:text}; }
        if(!resp.ok || jd.error) throw new Error(jd.error || ('HTTP ' + resp.status));
        toast('上传成功：' + file.name);
        renderActive();
      }catch(e){
        busyBtn(btn, false, '上传到当前目录');
        toast('上传失败：' + e.message);
      }
    });
    body.querySelectorAll('[data-dir]').forEach(function(b){
      b.addEventListener('click', function(){ goto(b.getAttribute('data-dir')); });
    });
    body.querySelectorAll('[data-del-file]').forEach(function(b){
      b.addEventListener('click', async function(){
        var fp = b.getAttribute('data-del-file');
        if(!confirm('确定删除文件？\n' + fp)) return;
        busyBtn(b, true, '删除中…');
        var rr = await api('panel/api/files/download?path=' + encodeURIComponent(fp), {method:'DELETE'});
        if(rr.ok && (!rr.data || !rr.data.error)){ toast('已删除'); renderActive(); }
        else { busyBtn(b, false, '删除'); toast('删除失败：' + ((rr.data && rr.data.error) || '未知错误')); }
      });
    });
  }

  /* ==================== 日志 ==================== */
  async function renderLogs(){
    var body = sectionBody();
    var src = state.logsSource;
    var r;
    if(src === 'panel'){
      r = await panelApi('/api/panel/logs?lines=80');
    }else{
      r = await panelApi('/api/logs?lines=80&source=' + encodeURIComponent(src));
    }
    var data = (r.data && !r.data.error) ? r.data : {};
    var lines = [];
    if(Array.isArray(data.logs)){
      lines = data.logs.map(function(x){ return typeof x === 'string' ? x : ('[' + (x.level || '') + '] ' + (x.text || '')); });
    }else if(Array.isArray(data.lines)){
      lines = data.lines;
    }
    var xcfg = {}, acfg = {};
    if(src !== 'panel'){
      try{
        var crs = await Promise.all([
          panelApi('/api/xwebd/config').catch(function(){ return {}; }),
          src === '1' ? panelApi('/api/assistant/config').catch(function(){ return {}; }) : Promise.resolve({})
        ]);
        var xd = (crs[0] && crs[0].data && !crs[0].data.error) ? crs[0].data : {};
        var ad = (crs[1] && crs[1].data && !crs[1].data.error) ? crs[1].data : {};
        xcfg = xd; acfg = ad;
      }catch(e){}
    }
    var logPath = src === '2' ? '/var/upgrade/xwebd.log' : '/var/upgrade/xiaozhi.log';
    var dlName = src === '2' ? 'xwebd.log' : 'sair.log';
    var lv = src === '1' ? (acfg.log_level || 'INFO') : (xcfg.log_level || 'INFO');
    var lvOpts = ['DEBUG','INFO','WARN','ERROR'].map(function(x){
      return '<option value="' + x + '"' + (lv === x ? ' selected' : '') + '>' + x + '</option>';
    }).join('');
    var dlOn = xcfg.log_download === undefined ? true : !!Number(xcfg.log_download);
    var isPanel = src === 'panel';
    body.innerHTML =
      '<div class="card dev-card">' +
        '<div class="card-head"><h2>设备日志</h2>' +
          '<div class="inline-actions">' +
            '<select id="devLogSource" class="log-select">' +
              '<option value="1"' + (src === '1' ? ' selected' : '') + '>助手日志 (sair)</option>' +
              '<option value="2"' + (src === '2' ? ' selected' : '') + '>系统日志 (xwebd)</option>' +
              '<option value="panel"' + (src === 'panel' ? ' selected' : '') + '>Panel 日志</option>' +
            '</select>' +
            (isPanel ? '' :
              '<label class="hint nowrap log-tool">日志级别<select id="devLogLevel" class="log-select log-level-select" title="日志采集级别">' + lvOpts + '</select></label>' +
              '<label class="hint nowrap log-tool"><input id="devLogDlOn" class="dev-switch" type="checkbox"' + (dlOn ? ' checked' : '') + '>允许下载</label>' +
              '<a class="btn sm" id="devLogDownload" style="display:' + (dlOn ? 'inline-flex' : 'none') + '" href="' + BASE + 'panel/api/files/download?path=' + encodeURIComponent(logPath) + '" download="' + dlName + '">下载日志</a>') +
            '<button class="btn sm" id="devLogRefresh" type="button">刷新</button>' +
          '</div>' +
        '</div>' +
        (r.data && r.data.error ? '<div class="dev-banner bad">' + esc(r.data.error) + '</div>' : '') +
        '<pre class="log-pre">' + esc(lines.join('\n') || '暂无日志') + '</pre>' +
      '</div>';
    var sel = $('devLogSource');
    if(sel) sel.addEventListener('change', function(){ state.logsSource = sel.value; renderActive(); });
    var lvSel = $('devLogLevel');
    if(lvSel) lvSel.addEventListener('change', async function(){
      var val = lvSel.value;
      try{
        var rr = src === '1'
          ? await panelApi('/api/assistant/config', jsonOpts('PUT', { log_level: val }))
          : await panelApi('/api/xwebd/config', jsonOpts('PUT', { log_level: val }));
        if(!rr.ok || (rr.data && rr.data.error)) throw new Error((rr.data && rr.data.error) || ('HTTP ' + rr.status));
        toast('日志级别已保存：' + val);
      }catch(e){ toast('保存日志级别失败：' + e.message); }
    });
    var dlSw = $('devLogDlOn');
    if(dlSw) dlSw.addEventListener('change', async function(){
      var on = dlSw.checked;
      try{
        var rr = await panelApi('/api/xwebd/config', jsonOpts('PUT', { log_download: on ? 1 : 0 }));
        if(!rr.ok || (rr.data && rr.data.error)) throw new Error((rr.data && rr.data.error) || ('HTTP ' + rr.status));
        var dl = $('devLogDownload'); if(dl) dl.style.display = on ? 'inline-flex' : 'none';
        toast(on ? '已开启日志下载' : '已关闭日志下载');
      }catch(e){ dlSw.checked = !on; toast('保存日志下载开关失败：' + e.message); }
    });
    bind('devLogRefresh', function(){ renderActive(); });
  }

  /* ==================== 进程 ==================== */
  async function renderProcesses(){
    var r = await panelApi('/api/processes');
    var data = (r.data && !r.data.error) ? r.data : {};
    var procs = (data.processes || []).slice().sort(function(a, b){ return (b.rss || 0) - (a.rss || 0); });
    var rows = procs.map(function(p){
      var btns = '';
      if(p.controllable){
        if(p.running){
          btns += '<button class="btn sm" data-proc-action="restart" data-proc-name="' + esc(p.name) + '" data-proc-cat="' + esc(p.category || '') + '" type="button">重启</button>';
          btns += '<button class="btn sm danger" data-proc-action="stop" data-proc-name="' + esc(p.name) + '" data-proc-cat="' + esc(p.category || '') + '" type="button">停止</button>';
        }else{
          btns += '<button class="btn sm primary" data-proc-action="start" data-proc-name="' + esc(p.name) + '" data-proc-cat="' + esc(p.category || '') + '" type="button">启动</button>';
        }
      }else{
        btns = '<span class="hint">受保护</span>';
      }
      return '<tr>' +
        '<td class="file-name">' + esc(p.name || '--') + '</td>' +
        '<td class="num">' + esc(p.pid || '--') + '</td>' +
        '<td class="num">' + (p.rss ? esc(fmtSize((p.rss || 0) * 1024)) : '--') + '</td>' +
        '<td>' + (p.running ? pill('运行中','ok') : pill('未运行','muted')) + '</td>' +
        '<td>' + esc(p.category || '--') + '</td>' +
        '<td>' + esc(p.desc || '--') + '</td>' +
        '<td><div class="inline-actions" style="gap:5px;flex-wrap:nowrap">' + btns + '</div></td>' +
      '</tr>';
    }).join('');
    var memHint = '';
    if(data.mem_total_kb){
      var usedKb = Math.max(0, Number(data.mem_total_kb) - Number(data.mem_available_kb || data.mem_free_kb || 0));
      memHint = ' · 内存 ' + fmtSize(usedKb * 1024) + ' / ' + fmtSize(Number(data.mem_total_kb) * 1024);
    }
    var body = sectionBody();
    body.innerHTML =
      '<div class="card dev-card">' +
        '<div class="card-head"><h2>设备进程</h2><div class="inline-actions"><span class="hint">按内存占用排序 · ' + procs.length + ' 个' + memHint + ' · 可控进程支持启动/停止/重启</span><button class="btn sm ghost" id="devProcRefresh" type="button">刷新</button></div></div>' +
        '<div class="table-wrap"><table class="dev-table"><thead><tr><th>进程</th><th style="text-align:right">PID</th><th style="text-align:right">内存</th><th>状态</th><th>分类</th><th>说明</th><th>操作</th></tr></thead><tbody>' +
        (rows || '<tr><td colspan="7" style="color:var(--dim);text-align:center;padding:18px">暂无进程数据</td></tr>') +
        '</tbody></table></div>' +
      '</div>';
    bind('devProcRefresh', function(){ renderActive(); });
    body.querySelectorAll('[data-proc-action]').forEach(function(btn){
      btn.addEventListener('click', async function(){
        var action = btn.getAttribute('data-proc-action');
        var name = btn.getAttribute('data-proc-name');
        var cat = btn.getAttribute('data-proc-cat') || '';
        var actLabel = action === 'stop' ? '停止' : (action === 'restart' ? '重启' : '启动');
        var isCritical = (action !== 'start' && (cat === '核心' || cat === '系统'));
        var warn = isCritical ? '\n\n该进程属于核心/系统进程，操作可能影响设备功能，请再次确认。' : '';
        if(!confirm('确定' + actLabel + '进程「' + name + '」？' + warn)) return;
        if(isCritical && !confirm('再次确认：' + actLabel + '核心/系统进程「' + name + '」？')) return;
        var oldText = btn.textContent;
        busyBtn(btn, true, '处理中…');
        var rr = await panelApi('/api/processes/control', jsonOpts('POST', {name:name, action:action}));
        if(rr.ok && rr.data && !rr.data.error && rr.data.ok !== false){
          toast('已发送' + actLabel + '指令');
          await new Promise(function(resolve){ setTimeout(resolve, 600); });
          renderActive();
        }else{
          busyBtn(btn, false, oldText);
          toast('操作失败：' + ((rr.data && rr.data.error) || (rr.data && ('rc=' + rr.data.rc)) || '未知错误'));
        }
      });
    });
  }

  /* ==================== 系统更新（服务端代理下载/上传） ==================== */
  function renderUpdatePanel(){
    var hint = $('devUpdHint'), sum = $('devUpdSummary'), list = $('devUpdList');
    var chkBtn = $('devUpdCheck'), allBtn = $('devUpdAll'), autoEl = $('devUpdAutoAll');
    var proxyEl = $('devUpdProxy'), netBtn = $('devUpdNetTest'), netVal = $('devUpdNet');
    if(!hint || !list) return;
    var cfg = state.updateConfig || { auto_all: false };
    if(autoEl){ autoEl.checked = !!cfg.auto_all; autoEl.disabled = state.updateBusy || state.updateChecking; }
    if(proxyEl){
      var mode = (state.repoProxy && state.repoProxy.mode) || 'direct';
      proxyEl.value = mode;
      if(proxyEl.value !== mode) proxyEl.value = 'direct';
      proxyEl.disabled = state.updateBusy || state.updateChecking;
    }
    if(netBtn){ netBtn.disabled = state.netTesting || state.updateBusy; netBtn.textContent = state.netTesting ? '检测中…' : '网络检测'; }
    if(netVal) netVal.textContent = state.netTesting ? '检测中…' : (state.netResult ? 'ping ' + state.netResult : '');
    var chk = state.updateCheck;
    var comps = chk ? (chk.components || []) : [];
    var needCount = comps.filter(function(c){ return c.needsUpdate; }).length;
    if(chkBtn){ chkBtn.disabled = state.updateChecking || state.updateBusy; chkBtn.textContent = state.updateChecking ? '检测中…' : '检查更新'; }
    if(allBtn){ allBtn.disabled = state.updateChecking || state.updateBusy || !needCount; allBtn.textContent = state.updateBusy ? '更新中…' : (needCount ? '更新全部 (' + needCount + ')' : '更新全部'); }
    if(!chk){
      hint.textContent = state.updateChecking ? '正在检测…' : (state.updateError ? '检测失败' : '尚未检测');
      sum.textContent = state.updateError
        ? ('检测失败：' + state.updateError + '（可在上方切换 GitHub 线路后重试）')
        : '由 HA 服务端读取 GitHub 版本信息并与设备当前版本比较；检测 xwebd、sair、xclock（含 launcher）；GitHub 线路与插件页共用。';
      list.innerHTML = state.updateChecking ? '<div class="dev-loading">正在服务端检查更新…</div>' :
        '<div class="dev-banner info" style="margin:0">点击「检查更新」检测 xwebd、sair、xclock（含 launcher）系统组件；无需电脑刷机，xclock 立即生效，launcher 有更新时按提示重启一次生效。</div>';
      return;
    }
    hint.textContent = '上次检测：' + (state.updateCheckedAt ? new Date(state.updateCheckedAt).toLocaleString() : '--') + ' · ' + (chk.proxy_prefix ? ('代理 ' + chk.proxy_prefix) : '直连 GitHub');
    sum.innerHTML = '系统组件 ' + comps.length + ' 个 · ' + (needCount ? '<b style="color:var(--warn)">发现 ' + needCount + ' 项可更新</b>' : '<b style="color:var(--ok)">全部已是最新</b>') +
      (state.updateError ? ' · <span style="color:var(--bad)">最近更新失败：' + esc(state.updateError) + '</span>' : '') +
      ' · <span class="hint">xwebd 更新后设备会重启；xclock 立即生效；launcher 有更新时会提示重启一次</span>';
    list.innerHTML = '<div class="upd-list">' + comps.map(function(c){
      var cur = c.current || (c.installed ? '未知' : '未安装');
      var latest = c.latest || '--';
      var status = !c.installed ? pill('未安装','muted') : (c.needsUpdate ? pill('可更新','warn') : pill('已是最新','ok'));
      var btn = c.needsUpdate ? '<button class="btn sm primary" type="button" data-upd-one="' + esc(c.id) + '"' + (state.updateBusy || state.updateChecking ? ' disabled' : '') + '>更新</button>' : '';
      return '<div class="upd-row"><div class="upd-name"><b>' + esc(c.name) + '</b><span class="hint">当前 ' + esc(cur) + ' → 最新 ' + esc(latest) + '</span></div>' + status + btn + '</div>';
    }).join('') + '</div>';
    list.querySelectorAll('[data-upd-one]').forEach(function(b){
      b.addEventListener('click', function(){ updateSingleComponent(b.getAttribute('data-upd-one'), false); });
    });
  }

  async function runUpdateCheck(opts){
    opts = opts || {};
    if(state.updateChecking || state.updateBusy) return state.updateCheck;
    state.updateChecking = true;
    state.updateError = '';
    renderUpdatePanel();
    try{
      var r = await panelApi('/api/updates/check');
      var d = r.data || {};
      if(!r.ok || d.ok === false || !d.components) throw new Error(d.error || ('HTTP ' + r.status));
      state.updateCheck = d;
      state.updateCheckedAt = Date.now();
      if(!opts.silent) toast(d.updates ? ('检测完成：发现 ' + d.updates + ' 项系统更新') : '检测完成：系统组件已是最新');
      return d;
    }catch(e){
      state.updateError = e.message || String(e);
      if(!opts.silent) toast('检测更新失败：' + state.updateError);
      return null;
    }finally{
      state.updateChecking = false;
      renderUpdatePanel();
    }
  }

  async function rebootAfterLauncherUpdate(){
    if(!confirm('launcher 已更新，需要重启设备后生效。\n\n是否立即重启设备？（约 20-40 秒后恢复；不重启则下次开机生效）')) return;
    try{
      var r = await panelApi('/api/reboot', jsonOpts('POST', {}));
      if(!r.ok || (r.data && r.data.error)) throw new Error((r.data && r.data.error) || ('HTTP ' + r.status));
      toast('已发送重启指令，设备约 20-40 秒后恢复');
    }catch(e){ toast('重启失败：' + (e.message || e)); }
  }
  async function updateSingleComponent(id, bulk){
    if(state.updateBusy || state.updateChecking) return;
    var chk = state.updateCheck || {};
    var comp = (chk.components || []).filter(function(c){ return c.id === id; })[0];
    if(!comp) return;
    if(id === 'xwebd' && !bulk && !confirm('更新 xwebd 后设备会自动重启，确定继续？')) return;
    if(id === 'xclock' && !bulk && !confirm('更新 xclock 会短暂重启时钟；若包含 launcher 更新，需要重启设备后生效。确定继续？')) return;
    state.updateBusy = true;
    state.updateError = '';
    renderUpdatePanel();
    toast('正在更新 ' + comp.name + '（由 HA 服务端下载并上传）…');
    try{
      var r = await panelApi('/api/updates/run', jsonOpts('POST', { component: id }));
      var d = r.data || {};
      if(!r.ok || d.ok === false) throw new Error(d.error || ('HTTP ' + r.status));
      toast(d.message || (comp.name + ' 更新完成'));
      if(d.reboot_required || d.launcher_updated) state.updateRebootRequired = true;
      if(id === 'xwebd'){
        state.updateBusy = false;
        renderUpdatePanel();
        toast('xwebd 已替换，设备正在重启，请稍候刷新');
        return;
      }
      await runUpdateCheck({ silent: true });
      if((d.reboot_required || d.launcher_updated) && !bulk) await rebootAfterLauncherUpdate();
    }catch(e){
      state.updateError = e.message || String(e);
      toast('更新失败：' + state.updateError);
    }finally{
      state.updateBusy = false;
      renderUpdatePanel();
    }
  }

  async function updateAllComponents(){
    if(state.updateBusy || state.updateChecking) return;
    var chk = state.updateCheck;
    if(!chk) return;
    var comps = (chk.components || []).filter(function(c){ return c.needsUpdate; });
    if(!comps.length){ toast('系统组件已是最新'); return; }
    var hasXwebd = comps.some(function(c){ return c.id === 'xwebd'; });
    var hasXclock = comps.some(function(c){ return c.id === 'xclock'; });
    if(hasXwebd && !confirm('本次更新包含 xwebd，完成后设备会自动重启，确定继续？')) return;
    if(!hasXwebd && hasXclock && !confirm('本次更新包含 xclock（含 launcher）：xclock 会短暂重启；launcher 有更新则需重启设备一次后生效。确定继续？')) return;
    state.updateRebootRequired = false;
    var order = { sair: 1, xclock: 2, xwebd: 3 };
    comps.sort(function(a, b){ return (order[a.id] || 9) - (order[b.id] || 9); });
    for(var i = 0; i < comps.length; i++){
      if(comps[i].id === 'xwebd') await updateSingleComponent('xwebd', true);
      else await updateSingleComponent(comps[i].id, true);
      if(state.updateError) break;
    }
    if(state.updateRebootRequired && !state.updateError) await rebootAfterLauncherUpdate();
  }

  /* ==================== 系统与服务 ==================== */
  async function renderSystem(){
    var rs = await Promise.all([
      panelApi('/api/xwebd/version'),
      panelApi('/api/xwebd/config'),
      panelApi('/api/xwebd/diag'),
      panelApi('/api/services'),
      panelApi('/api/assistant/env'),
      panelApi('/api/updates/config').catch(function(){ return {}; }),
      panelApi('/api/plugins/repo/settings').catch(function(){ return {}; })
    ]);
    var ver = (rs[0].data && !rs[0].data.error) ? rs[0].data : {};
    var xcfg = (rs[1].data && !rs[1].data.error) ? rs[1].data : {};
    var diag = (rs[2].data && !rs[2].data.error) ? rs[2].data : {};
    var svcs = (rs[3].data && !rs[3].data.error) ? rs[3].data : {};
    var aenv = (rs[4].data && !rs[4].data.error) ? rs[4].data : {};
    var ucfg = (rs[5] && rs[5].data && !rs[5].data.error) ? rs[5].data : {};
    var rset = (rs[6] && rs[6].data && !rs[6].data.error) ? rs[6].data : {};
    state.updateConfig = { auto_all: !!ucfg.auto_all, plugins: ucfg.plugins || {} };
    state.repoProxy = {
      mode: rset.mode || 'direct',
      custom: rset.custom || '',
      presets: (rset.presets && rset.presets.length) ? rset.presets : [
        { id: 'direct', name: 'GitHub 直连', prefix: '' },
        { id: 'ghproxy', name: 'ghproxy.net', prefix: 'https://ghproxy.net/' },
        { id: 'ghproxy_com', name: 'gh-proxy.com', prefix: 'https://gh-proxy.com/' },
        { id: 'ghfast', name: 'ghfast.top', prefix: 'https://ghfast.top/' }
      ]
    };
    var diagHtml = (diag.items || []).map(function(it){
      return '<li><span>' + esc(it.name) + '</span><b class="' + (it.ok ? 'ok' : 'bad') + '">' + esc(it.message || '') + '</b></li>';
    }).join('');
    var envHtml = (aenv.items || []).map(function(it){
      return '<li><span>' + esc(it.name) + '</span><b class="' + (it.ok ? 'ok' : 'bad') + '">' + esc(it.message || '') + '</b></li>';
    }).join('');
    function svcRow(label, key, on, checked, canToggle, hint){
      return '<div class="dev-toggle-row"><span>' + esc(label) + ' ' + (on ? pill('开启','ok') : pill('关闭','muted')) +
        (hint ? ' <span class="hint">' + esc(hint) + '</span>' : '') + '</span>' +
        (canToggle ? '<input class="dev-switch" type="checkbox" data-svc-toggle="' + esc(key) + '"' + (checked ? ' checked' : '') + '>' : '') + '</div>';
    }
    var usbInfo = svcs.usb_lun || {};
    var usbSupported = usbInfo.supported === true;
    var mqttInfo = svcs.mqtt || {};
    var mqttEnabled = mqttInfo.enabled === true;
    var mqttRunning = mqttInfo.running === true;
    var coreSvcHtml = [
      svcRow('xwebd 面板内核', 'xwebd', !!(svcs.xwebd && svcs.xwebd.running), false, false, '受保护'),
      svcRow('语音助手 sair', 'sair', !!(svcs.sair && svcs.sair.running), false, false, '受保护'),
      svcRow('启动看门狗', 'boot_watchdog', !!(svcs.boot_watchdog && (svcs.boot_watchdog.deployed || svcs.boot_watchdog.running)), false, false, (svcs.boot_watchdog && svcs.boot_watchdog.running) ? '运行中' : '安全机制·受保护')
    ].join('');
    var optSvcHtml = [
      svcRow('面板开机自启动', 'autostart', !!(svcs.xwebd && svcs.xwebd.autostart), !!(svcs.xwebd && svcs.xwebd.autostart), true, '写入 test.sh'),
      (usbSupported ? svcRow('USB 存储卡', 'usb_lun', !!usbInfo.enabled, !!usbInfo.enabled, true, '存储卡模式') : ''),
      svcRow('本地微聊（wxbridge）', 'mqtt', mqttEnabled || mqttRunning, mqttEnabled, true, mqttEnabled ? (mqttRunning ? '本地微聊 :8095' : '启动中…') : '关闭后释放微聊后台内存'),
      svcRow('Telnet 终端', 'telnet', !!(svcs.telnet && svcs.telnet.running), !!(svcs.telnet && svcs.telnet.running), true, '调试端口 23')
    ].join('');
    var hubData = getHub ? getHub() : null;
    var srv = (hubData && hubData.server) || {};
    var hubMet = (hubData && hubData.metrics) || {};
    var hubMq = (hubData && hubData.mqtt) || {};
    var lcStats = srv.lanchat || {};
    var srvItems = [
      ['服务运行', srv.uptime_s != null ? fmtUptime(srv.uptime_s) : '--'],
      ['设备轮询', srv.poll_sec != null ? (srv.poll_sec + ' 秒/次') : '--'],
      ['最近响应', hubMet.last_latency_ms != null && hubMet.last_latency_ms >= 0 ? (hubMet.last_latency_ms + ' ms') : '--'],
      ['预览缓存', (srv.preview_cache || 0) + ' 张 · 命中 ' + (hubMet.preview_hits || 0) + ' 次'],
      ['MCP 服务端', ':' + (srv.mcp_port || 8095) + ' · ' + (srv.mcp_tools || 0) + ' 个工具'],
      ['局域网微聊中心', (lcStats.messages != null ? lcStats.messages : '--') + ' 条消息'],
      ['电量历史记录', (srv.history_samples || 0) + ' / ' + (srv.history_max || 0) + ' 条'],
      ['HA / MQTT 桥接', (hubData && hubData.ha_bridge ? 'HA 已连接' : 'HA 未配置') + ' · MQTT ' + (hubMq.enabled ? (hubMq.connected ? '已连接' : '未连接') : '未启用')]
    ];
    var srvHtml = srvItems.map(function(x){
      return '<div class="dev-stat"><div class="k">' + esc(x[0]) + '</div><div class="v">' + esc(x[1]) + '</div></div>';
    }).join('');
    var proxyOpts = state.repoProxy.presets.map(function(p){
      return '<option value="' + esc(p.id) + '"' + (p.id === state.repoProxy.mode ? ' selected' : '') + '>' + esc(p.name) + '</option>';
    }).join('') + (state.repoProxy.mode === 'custom' ? '<option value="custom" selected>自定义代理</option>' : '');
    sectionBody().innerHTML =
      '<div class="dev-two even">' +
        '<div class="card dev-card">' +
          '<div class="card-head"><h2>xwebd 内核</h2><span class="hint">v' + esc(ver.version || '--') + '</span></div>' +
          '<div class="dev-form-grid">' +
            '<label class="cfg-field">日志采集级别<select id="devXwebdLog">' +
              ['', 'DEBUG', 'INFO', 'WARN', 'ERROR'].map(function(lv){
                var label = lv ? lv : '全部';
                return '<option value="' + lv + '"' + ((xcfg.log_level || '') === lv ? ' selected' : '') + '>' + label + '</option>';
              }).join('') +
            '</select></label>' +
            '<label class="cfg-field">上传大小限制（MB）<input id="devXwebdUpload" type="number" min="1" max="100" value="' + esc(xcfg.upload_max_mb != null ? xcfg.upload_max_mb : 10) + '"></label>' +
          '</div>' +
          '<div class="inline-actions" style="margin-top:12px"><button class="btn sm primary" id="devXwebdSave" type="button">保存内核配置</button></div>' +
          '<div class="card-head" style="margin-top:16px"><h3>自检</h3><span class="hint">' + esc(diag.summary || '') + '</span></div>' +
          '<ul class="diag-list">' + (diagHtml || '<li><span>暂无自检数据</span></li>') + '</ul>' +
        '</div>' +
        '<div class="card dev-card">' +
          '<div class="card-head"><h2>服务开关</h2><span class="hint">按重要程度排序 · 可手动选择项在最下方</span></div>' +
          '<div class="dev-toggle-list">' +
            '<div class="svc-group-title">核心服务（受保护）</div>' + coreSvcHtml +
            '<div class="svc-group-title">可选服务（手动选择）</div>' + optSvcHtml +
          '</div>' +
          '<div class="card-head" style="margin-top:16px"><h3>助手运行环境自检</h3><span class="hint">' + esc(aenv.summary || '') + '</span></div>' +
          '<ul class="diag-list">' + (envHtml || '<li><span>暂无自检数据</span></li>') + '</ul>' +
        '</div>' +
      '</div>' +
      '<div class="card dev-card">' +
        '<div class="card-head"><h2>系统更新</h2><div class="inline-actions">' +
          '<span class="hint" id="devUpdHint">尚未检测</span>' +
          '<select id="devUpdProxy" class="log-select" title="GitHub 下载线路（插件页共用）">' + proxyOpts + '</select>' +
          '<button class="btn sm ghost" id="devUpdNetTest" type="button">网络检测</button>' +
          '<span class="hint nowrap" id="devUpdNet"></span>' +
          '<button class="btn sm primary" id="devUpdCheck" type="button">检查更新</button>' +
          '<button class="btn sm primary" id="devUpdAll" type="button" disabled>更新全部</button>' +
        '</div></div>' +
        '<div class="inline-actions" style="margin-bottom:10px">' +
          '<label class="cfg-switch-line" style="width:auto;min-width:220px"><span>自动检测并更新总开关</span><input id="devUpdAutoAll" class="dev-switch" type="checkbox"></label>' +
          '<span class="hint" id="devUpdSummary"></span>' +
        '</div>' +
        '<div class="hint" style="margin-bottom:8px;line-height:1.8">一键更新说明：点「检查更新」→「更新全部」即可，无需电脑刷机；xwebd 更新会自动重启设备，xclock 立即生效；launcher 有更新时会提示重启一次后生效。首次安装/恢复原厂仍用电脑「一键刷机」。</div>' +
        '<div id="devUpdList"></div>' +
      '</div>' +
      '<div class="card dev-card">' +
        '<div class="card-head"><h2>设备维护</h2><span class="hint">危险操作需要确认 · 系统修复不会清除个人数据</span></div>' +
        '<div class="inline-actions">' +
          '<button class="btn sm primary" id="devSysRepair" type="button">系统修复</button>' +
          '<button class="btn sm" id="devSysCleanup" type="button">清理垃圾文件</button>' +
          '<button class="btn sm" id="devSysBackupConfig" type="button">备份配置</button>' +
          '<button class="btn sm" id="devSysRestoreConfigBtn" type="button">恢复配置</button>' +
          '<input id="devSysRestoreConfigFile" type="file" accept=".bak,.txt,application/octet-stream" style="display:none">' +
          '<button class="btn sm danger" id="devSysReboot" type="button">重启设备</button>' +
          '<button class="btn sm danger" id="devSysPoweroff" type="button">关机</button>' +
          '<button class="btn sm danger" id="devSysRestoreStock" type="button">恢复原版系统</button>' +
        '</div>' +
        '<div class="hint" id="devRepairHint" style="margin-top:10px">系统修复会检查授权文件、DUI 兼容补丁、启动项与运行权限，不清除个人数据。备份配置会导出闹钟/时钟/灯控/表情/电池/唤醒等设置（不含激活码、密钥和自定义提示音文件），系统更新不会覆盖个人设置。清理垃圾文件会处理旧版残留/临时文件并裁剪超大日志（保留最近日志与配置）。关机优先播放原厂动画并 9 秒断电兜底。恢复原版系统会移除全部增强组件并重启到原厂系统（仅备份少量配置到 restore_backup）。灯光控制请在插件页「灯控管理」中设置。</div>' +
      '</div>' +
      '<div class="card dev-card">' +
        '<div class="card-head"><h2>HA 服务端 · 性能与缓存</h2><span class="hint">由 Home Assistant 承担轮询缓存、预览缓存、电量记录、MCP 与微聊服务，减少智伴负担</span></div>' +
        '<div class="dev-grid">' + srvHtml + '</div>' +
        '<div class="inline-actions" style="margin-top:10px">' +
          '<button class="btn sm" id="devSrvSync" type="button">立即同步设备</button>' +
          '<button class="btn sm ghost" id="devSrvClearCache" type="button">清理预览缓存</button>' +
        '</div>' +
      '</div>';
    renderUpdatePanel();
    bind('devUpdCheck', function(){ runUpdateCheck({ silent: false }); });
    bind('devUpdAll', updateAllComponents);
    bind('devUpdNetTest', async function(){
      if(state.netTesting) return;
      var sel = $('devUpdProxy');
      var mode = sel ? sel.value : ((state.repoProxy && state.repoProxy.mode) || 'direct');
      var hostMap = { direct: 'github.com', ghproxy: 'ghproxy.net', ghproxy_com: 'gh-proxy.com', ghfast: 'ghfast.top' };
      var host = hostMap[mode] || 'github.com';
      state.netTesting = true; state.netResult = '';
      renderUpdatePanel();
      try{
        var nr = await panelApi('/api/network/test?host=' + encodeURIComponent(host));
        var nd = (nr.data && !nr.data.error) ? nr.data : {};
        if(nd.reachable){ state.netResult = nd.ms + ' ms'; toast('网络正常：' + host + ' ping ' + nd.ms + ' ms'); }
        else { state.netResult = '超时/不可达'; toast('网络检测失败：' + host + ' 不可达'); }
      }catch(e){ state.netResult = '检测失败'; toast('网络检测失败：' + e.message); }
      finally{ state.netTesting = false; renderUpdatePanel(); }
    });
    (function(){
      var sel = $('devUpdProxy'); if(!sel) return;
      sel.addEventListener('change', async function(){
        var mode = sel.value;
        try{
          var sr = await panelApi('/api/plugins/repo/settings', jsonOpts('POST', {
            mode: mode, custom: (state.repoProxy && state.repoProxy.custom) || ''
          }));
          if(!sr.ok || (sr.data && sr.data.error)) throw new Error((sr.data && sr.data.error) || '保存失败');
          state.repoProxy.mode = (sr.data && sr.data.mode) || mode;
          state.repoProxy.custom = (sr.data && sr.data.custom) || '';
          state.repoCache = null;
          state.updateCheck = null;
          state.netResult = '';
          toast('GitHub 线路已保存：' + ((sr.data && sr.data.proxy_prefix) || '直连 GitHub'));
          renderUpdatePanel();
          runUpdateCheck({ silent: true });
        }catch(e){
          toast('保存 GitHub 线路失败：' + e.message);
          renderUpdatePanel();
        }
      });
    })();
    (function(){
      var el = $('devUpdAutoAll'); if(!el) return;
      el.addEventListener('change', async function(){
        var on = el.checked;
        try{
          var r = await panelApi('/api/updates/config', jsonOpts('PUT', { auto_all: on }));
          if(!r.ok || (r.data && r.data.error)) throw new Error((r.data && r.data.error) || ('HTTP ' + r.status));
          state.updateConfig = { auto_all: !!(r.data && r.data.auto_all), plugins: (r.data && r.data.plugins) || {} };
          toast(on ? '已开启自动检测并更新（插件还需在插件页单独开启）' : '已关闭自动检测并更新总开关');
        }catch(e){
          el.checked = !on;
          toast('保存自动更新开关失败：' + e.message);
        }
        renderUpdatePanel();
      });
    })();
    bind('devXwebdSave', async function(){
      var btn = $('devXwebdSave');
      var payload = { log_level: $('devXwebdLog').value, upload_max_mb: Number($('devXwebdUpload').value) || 10 };
      busyBtn(btn, true, '保存中…');
      var r = await panelApi('/api/xwebd/config', jsonOpts('PUT', payload));
      busyBtn(btn, false, '保存内核配置');
      if(r.ok && !r.data.error){ toast('xwebd 配置已保存'); renderActive(); }
      else toast('保存失败：' + ((r.data && r.data.error) || '未知错误'));
    });
    sectionBody().querySelectorAll('[data-svc-toggle]').forEach(function(sw){
      sw.addEventListener('change', async function(){
        var key = sw.getAttribute('data-svc-toggle');
        var on = sw.checked;
        if(key === 'autostart' && !on && !confirm('确定关闭 xwebd 开机自启动？关闭后设备重启将不会自动启动面板，需要手动运行。')){
          sw.checked = true;
          return;
        }
        var r = await panelApi('/api/services/toggle', jsonOpts('POST', {service:key, action: on ? 'enable' : 'disable'}));
        var keyName = ({ mqtt:'本地微聊（wxbridge）', telnet:'Telnet 终端', autostart:'面板开机自启动', usb_lun:'USB 存储卡' })[key] || key;
        if(r.ok && r.data && !r.data.error){ toast((on ? '已开启 ' : '已关闭 ') + keyName); renderActive(); }
        else { sw.checked = !on; toast('设置失败：' + ((r.data && r.data.error) || '未知错误')); }
      });
    });
    bind('devSysRepair', async function(){
      if(!confirm('确定执行系统修复？将检查授权文件、DUI 兼容补丁、启动项与运行权限，不会清除个人数据。')) return;
      var btn = $('devSysRepair'); busyBtn(btn, true, '修复中…');
      try{
        var r = await panelApi('/api/system/repair', jsonOpts('POST', {}));
        var d = (r && r.data) || {};
        if(!r.ok || d.error || d.ok === false) throw new Error(d.error || ('HTTP ' + r.status));
        var msg = d.message || '系统修复完成';
        toast(msg);
        var h = $('devRepairHint'); if(h) h.textContent = msg;
      }catch(e){
        var h2 = $('devRepairHint'); if(h2) h2.textContent = '修复失败：' + e.message;
        toast('系统修复失败：' + e.message);
      }finally{ busyBtn(btn, false, '系统修复'); }
    });
    bind('devSysCleanup', async function(){
      if(!confirm('确定清理设备垃圾文件？将清理旧版残留/临时文件，并裁剪超大日志（保留最近日志，不动配置和闹钟数据）。')) return;
      var btn = $('devSysCleanup'); busyBtn(btn, true, '清理中…');
      try{
        var r = await panelApi('/api/files/cleanup', jsonOpts('POST', {}));
        if(!r.ok || (r.data && r.data.error)) throw new Error((r.data && r.data.error) || ('HTTP ' + r.status));
        var d = r.data || {};
        var bytes = Math.max(0, Number(d.cleaned_bytes) || 0);
        var freed = bytes >= 1048576 ? (bytes / 1048576).toFixed(2) + ' MB' : (bytes / 1024).toFixed(1) + ' KB';
        var msg = '清理完成' + (d.cleaned_files ? '，处理 ' + d.cleaned_files + ' 项' : '') + '，释放 ' + freed;
        toast(msg);
        var h = $('devRepairHint'); if(h) h.textContent = msg;
      }catch(e){ toast('清理失败：' + e.message); }
      finally{ busyBtn(btn, false, '清理垃圾文件'); }
    });
    bind('devSysBackupConfig', async function(){
      var btn = $('devSysBackupConfig'); busyBtn(btn, true, '打包中…');
      try{
        var r = await panelApi('/api/system/backup_config');
        var d = (r && r.data) || {};
        if(!r.ok || d.error || !d.backup) throw new Error(d.error || '备份内容为空');
        var bin = atob(d.backup), arr = new Uint8Array(bin.length);
        for(var i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
        var blob = new Blob([arr], {type: 'application/octet-stream'});
        var a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = d.filename || 'xiaozhi_backup.bak';
        document.body.appendChild(a); a.click();
        setTimeout(function(){ URL.revokeObjectURL(a.href); a.remove(); }, 1000);
        toast('配置备份已下载：' + a.download);
      }catch(e){ toast('备份失败：' + e.message); }
      finally{ busyBtn(btn, false, '备份配置'); }
    });
    bind('devSysRestoreConfigBtn', function(){
      var inp = $('devSysRestoreConfigFile'); if(inp){ inp.value = ''; inp.click(); }
    });
    (function(){
      var inp = $('devSysRestoreConfigFile'); if(!inp) return;
      inp.addEventListener('change', async function(){
        if(!inp.files || !inp.files.length) return;
        var file = inp.files[0];
        if(file.size > 65536){ toast('备份文件过大（应小于 64KB）'); return; }
        if(!confirm('确定恢复配置？将用备份覆盖设备上的闹钟、时钟、灯控、表情、电池与唤醒设置（不含自定义提示音文件）。')) return;
        var btn = $('devSysRestoreConfigBtn'); busyBtn(btn, true, '恢复中…');
        try{
          var fd = new FormData();
          fd.append('file', new File([file], '.config_restore.tmp', {type: 'application/octet-stream'}));
          var up = await fetch(BASE + 'panel/api/files/upload?path=' + encodeURIComponent('/var/upgrade'), {method: 'POST', body: fd});
          var uj = {}; try{ uj = await up.json(); }catch(e){ uj = {}; }
          if(!up.ok || uj.error || uj.ok === false) throw new Error(uj.error || ('上传失败 HTTP ' + up.status));
          var r = await panelApi('/api/system/restore_config', jsonOpts('POST', { name: '.config_restore.tmp' }));
          var d = (r && r.data) || {};
          if(!r.ok || d.error || d.ok === false) throw new Error(d.error || ('HTTP ' + r.status));
          var msg = '配置已恢复（' + (d.restored || 0) + ' 项），正在刷新…';
          toast(msg);
          setTimeout(function(){ renderActive(); }, 700);
        }catch(e){ busyBtn(btn, false, '恢复配置'); toast('恢复失败：' + e.message); }
      });
    })();
    bind('devSysReboot', async function(){
      if(!confirm('确定重启设备？设备将短暂离线。')) return;
      if(!confirm('再次确认：立即重启设备？')) return;
      var btn = $('devSysReboot'); busyBtn(btn, true, '重启中…'); btn.disabled = true;
      try{
        var r = await panelApi('/api/reboot', jsonOpts('POST', {}));
        if(!r.ok || (r.data && r.data.error)) throw new Error((r.data && r.data.error) || ('HTTP ' + r.status));
        var msg = '已发送重启指令，设备约 20-40 秒后恢复';
        toast(msg);
        var h = $('devRepairHint'); if(h) h.textContent = msg;
      }catch(e){ busyBtn(btn, false, '重启设备'); btn.disabled = false; toast('重启失败：' + e.message); }
    });
    bind('devSysPoweroff', async function(){
      if(!confirm('确定关机？设备将完全断电。')) return;
      if(!confirm('再次确认：立即关机？')) return;
      var btn = $('devSysPoweroff'); busyBtn(btn, true, '关机中…'); btn.disabled = true;
      try{
        var r = await panelApi('/api/poweroff', jsonOpts('POST', {}));
        if(!r.ok || (r.data && r.data.error)) throw new Error((r.data && r.data.error) || ('HTTP ' + r.status));
        var msg = '已发送关机指令，设备将播放关机动画后断电；再次使用请长按电源键开机';
        toast(msg);
        var h = $('devRepairHint'); if(h) h.textContent = msg;
      }catch(e){ busyBtn(btn, false, '关机'); btn.disabled = false; toast('关机失败：' + e.message); }
    });
    bind('devSysRestoreStock', async function(){
      if(!confirm('确定恢复原版系统？将移除面板、时钟、修改版语音助手、插件、微聊、闹钟等全部增强功能，并重启到原厂系统。')) return;
      if(!confirm('再次确认：恢复原版系统并立即重启？仅少量配置备份到 restore_backup，增强功能需重新运行一键安装才能恢复。')) return;
      var btn = $('devSysRestoreStock'); busyBtn(btn, true, '恢复中…'); btn.disabled = true;
      try{
        var r = await panelApi('/api/system/restore_stock', jsonOpts('POST', { confirm: 'restore' }));
        if(!r.ok || (r.data && r.data.error)) throw new Error((r.data && r.data.error) || ('HTTP ' + r.status));
        var msg = (r.data && r.data.message) || '已开始恢复原版系统，设备即将重启';
        toast(msg);
        var h = $('devRepairHint'); if(h) h.textContent = '正在恢复原版系统并重启，请稍候…';
      }catch(e){ busyBtn(btn, false, '恢复原版系统'); btn.disabled = false; toast('恢复失败：' + e.message); }
    });
    bind('devSrvSync', async function(){
      var btn = $('devSrvSync'); busyBtn(btn, true, '同步中…');
      try{
        var r = await api('api/refresh', jsonOpts('POST'));
        if(!r.ok || (r.data && r.data.ok === false)) throw new Error((r.data && r.data.error) || '同步失败');
        toast('设备状态已同步到服务端缓存');
        renderActive();
      }catch(e){ busyBtn(btn, false, '立即同步设备'); toast('同步失败：' + e.message); }
    });
    bind('devSrvClearCache', async function(){
      var btn = $('devSrvClearCache'); busyBtn(btn, true, '清理中…');
      try{
        var r = await api('api/hub/cache/clear', jsonOpts('POST'));
        if(!r.ok || !r.data || !r.data.ok) throw new Error((r.data && r.data.error) || '清理失败');
        toast('已清理 ' + (r.data.cleared || 0) + ' 个预览缓存');
        renderActive();
      }catch(e){ busyBtn(btn, false, '清理预览缓存'); toast('清理失败：' + e.message); }
    });
  }

  function init(ctx){
    XZ = ctx;
    BASE = ctx.base;
    api = ctx.api;
    esc = ctx.esc;
    $ = ctx.$;
    toast = ctx.toast;
    pill = ctx.pill;
    getHub = ctx.getHub;
  }

  window.XZDevice = { init: init, activate: activate, overview: overview, refreshActive: refreshActive };
})();

(function () {
  const DATA = window.PALEO_DATA || { records: [], docs: [], sites: [] };
  const CAT_COLORS = {
    '文献出版': '#d4a24c',
    '动态发现': '#5fb3d4',
    '标本馆藏': '#c98fb0',
    '数据方法': '#7ec8a0',
    '课程科普': '#a89bd4'
  };
  const VIEW_TITLES = {
    all: '全部资料', live: '最新动态', docs: '资料库文档', sites: '权威官网',
    '文献出版': '文献出版', '动态发现': '动态发现', '标本馆藏': '标本馆藏',
    '数据方法': '数据方法', '课程科普': '课程科普'
  };

  let currentView = 'all';
  let currentCat = 'all';
  let keyword = '';
  let liveData = { records: [], lastSync: null, sources: {} };
  let autoConfig = { enabled: true, intervalHours: 6 };

  const $ = (s) => document.querySelector(s);
  const content = $('#content');

  function esc(s) {
    return String(s || '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  function openExternal(url) {
    if (window.api && window.api.openExternal) window.api.openExternal(url);
    else window.open(url, '_blank');
  }

  async function init() {
    // 载入本地持久化的联网数据
    try {
      if (window.api && window.api.getLiveData) {
        liveData = await window.api.getLiveData() || liveData;
      }
    } catch (e) {}

    // 读取自动同步配置，并在后台定时同步完成后即时刷新界面
    try {
      if (window.api && window.api.getAutoConfig) autoConfig = await window.api.getAutoConfig() || autoConfig;
      if (window.api && window.api.onAutoSyncDone) {
        window.api.onAutoSyncDone(async () => {
          try { liveData = await window.api.getLiveData() || liveData; } catch (e) {}
          updateStats();
          updateSyncBar();
          render();
        });
      }
    } catch (e) {}

    updateStats();
    updateSyncBar();
    bindEvents();
    render();
  }

  function allRecords() {
    // 联网数据排前（最新动态），内置快照在后；按 URL 去重
    const seen = new Set();
    const out = [];
    (liveData.records || []).forEach(r => { const k = (r.url||'').replace(/^https?:\/\//,'').replace(/\/$/,''); if (!seen.has(k)) { seen.add(k); out.push(r); } });
    DATA.records.forEach(r => { const k = (r.url||'').replace(/^https?:\/\//,'').replace(/\/$/,''); if (!seen.has(k)) { seen.add(k); out.push(r); } });
    return out;
  }

  function updateStats() {
    const all = allRecords();
    $('#stat-records').textContent = all.length;
    $('#stat-docs').textContent = DATA.docs.length;
    $('#stat-sites').textContent = DATA.sites.length;
    ['文献出版','动态发现','标本馆藏','数据方法','课程科普'].forEach(cat => {
      const el = document.getElementById('cnt-' + cat);
      if (el) el.textContent = all.filter(x => x.category === cat).length;
    });
    document.getElementById('cnt-all').textContent = all.length;
    document.getElementById('cnt-live').textContent = (liveData.records || []).length;
    document.getElementById('cnt-docs').textContent = DATA.docs.length;
    document.getElementById('cnt-sites').textContent = DATA.sites.length;
  }

  function bindEvents() {
    document.querySelectorAll('.nav-item').forEach(item => {
      item.addEventListener('click', () => {
        document.querySelectorAll('.nav-item').forEach(i => i.classList.remove('active'));
        item.classList.add('active');
        currentView = item.dataset.view;
        currentCat = 'all';
        document.querySelectorAll('.chip').forEach(c => c.classList.toggle('active', c.dataset.cat === 'all'));
        $('#filters').style.display = (currentView === 'all' || currentView === 'live' || ['文献出版','动态发现','标本馆藏','数据方法','课程科普'].includes(currentView)) ? 'flex' : 'none';
        $('#pageTitle').textContent = VIEW_TITLES[currentView] || currentView;
        $('#pageSub').textContent = viewSubtitle(currentView);
        render();
      });
    });

    document.querySelectorAll('.chip').forEach(chip => {
      chip.addEventListener('click', () => {
        document.querySelectorAll('.chip').forEach(c => c.classList.remove('active'));
        chip.classList.add('active');
        currentCat = chip.dataset.cat;
        render();
      });
    });

    $('#searchInput').addEventListener('input', e => {
      keyword = e.target.value.trim().toLowerCase();
      $('#clearBtn').classList.toggle('show', !!keyword);
      render();
    });
    $('#clearBtn').addEventListener('click', () => {
      $('#searchInput').value = ''; keyword = '';
      $('#clearBtn').classList.remove('show');
      render();
    });

    $('#themeBtn').addEventListener('click', toggleTheme);
    $('#syncBtn').addEventListener('click', doSync);

    $('#readerOverlay').addEventListener('click', e => {
      if (e.target === $('#readerOverlay')) closeReader();
    });
    document.addEventListener('keydown', e => { if (e.key === 'Escape') closeReader(); });
  }

  function fmtTime(iso) {
    if (!iso) return '';
    try { const d = new Date(iso); return d.getFullYear() + '-' + String(d.getMonth()+1).padStart(2,'0') + '-' + String(d.getDate()).padStart(2,'0') + ' ' + String(d.getHours()).padStart(2,'0') + ':' + String(d.getMinutes()).padStart(2,'0'); } catch (e) { return iso; }
  }

  function autoHint() {
    if (!autoConfig || !autoConfig.enabled) return ' · 自动同步已关闭';
    return ' · 自动同步每 ' + autoConfig.intervalHours + ' 小时';
  }

  function updateSyncBar(state) {
    const dot = $('#syncDot'), text = $('#syncText'), actions = $('#syncActions');
    if (state === 'syncing') {
      dot.className = 'sync-dot syncing';
      text.textContent = '正在连接权威官网拉取最新资料…';
      actions.innerHTML = '';
      return;
    }
    const n = (liveData.records || []).length;
    if (n > 0 && liveData.lastSync) {
      dot.className = 'sync-dot live';
      const ok = (liveData.sources && liveData.sources.ok) || [];
      text.textContent = '已联网 · 最新动态 ' + n + ' 条 · 上次同步 ' + fmtTime(liveData.lastSync) + (ok.length ? ' · 来源：' + ok.map(s => s.name).join('、') : '') + autoHint();
      actions.innerHTML = '<button class="sync-clear" id="clearLiveBtn">清除在线数据</button>';
      const cb = document.getElementById('clearLiveBtn');
      if (cb) cb.addEventListener('click', clearLive);
    } else if (state === 'error') {
      dot.className = 'sync-dot error';
      text.textContent = '联网失败，当前显示离线快照（程序仍可正常使用）' + autoHint();
      actions.innerHTML = '';
    } else {
      dot.className = 'sync-dot';
      text.textContent = '离线快照模式 · 点击"联网同步"获取最新资料' + autoHint();
      actions.innerHTML = '';
    }
  }

  async function doSync() {
    if (!window.api || !window.api.syncNow) {
      updateSyncBar('error'); return;
    }
    $('#syncBtn').classList.add('syncing');
    $('#syncBtn').textContent = '同步中…';
    updateSyncBar('syncing');
    try {
      const r = await window.api.syncNow();
      if (r && r.ok) {
        liveData = await window.api.getLiveData();
        updateStats();
        updateSyncBar();
        render();
        if (currentView !== 'all' && currentView !== 'live') { /* 保留当前视图 */ }
      } else {
        updateSyncBar('error');
      }
    } catch (e) {
      updateSyncBar('error');
    } finally {
      $('#syncBtn').classList.remove('syncing');
      $('#syncBtn').textContent = '⬇ 联网同步';
    }
  }

  async function clearLive() {
    try {
      if (window.api && window.api.clearLiveData) await window.api.clearLiveData();
      liveData = { records: [], lastSync: null, sources: {} };
      updateStats();
      updateSyncBar();
      render();
    } catch (e) {}
  }

  function viewSubtitle(v) {
    const map = {
      all: '古脊椎动物与古人类 · 本地快照 + 联网动态',
      live: '联网抓取的最新条目 · 点击同步按钮更新',
      docs: '资料库中 20 份文档 · 点击在资料库打开',
      sites: '20 个权威机构官网 · 点击访问官方站点'
    };
    return map[v] || '按关键词检索与筛选';
  }

  function match(r) {
    if (!keyword) return true;
    return [r.title, r.source, r.summary, r.date, r.category].some(x => String(x || '').toLowerCase().includes(keyword));
  }

  function render() {
    if (currentView === 'docs') return renderDocs();
    if (currentView === 'sites') return renderSites();
    if (currentView === 'live') return renderLive();
    return renderRecords();
  }

  function renderLive() {
    let list = (liveData.records || []).filter(r => match(r));
    $('#resultCount').innerHTML = '共 <b>' + list.length + '</b> 条在线动态';
    if (!list.length) {
      content.innerHTML = '<div class="empty"><div class="e-ic">⚡</div><div class="e-t">还没有在线数据，点击右上角"联网同步"拉取最新资料</div></div>';
      return;
    }
    const html = list.map(r => {
      const color = CAT_COLORS[r.category] || '#4dd0a7';
      return `<div class="card" style="--cat-color:${color}" data-json='${esc(JSON.stringify(r))}'>
        <div class="card-top"><span class="cat-badge">${esc(r.origin || r.category)}</span><span class="card-src">${esc(r.source)}</span></div>
        <div class="card-title">${esc(r.title)}</div>
        <div class="card-summary">${esc(r.summary || '点击查看官方原文')}</div>
        <div class="card-foot"><span class="card-date">${esc(r.date || '最新')}</span><span class="card-open">阅读详情 →</span></div>
      </div>`;
    }).join('');
    content.innerHTML = '<div class="grid">' + html + '</div>';
    content.querySelectorAll('.card').forEach(card => card.addEventListener('click', () => openReader(JSON.parse(card.dataset.json))));
  }

  function renderRecords() {
    let list = allRecords().filter(r => match(r));
    if (currentView !== 'all') list = list.filter(r => r.category === currentView);
    else if (currentCat !== 'all') list = list.filter(r => r.category === currentCat);
    $('#resultCount').innerHTML = '共 <b>' + list.length + '</b> 条';
    if (!list.length) return showEmpty();

    const html = list.map(r => {
      const color = CAT_COLORS[r.category] || '#c79a52';
      return `<div class="card" style="--cat-color:${color}" data-url="${esc(r.url)}" data-json='${esc(JSON.stringify(r))}'>
        <div class="card-top">
          <span class="cat-badge">${esc(r.category)}</span>
          <span class="card-src">${esc(r.source)}</span>
        </div>
        <div class="card-title">${esc(r.title)}</div>
        <div class="card-summary">${esc(r.summary)}</div>
        <div class="card-foot">
          <span class="card-date">${esc(r.date)}</span>
          <span class="card-open">阅读详情 →</span>
        </div>
      </div>`;
    }).join('');
    content.innerHTML = '<div class="grid">' + html + '</div>';
    content.querySelectorAll('.card').forEach(card => {
      card.addEventListener('click', () => {
        try { openReader(JSON.parse(card.dataset.json)); } catch (e) { openReader({ title: card.dataset.url }); }
      });
    });
  }

  function renderDocs() {
    let list = DATA.docs.filter(d => match(d) || (d.desc && d.desc.toLowerCase().includes(keyword)));
    $('#resultCount').innerHTML = '共 <b>' + list.length + '</b> 份';
    if (!list.length) return showEmpty();
    content.innerHTML = '<div class="doc-list">' + list.map(d => `
      <div class="doc-card" data-url="${esc(d.url)}">
        <div class="d-top"><span class="d-cat">${esc(d.cat)}</span></div>
        <div class="d-title">${esc(d.title)}</div>
        <div class="d-desc">${esc(d.desc)}</div>
        <div class="d-go">在资料库打开 →</div>
      </div>`).join('') + '</div>';
    content.querySelectorAll('.doc-card').forEach(el => el.addEventListener('click', () => openExternal(el.dataset.url)));
  }

  function renderSites() {
    let list = DATA.sites.filter(s => match(s));
    $('#resultCount').innerHTML = '共 <b>' + list.length + '</b> 个';
    if (!list.length) return showEmpty();
    content.innerHTML = '<div class="site-grid">' + list.map(s => `
      <div class="site-card" data-url="${esc(s.url)}">
        <div class="s-mark">${esc(s.name.charAt(0))}</div>
        <div>
          <div class="s-name">${esc(s.name)}</div>
          <div class="s-cat">${esc(s.cat)} · 访问官网 ↗</div>
        </div>
      </div>`).join('') + '</div>';
    content.querySelectorAll('.site-card').forEach(el => el.addEventListener('click', () => openExternal(el.dataset.url)));
  }

  function showEmpty() {
    content.innerHTML = '<div class="empty"><div class="e-ic">🔎</div><div class="e-t">没有匹配的资料，试试其他关键词</div></div>';
  }

  function openReader(r) {
    const color = CAT_COLORS[r.category] || '#c79a52';
    $('#reader').innerHTML = `
      <button class="reader-close" id="readerClose">✕</button>
      <span class="r-cat" style="color:${color};background:${color}22">${esc(r.category || '资料')}</span>
      <div class="r-title">${esc(r.title)}</div>
      <div class="r-row"><span class="k">来源</span><span class="v">${esc(r.source)}</span></div>
      <div class="r-row"><span class="k">日期</span><span class="v">${esc(r.date) || '—'}</span></div>
      <div class="r-row"><span class="k">摘要</span><span class="v">${esc(r.summary) || '—'}</span></div>
      <div class="r-row"><span class="k">官方链接</span><span class="v" style="word-break:break-all">${esc(r.url)}</span></div>
      <button class="r-open" id="readerOpen">🌐 打开官方来源</button>`;
    $('#readerOverlay').classList.add('show');
    $('#readerClose').addEventListener('click', closeReader);
    $('#readerOpen').addEventListener('click', () => openExternal(r.url));
  }

  function closeReader() { $('#readerOverlay').classList.remove('show'); }

  function toggleTheme() {
    const root = document.documentElement;
    const cur = root.getAttribute('data-theme');
    if (cur === 'light') { root.removeAttribute('data-theme'); $('#themeBtn').textContent = '🌙 主题'; }
    else { root.setAttribute('data-theme', 'light'); $('#themeBtn').textContent = '☀️ 主题'; }
  }

  init();
})();

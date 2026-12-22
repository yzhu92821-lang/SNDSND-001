/**
 * 联网抓取模块 —— 古生物资料库
 * 在 Electron 主进程中运行，抓取权威官网的最新条目，合并进本地持久化数据。
 * 数据源：IVPP 科研进展、SVP 新闻、PBDB 出现记录 API。
 * 便携版：结果写入系统用户数据目录，内置快照作为首次运行的种子；断网时保留上次结果。
 */
const https = require('https');
const http = require('http');
const fs = require('fs');
const path = require('path');
const os = require('os');
const { URL } = require('url');

// 便携版不能写入安装包（asar 只读），同步数据统一放用户数据目录
function resolveDataDir() {
  try {
    const electron = require('electron');
    if (electron && electron.app && typeof electron.app.getPath === 'function') {
      return electron.app.getPath('userData');
    }
  } catch (e) {}
  // 纯 Node 环境（定时同步脚本）回退到与桌面便携版相同的用户数据目录
  return path.join(process.env.APPDATA || path.join(os.homedir(), 'AppData', 'Roaming'), 'paleo-kb');
}

const DATA_DIR = resolveDataDir();
const LIVE_FILE = path.join(DATA_DIR, 'live.json');
const SEED_FILE = path.join(__dirname, 'data', 'live.json'); // 打包在内的历史快照
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) PaleoKB/1.0';

// 带重定向跟随的 HTTP(S) GET
function get(url, timeout) {
  return new Promise((resolve, reject) => {
    const lib = url.startsWith('https') ? https : http;
    const req = lib.get(url, { headers: { 'User-Agent': UA, 'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8' }, timeout: timeout || 20000 }, res => {
      if (res.statusCode >= 300 && res.statusCode < 400 && res.headers.location) {
        req.destroy();
        return get(new URL(res.headers.location, url).href, timeout).then(resolve, reject);
      }
      const chunks = [];
      res.on('data', c => chunks.push(c));
      res.on('end', () => resolve({ code: res.statusCode, body: Buffer.concat(chunks).toString('utf8') }));
    });
    req.on('timeout', () => { req.destroy(); reject(new Error('timeout')); });
    req.on('error', reject);
  });
}

function decodeEnt(s) {
  return String(s)
    .replace(/&#8217;/g, '’').replace(/&#8216;/g, '‘')
    .replace(/&#8220;/g, '“').replace(/&#8221;/g, '”')
    .replace(/&#038;/g, '&').replace(/&amp;/g, '&')
    .replace(/&nbsp;/g, ' ').replace(/&quot;/g, '"')
    .replace(/&#\d+;/g, '').replace(/<[^>]+>/g, '')
    .trim();
}

function absUrl(base, href) {
  try { return new URL(href, base).href; } catch (e) { return href; }
}

// 解析 IVPP 科研进展： li > span.time + a[title]
function parseIVPP(html, base) {
  const out = [];
  const re = /<li>\s*<span class="time">(20\d\d-\d\d-\d\d)<\/span>\s*<a href="([^"]+)"[^>]*title="([^"]+)"/g;
  let m;
  while ((m = re.exec(html))) {
    out.push({
      source: '中科院古脊椎动物与古人类研究所 IVPP',
      title: decodeEnt(m[3]),
      date: m[1],
      summary: '',
      url: absUrl(base, m[2]),
      category: '动态发现',
      origin: 'ivpp'
    });
  }
  return out;
}

// 解析 SVP 新闻页（WordPress）
function parseSVP(html) {
  const out = [], seen = new Set();
  const re = /<a\s+href="(https:\/\/vertpaleo\.org\/[^"]+)"[^>]*>([^<]{6,100})<\/a>/g;
  let m;
  while ((m = re.exec(html))) {
    const title = decodeEnt(m[2]);
    const url = m[1];
    if (/read more|read article|learn more/i.test(title) || seen.has(url)) continue;
    if (url.endsWith('/svp-paleo-news/') || url.endsWith('/category/')) continue;
    seen.add(url);
    out.push({
      source: 'Society of Vertebrate Paleontology (SVP)',
      title,
      date: '',
      summary: '',
      url,
      category: '动态发现',
      origin: 'svp'
    });
  }
  return out;
}

// PBDB 官方 API：查询最新出现记录样本，作为"数据方法"类动态
async function fetchPBDB() {
  const url = 'https://paleobiodb.org/data1.2/occs/list.json?base_name=Dinosauria&limit=1&show=coords,time';
  const r = await get(url);
  const j = JSON.parse(r.body);
  const rec = j.records && j.records[0];
  const title = rec ? `PBDB 实时数据：${rec.tna || 'Dinosauria'}（${rec.oei || rec.eag || ''}）` : 'PBDB 数据库在线状态';
  return [{
    source: 'Paleobiology Database (PBDB)',
    title,
    date: new Date().toISOString().slice(0, 10),
    summary: rec ? `出现记录 ${rec.oid}，经度 ${rec.lng || '—'}、纬度 ${rec.lat || '—'}，年代 ${rec.oei || rec.eag || '—'}。通过 PBDB 官方 API 实时获取。` : 'PBDB API 在线，可查询化石出现记录。',
    url: 'https://paleobiodb.org/navigator/',
    category: '数据方法',
    origin: 'pbdb'
  }];
}

function readLive() {
  try {
    if (fs.existsSync(LIVE_FILE)) return JSON.parse(fs.readFileSync(LIVE_FILE, 'utf8'));
  } catch (e) {}
  // 首次运行：把内置历史快照复制到用户数据目录，便携版开箱即有最新动态
  try {
    if (fs.existsSync(SEED_FILE)) {
      const seed = JSON.parse(fs.readFileSync(SEED_FILE, 'utf8'));
      writeLive(seed);
      return seed;
    }
  } catch (e) {}
  return { records: [], lastSync: null, sources: {} };
}

function writeLive(data) {
  fs.mkdirSync(path.dirname(LIVE_FILE), { recursive: true });
  fs.writeFileSync(LIVE_FILE, JSON.stringify(data, null, 2), 'utf8');
}

function keyOf(r) {
  return (r.url || '').replace(/^https?:\/\//, '').replace(/^www\./, '').replace(/\/$/, '');
}

/** 执行一次联网同步 */
async function sync() {
  const result = { ok: [], fail: [], records: [], lastSync: new Date().toISOString() };
  const tasks = [
    { name: 'IVPP 科研进展', run: async () => {
        const r = await get('https://www.ivpp.ac.cn/xwdt/kyjz/');
        if (r.code !== 200) throw new Error('HTTP ' + r.code);
        return parseIVPP(r.body, 'https://www.ivpp.ac.cn/xwdt/kyjz/').slice(0, 20);
      }},
    { name: 'SVP 新闻', run: async () => {
        const r = await get('https://vertpaleo.org/svp-paleo-news/');
        if (r.code !== 200) throw new Error('HTTP ' + r.code);
        return parseSVP(r.body).slice(0, 20);
      }},
    { name: 'PBDB API', run: fetchPBDB }
  ];
  for (const t of tasks) {
    try {
      const recs = await t.run();
      result.records.push(...recs);
      result.ok.push({ name: t.name, count: recs.length });
    } catch (e) {
      result.fail.push({ name: t.name, error: e.message || String(e) });
    }
  }
  // 合并进历史 live 数据，按 URL 去重，保留最新
  const prev = readLive();
  const map = new Map();
  (prev.records || []).forEach(r => map.set(keyOf(r), r));
  result.records.forEach(r => map.set(keyOf(r), r));
  const merged = Array.from(map.values());
  const payload = {
    lastSync: result.lastSync,
    sources: { ok: result.ok, fail: result.fail },
    records: merged
  };
  writeLive(payload);
  result.total = merged.length;
  result.added = merged.length - (prev.records || []).length;
  return result;
}

module.exports = { sync, readLive, writeLive, LIVE_FILE, DATA_DIR };

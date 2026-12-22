/**
 * 无头定时同步入口 —— 由 Windows 任务计划程序调用
 * 运行：node sync-cli.js
 * 抓取结果与桌面便携版共用 %APPDATA%\paleo-kb\live.json，无需打开程序。
 */
const fs = require('fs');
const path = require('path');
const fetcher = require('./fetcher');

const LOG_DIR = 'D:\\PaleoKB\\logs';
const LOG_FILE = path.join(LOG_DIR, 'sync.log');

function ts() {
  return new Date().toLocaleString('zh-CN', { hour12: false });
}

function log(line) {
  try {
    fs.mkdirSync(LOG_DIR, { recursive: true });
    fs.appendFileSync(LOG_FILE, line + '\n', 'utf8');
  } catch (e) {}
  console.log(line);
}

(async () => {
  const started = Date.now();
  log(`[${ts()}] 开始定时同步`);
  try {
    const r = await fetcher.sync();
    const ok = r.ok.map(o => `${o.name}(${o.count})`).join('、') || '无';
    const fail = r.fail.map(f => `${f.name}: ${f.error}`).join('；') || '无';
    log(`  成功来源：${ok}`);
    log(`  失败来源：${fail}`);
    log(`  本次抓取 ${r.records.length} 条，累计 ${r.total} 条，净新增 ${r.added} 条`);
    log(`  数据文件：${fetcher.LIVE_FILE}`);
    log(`[${ts()}] 同步完成，耗时 ${((Date.now() - started) / 1000).toFixed(1)}s`);
  } catch (e) {
    log(`  同步异常：${e && e.stack ? e.stack : e}`);
    log(`[${ts()}] 同步失败`);
    process.exitCode = 1;
  }
})();

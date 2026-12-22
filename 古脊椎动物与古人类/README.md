# 古脊椎动物与古人类 · 资料库程序

基于 Electron 的桌面资料检索程序，内置古脊椎动物与古人类领域的权威资料、文档与站点索引，支持联网同步最新条目。

## 目录结构
- main.js / preload.js / renderer.js：Electron 主进程、预加载桥接与渲染层
- fetcher.js / sync-cli.js：联网抓取与命令行同步入口
- index.html / styles.css：界面结构与样式
- data/data.js：内置资料数据（101 条资料、20 份文档、20 个站点）
- data/live.json：联网同步快照
- assets/：应用图标
- 使用说明.md：使用说明
- 启动资料库.bat：开发模式启动脚本

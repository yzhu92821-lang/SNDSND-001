@echo off
chcp 65001 >nul
title 古生物资料库 · 检索中心
cd /d "%~dp0"

REM 优先运行打包后的绿色版 exe
if exist "dist\win-unpacked\古生物资料库.exe" (
  start "" "dist\win-unpacked\古生物资料库.exe"
  exit /b
)

REM 否则用开发依赖启动
if exist "node_modules\electron\dist\electron.exe" (
  set ELECTRON_RUN_AS_NODE=
  start "" "node_modules\electron\dist\electron.exe" .
  exit /b
)

echo 未找到 Electron 运行时，请先执行 npm install
pause

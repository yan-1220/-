@echo off
chcp 65001 > nul
title 🚴 AI 自行車配速器 - 啟動中...
cd /d "%~dp0"
cls

echo ========================================================
echo       正在啟動 AI 智慧自行車配速器 Pro
echo ========================================================
echo.

if not exist "app.py" (
    echo [錯誤] 找不到 app.py！
    pause
    exit
)

:: 1. 設定背景計時器：3秒後開啟網頁
:: 這樣可以確保 Streamlit 伺服器已經準備好，網頁才跳出來
echo [系統] 準備開啟瀏覽器...
start /b cmd /c "timeout /t 3 /nobreak >nul & start http://localhost:8501"

:: 2. 啟動 Streamlit
:: 關鍵修改：加入 --server.headless true
:: 這行指令的意思是：「Streamlit 你只管執行就好，不要幫我開視窗（由上面的指令來開）」
echo [系統] 伺服器啟動中...
echo.
streamlit run app.py --server.headless true

if %errorlevel% neq 0 (
    echo.
    echo 程式發生錯誤。
    pause
)
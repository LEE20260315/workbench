@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [%date% %time%] 运行每日提醒发信器（正式发送）...
python send_daily.py --send
echo 完成，退出码：%errorlevel%
pause

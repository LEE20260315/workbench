@echo off
"C:\Python314\python.exe" "D:\ProofOps\repos\workbench-admin\sender\send_daily.py" --send-extra >> "D:\ProofOps\repos\workbench-admin\sender\send_extra_task.log" 2>&1
exit /b %errorlevel%

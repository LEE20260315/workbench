@echo off
"C:\Python314\python.exe" "D:\ProofOps\repos\workbench-admin\sender\send_daily.py" --weekly >> "D:\ProofOps\repos\workbench-admin\sender\send_weekly_task.log" 2>&1
exit /b %errorlevel%

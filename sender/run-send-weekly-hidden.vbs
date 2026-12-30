' Admin workbench weekly report hidden launcher (no console window)
Option Explicit
Dim sh, exitCode
Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = "D:\ProofOps\repos\workbench-admin\sender"
exitCode = sh.Run("cmd.exe /c D:\ProofOps\repos\workbench-admin\sender\run-send-weekly-task.cmd", 0, True)
WScript.Quit exitCode

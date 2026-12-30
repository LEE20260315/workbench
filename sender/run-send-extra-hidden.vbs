' Admin workbench 16:30 extra reminder hidden launcher (no console window)
Option Explicit
Dim sh, exitCode
Set sh = CreateObject("WScript.Shell")
sh.CurrentDirectory = "D:\ProofOps\repos\workbench-admin\sender"
exitCode = sh.Run("cmd.exe /c D:\ProofOps\repos\workbench-admin\sender\run-send-extra-task.cmd", 0, True)
WScript.Quit exitCode

Dim WshShell, fso, currentDir
Set fso = CreateObject("Scripting.FileSystemObject")
currentDir = fso.GetParentFolderName(WScript.ScriptFullName)

Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = currentDir

' Chạy trực tiếp bằng pythonw, không tạo cửa sổ cmd.
WshShell.Run "pythonw.exe """ & currentDir & "\launcher.pyw""", 1, False

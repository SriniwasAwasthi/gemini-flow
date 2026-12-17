Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
rootDir = fso.GetParentFolderName(scriptDir)
If Not fso.FileExists(rootDir & "\main_standalone.py") Then
    rootDir = scriptDir
End If
WshShell.CurrentDirectory = rootDir

pyBin = "pythonw.exe"
If fso.FileExists(rootDir & "\runtime\pythonw.exe") Then
    pyBin = rootDir & "\runtime\pythonw.exe"
ElseIf fso.FileExists(rootDir & "\.venv\Scripts\pythonw.exe") Then
    pyBin = rootDir & "\.venv\Scripts\pythonw.exe"
ElseIf fso.FileExists(rootDir & "\venv\Scripts\pythonw.exe") Then
    pyBin = rootDir & "\venv\Scripts\pythonw.exe"
End If

WshShell.Run """" & pyBin & """ """ & rootDir & "\main_standalone.py""", 0, False

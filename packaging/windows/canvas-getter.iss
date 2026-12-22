; Inno Setup script for CanvasGetter-setup.exe (#132). Unsigned: Windows SmartScreen warns once
; ("More info" -> "Run anyway"); README.md explains it.
; Built by .github/workflows/installers.yml after PyInstaller made dist\pyinstaller\CanvasGetter:
;   iscc /DAppVersion=0.1.0 packaging\windows\canvas-getter.iss
; Installs for this user only (no administrator prompt) and adds a Start menu entry and a
; desktop shortcut. Uninstalling keeps the saved coursework (~\Canvas Getter) and settings.

#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif

[Setup]
AppId={{6F1C8E0A-3B2D-4C59-9E7A-BA5D0C132A01}
AppName=Canvas Getter
AppVersion={#AppVersion}
AppPublisher=CptS 322 Canvas Getter team
DefaultDirName={localappdata}\Programs\CanvasGetter
DefaultGroupName=Canvas Getter
DisableProgramGroupPage=yes
; No "choose a folder" page: people took it for where their coursework goes. Setup asks that later,
; in the browser. /DIR= still works, and an update goes where the app already is.
DisableDirPage=yes
PrivilegesRequired=lowest
OutputDir=..\..\dist
OutputBaseFilename=CanvasGetter-setup
SetupIconFile=..\canvas-getter.ico
UninstallDisplayIcon={app}\CanvasGetter.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; Updating while the app is open: Setup closes it (it has no window of its own to close).
CloseApplications=force
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "Put a Canvas Getter shortcut on the desktop"; Flags: checkedonce

[Files]
Source: "..\..\dist\pyinstaller\CanvasGetter\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Canvas Getter"; Filename: "{app}\CanvasGetter.exe"
Name: "{userdesktop}\Canvas Getter"; Filename: "{app}\CanvasGetter.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\CanvasGetter.exe"; Description: "Open Canvas Getter now (it opens in your web browser)"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; These run in this order, before any file is removed. Uninstalling has no "close applications"
; step, so first stop a page or sync still running, or its files would stay behind.
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM CanvasGetter.exe"; Flags: runhidden; RunOnceId: "StopApp"
; An AI app such as Claude keeps the connector running, which would lock the files.
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM canvas-getter-mcp.exe"; Flags: runhidden; RunOnceId: "StopConnector"
; Turn automatic sync off (task, saved choice). Without the program it could only fail every day.
Filename: "{app}\CanvasGetter.exe"; Parameters: "schedule off"; Flags: runhidden skipifdoesntexist; RunOnceId: "SyncOff"
; And in case the program could not do that:
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /TN ""Canvas Getter Sync"" /F"; Flags: runhidden; RunOnceId: "RemoveSync"

[Code]
// Updating while the app runs in the background: Setup calls this before it looks for files in
// use, so nothing is left to ask about and no restart is needed. "Not running" is fine.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM CanvasGetter.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  // the AI connector, which an AI app such as Claude keeps running
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM canvas-getter-mcp.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Sleep(1000);
  Result := '';
end;

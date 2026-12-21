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
DefaultDirName={localappdata}\Programs\Canvas Getter
DefaultGroupName=Canvas Getter
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\..\dist
OutputBaseFilename=CanvasGetter-setup
SetupIconFile=..\canvas-getter.ico
UninstallDisplayIcon={app}\CanvasGetter.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "Put a Canvas Getter shortcut on the desktop"; Flags: checkedonce

[Files]
Source: "..\..\dist\pyinstaller\CanvasGetter\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Canvas Getter"; Filename: "{app}\CanvasGetter.exe"
Name: "{userdesktop}\Canvas Getter"; Filename: "{app}\CanvasGetter.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\CanvasGetter.exe"; Description: "Open Canvas Getter now"; Flags: nowait postinstall skipifsilent

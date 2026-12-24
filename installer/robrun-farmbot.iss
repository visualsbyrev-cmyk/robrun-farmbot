; Rob Run Farm Bot installer (Inno Setup 6). Build with installer\build.ps1, which stages a clean copy
; of the repo and compiles RobRunFarmBot-Setup.exe into installer\Output.
;
; What it does: copies the bot to %LOCALAPPDATA%\Programs\Rob Run Farm Bot (no admin needed), runs
; install.ps1 to set up Python and the packages (installs Python 3.12 with winget if it's missing),
; adds Start menu + desktop shortcuts to the app, and registers a normal uninstaller.
; Updating: run a newer setup over it; settings.json, farm_setup.json, farm_setup2.json and learned.json (your base) are kept. The app updates
; itself: it runs the new setup with /SILENT /UPDATE=1, and /UPDATE=1 makes setup reopen the app at the end.

#ifndef AppVersion
  #define AppVersion "1.4"
#endif
#ifndef SourceDir
  #define SourceDir "..\build\stage"
#endif

[Setup]
AppId={{6F1C2B7E-4A3D-4E8B-9C21-5B7A0D9E3F41}
AppName=Rob Run Farm Bot
AppVersion={#AppVersion}
AppVerName=Rob Run Farm Bot {#AppVersion}
AppPublisher=Rob Run Farm Bot (unofficial fan tool)
AppPublisherURL=https://github.com/visualsbyrev-cmyk/robrun-farmbot
AppSupportURL=https://github.com/visualsbyrev-cmyk/robrun-farmbot
DefaultDirName={localappdata}\Programs\Rob Run Farm Bot
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
OutputBaseFilename=RobRunFarmBot-Setup
OutputDir=Output
SetupIconFile={#SourceDir}\ui\icon.ico
UninstallDisplayIcon={app}\ui\icon.ico
UninstallDisplayName=Rob Run Farm Bot
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
CloseApplications=no

[Messages]
WelcomeLabel2=This sets up Rob Run Farm Bot, which farms your ROB RUN grow room and fills your safe.%n%nSetup downloads Python and a few packages the first time, so it takes a few minutes and needs internet.%n%nUnofficial fan tool, not made by Kefir. Use at your own risk.

[Tasks]
Name: "desktopicon"; Description: "Put a shortcut on the desktop"; GroupDescription: "Shortcuts:"

[InstallDelete]
; files an older version had and this one doesn't
Type: files; Name: "{app}\tests\test_route_recorder.py"
Type: files; Name: "{app}\templates\tooltip_split.png"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{userprograms}\Rob Run Farm Bot"; Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: """{app}\app.py"""; WorkingDir: "{app}"; IconFilename: "{app}\ui\icon.ico"; Comment: "Open the ROB RUN farm bot"
Name: "{userdesktop}\Rob Run Farm Bot"; Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: """{app}\app.py"""; WorkingDir: "{app}"; IconFilename: "{app}\ui\icon.ico"; Comment: "Open the ROB RUN farm bot"; Tasks: desktopicon

[Run]
Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: """{app}\app.py"""; WorkingDir: "{app}"; Description: "Open Rob Run Farm Bot now"; Flags: postinstall nowait skipifsilent

[UninstallRun]
; close the app, overlay, bot and engine if they're running from this folder
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -Command ""Get-CimInstance Win32_Process | Where-Object {{ $_.Name -like 'python*' -and $_.CommandLine -like '*{app}*' } | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"""; Flags: runhidden; RunOnceId: "StopBot"

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Code]
procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
begin
  if CurStep = ssPostInstall then
  begin
    WizardForm.StatusLabel.Caption := 'Setting up Python and the bot''s packages (a few minutes the first time)...';
    WizardForm.ProgressGauge.Style := npbstMarquee;
    if not Exec('powershell.exe',
        '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{app}\install.ps1') + '" -NoShortcut',
        ExpandConstant('{app}'), SW_SHOWMINNOACTIVE, ewWaitUntilTerminated, ResultCode) or (ResultCode <> 0) then
    begin
      MsgBox('Setting up Python or the packages failed (code ' + IntToStr(ResultCode) + ').' + #13#10#13#10 +
             'Check your internet connection and run this setup again. If it keeps failing, install Python 3.12 from python.org ' +
             '(tick "Add to PATH") and run setup again.', mbError, MB_OK);
    end;
    WizardForm.ProgressGauge.Style := npbstNormal;
    // auto-update from the app (/UPDATE=1): reopen the app now that it's fully set up
    if ExpandConstant('{param:UPDATE|0}') = '1' then
      Exec(ExpandConstant('{app}\.venv\Scripts\pythonw.exe'), '"' + ExpandConstant('{app}\app.py') + '"',
           ExpandConstant('{app}'), SW_SHOWNORMAL, ewNoWait, ResultCode);
  end;
end;

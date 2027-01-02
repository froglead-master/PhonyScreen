; PhonyScreen's setup (Inno Setup 6; built by .github/workflows/build.yml, see phonyscreen/install.py).
;
;   iscc /DAppVersion=0.4.0 /DSourceDir=..\dist\PhonyScreen installer\PhonyScreen.iss
;
; Per machine into Program Files (only admins can change the files there), a Start-menu shortcut, an
; entry in Settings > Apps with an uninstaller, and the "PhonyScreen Tunnel" service (phonyscreen/tunnelsvc.py:
; it makes the connection to the iPhone, so the installed window runs without admin rights) with the
; firewall rule. Not code-signed on purpose
; (README: SmartScreen's "More info > Run anyway"); the release signs it with minisign like the zip.
;
; Silent use (the app's own "Install PhonyScreen" and updates): /SILENT /NORESTART /LAUNCH=1 (until 0.8.1 also
; /SUPPRESSMSGBOXES: a file in use then ended the update without a word)
; waits for a running PhonyScreen to close (closing it after ~10 s), installs, and starts the installed copy.
; Run by hand it closes a running PhonyScreen itself, as the uninstaller does.
; Any other silent use (winget: /SP- /SILENT or /VERYSILENT, /SUPPRESSMSGBOXES /NORESTART) may have nobody in front of it:
; it never asks. With a file in use it ends after its quiet tries: exit code 7, nothing changed (0.9.2).

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\PhonyScreen"
#endif
; The architecture of the build it installs (/DArch=arm64 for the native Arm64 build, 2026-12-11). The same
; AppId for both: the Arm64 setup replaces an x64 install in place (and the x64 one still runs on Arm PCs).
#ifndef Arch
  #define Arch "x64"
#endif
#if Arch == "arm64"
  #define SetupName "PhonyScreen-Setup-arm64"
  #define ArchAllowed "arm64"
#else
  #define SetupName "PhonyScreen-Setup"
  #define ArchAllowed "x64compatible"
#endif

[Setup]
; Never change the AppId (phonyscreen/install.py APP_ID): Windows would see a second app.
AppId={{9A76524A-39D4-4303-AE23-5E06A1A3694E}
AppName=PhonyScreen
AppVersion={#AppVersion}
AppVerName=PhonyScreen {#AppVersion}
AppPublisher=Froglead
AppPublisherURL=https://github.com/froglead-master/PhonyScreen
AppSupportURL=https://github.com/froglead-master/PhonyScreen/issues
AppUpdatesURL=https://github.com/froglead-master/PhonyScreen/releases
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\PhonyScreen
; Program Files only: start at login and the older-copies check rely on it
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=admin
; the app is x64 Python: native on x64, emulated on Windows on Arm
ArchitecturesAllowed={#ArchAllowed}
ArchitecturesInstallIn64BitMode={#ArchAllowed}
MinVersion=10.0.17763
OutputDir={#SourceDir}\..
OutputBaseFilename={#SetupName}
SetupIconFile=..\assets\phonyscreen.ico
UninstallDisplayIcon={app}\PhonyScreen.exe
UninstallDisplayName=PhonyScreen
WizardStyle=modern
Compression=lzma2/ultra64
SolidCompression=yes
LZMANumBlockThreads=4
; PrepareToInstall closes PhonyScreen and stops its service itself. Windows' Restart Manager must not: it closes
; whatever else has one of our files open, and console programs by Ctrl+C on their whole console. On CI that ended
; GitHub's own agent (2026-12-20, docs/ROADMAP.md 10f), and on a PC it stopped an unrelated Windows service (XtaCache).
; A file that's still in use: the setup's own "Try again" message.
CloseApplications=no
; once files are being replaced there's no way back (nothing puts back what was deleted): no Cancel then. Files in use
; are found before anything changes (PrepareToInstall), where Cancel leaves the old copy as it was.
AllowCancelDuringInstall=no
; the uninstaller asks whether to remove the user's settings (%APPDATA%\PhonyScreen)
UsedUserAreasWarning=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; a zip copy unpacked here before, or an older install: no leftover libraries
Type: filesandordirs; Name: "{app}\_internal"
; shortcuts a zip copy's first-run setup made for this user (the setup's own are for all users)
Type: files; Name: "{userprograms}\PhonyScreen.lnk"
Type: files; Name: "{userdesktop}\PhonyScreen.lnk"
Type: files; Name: "{userprograms}\PhonePane.lnk"
Type: files; Name: "{userdesktop}\PhonePane.lnk"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\PhonyScreen"; Filename: "{app}\PhonyScreen.exe"; WorkingDir: "{app}"; Comment: "Mirror and control your iPhone"
Name: "{autodesktop}\PhonyScreen"; Filename: "{app}\PhonyScreen.exe"; WorkingDir: "{app}"; Comment: "Mirror and control your iPhone"; Tasks: desktopicon

[Run]
; v0.4: "Start when you log in" was a task with admin rights; the window now runs without them and makes a
; plain Run entry instead (autostart.py carries the choice over on its next start)
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /TN PhonyScreen /F"; Flags: runhidden
; the service and the firewall rule (an update installs the service again: it points at this folder)
Filename: "{app}\PhonyScreen.exe"; Parameters: "tunnel-service install"; Flags: runhidden waituntilterminated; StatusMsg: "Setting up the PhonyScreen Tunnel service..."
; as the signed-in user, not with the setup's admin rights: the window runs without them
Filename: "{app}\PhonyScreen.exe"; Description: "Start PhonyScreen"; Flags: nowait postinstall skipifsilent runasoriginaluser
; after a silent install (an update, or a zip copy installing itself) the setup was started by an elevated
; PhonyScreen, so its "original user" has admin rights too (2026-12-11: the updated 0.4.0 started elevated).
; Explorer starts programs as the signed-in user, without admin rights.
Filename: "{win}\explorer.exe"; Parameters: """{app}\PhonyScreen.exe"""; Flags: nowait; Check: LaunchAfterSilentInstall

[UninstallRun]
; closes a running PhonyScreen the way a new launch does (it unmutes the phone if it muted it)
Filename: "{app}\PhonyScreen.exe"; Parameters: "close"; Flags: runhidden waituntilterminated; RunOnceId: "CloseApp"
Filename: "{app}\PhonyScreen.exe"; Parameters: "tunnel-service remove"; Flags: runhidden waituntilterminated; RunOnceId: "TunnelService"
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=PhonyScreen"; Flags: runhidden; RunOnceId: "FirewallRule"
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /TN PhonyScreen /F"; Flags: runhidden; RunOnceId: "StartAtLogin"
Filename: "{sys}\reg.exe"; Parameters: "delete HKCU\Software\Microsoft\Windows\CurrentVersion\Run /v PhonyScreen /f"; Flags: runhidden; RunOnceId: "StartAtLoginRun"

[UninstallDelete]
Type: filesandordirs; Name: "{app}"
; the updater's own leftovers next to the install folder (phonyscreen/updater.py)
Type: filesandordirs; Name: "{app}.previous"
Type: filesandordirs; Name: "{app}.new"
Type: filesandordirs; Name: "{app}.failed"
Type: filesandordirs; Name: "{app}.setup"
Type: files; Name: "{app}.update.json"
Type: files; Name: "{app}.update-started"

[Code]
const
  ViewerMutex = 'Local\PhonyScreen.Viewer';

function LaunchAfterSilentInstall: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:LAUNCH|0}') = '1');
end;

function NobodyToAsk: Boolean;
{ A silent setup that PhonyScreen itself didn't start (winget, a company's software distribution, a script). }
begin
  Result := WizardSilent and not LaunchAfterSilentInstall;
end;

procedure ExitProcess(Code: Cardinal);
  external 'ExitProcess@kernel32.dll stdcall';

function CantInstall(Why: String): String;
{ PrepareToInstall's answer when it can't go on. Inno Setup then ends with exit code 7 and says why in a message, which
  waits for OK unless /SUPPRESSMSGBOXES was passed. With nobody to ask and without that switch: ended here, same code. }
var
  I: Integer;
begin
  Log('Nothing was installed: ' + Why);
  Result := Why;
  if NobodyToAsk then
  begin
    for I := 1 to ParamCount do
      if CompareText(ParamStr(I), '/SUPPRESSMSGBOXES') = 0 then
        Exit;
    DelTree(ExpandConstant('{tmp}'), True, True, True);
    ExitProcess(7);
  end;
end;

function RunningFromApp: Integer;
{ How many processes run PhonyScreen.exe from the install folder: the window, the Tunnel service and its helpers.
  Asked through WMI (the setup runs as admin: it sees every process's path); unknown = 0. }
var
  Locator, Service, Procs: Variant;
  Path: String;
begin
  Result := 0;
  try
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Service := Locator.ConnectServer('.', 'root\CIMV2');
    Path := ExpandConstant('{app}\PhonyScreen.exe');
    StringChangeEx(Path, '\', '\\', True);
    Procs := Service.ExecQuery('SELECT ProcessId FROM Win32_Process WHERE ExecutablePath = ''' + Path + '''');
    Result := Procs.Count;
  except
    Result := 0;
  end;
end;

function CreateFileW(Name: String; Access, Share: Cardinal; Sec: Cardinal; Disp, Flags: Cardinal; Template: Cardinal): THandle;
  external 'CreateFileW@kernel32.dll stdcall';
function CloseHandle(H: THandle): BOOL; external 'CloseHandle@kernel32.dll stdcall';

function FirstInUse(Dir: String): String;
{ The first file under Dir that couldn't be deleted or replaced now, or ''. Opened for writing and deleting while
  sharing everything: that fails whenever deleting would (a loaded DLL, a running exe, a file opened without
  sharing), and an ordinary scanner that shares everything doesn't count. }
var
  F: TFindRec;
  H: THandle;
  Err: Integer;
begin
  Result := '';
  if FindFirst(Dir + '\*', F) then
  try
    repeat
      if (F.Name <> '.') and (F.Name <> '..') then
        if F.Attributes and FILE_ATTRIBUTE_DIRECTORY <> 0 then
          Result := FirstInUse(Dir + '\' + F.Name)
        else begin
          H := CreateFileW(Dir + '\' + F.Name, $40010000, 7, 0, 3, $80, 0);  { GENERIC_WRITE + DELETE, OPEN_EXISTING }
          if H = $FFFFFFFF then begin
            Err := DLLGetLastError;
            if (Err = 32) or (Err = 5) then  { in use (sharing violation), or access denied (a running exe) }
              Result := Dir + '\' + F.Name;
          end else
            CloseHandle(H);
        end;
    until (Result <> '') or not FindNext(F);
  finally
    FindClose(F);
  end;
end;

procedure StartAgain(Exe: String);
{ After a Cancel: the copy this setup closed runs again, as the signed-in user (Explorer starts it without admin
  rights, as after an update). }
var
  Code: Integer;
begin
  if FileExists(Exe) then
  begin
    Log('Starting PhonyScreen again: nothing was changed');
    Exec(ExpandConstant('{win}\explorer.exe'), '"' + Exe + '"', '', SW_SHOW, ewNoWait, Code);
  end;
end;

function CloseOurs(First: Boolean): Boolean;
{ PhonyScreen closed, its service stopped and their helpers gone (they hold the files); False if something still
  runs from the install folder. Again before each Try again: it may have been started meanwhile (2026-12-21, CI: the
  service started again while the question was up, and PhonyScreen.exe itself was in use). }
var
  I, Code: Integer;
  Exe: String;
begin
  { The tunnel service runs PhonyScreen.exe from the install folder: stop it before the files change (waited for
    below, with the rest: a fixed 3 s wasn't always enough). }
  Exec(ExpandConstant('{sys}\sc.exe'), 'stop PhonyScreenTunnel', '', SW_HIDE, ewWaitUntilTerminated, Code);
  { The app started this setup and is closing (an update, its own Install): give it a moment. }
  if First and WizardSilent then
  begin
    I := 0;
    while CheckForMutexes(ViewerMutex) and (I < 20) do
    begin
      Sleep(500);
      I := I + 1;
    end;
  end;
  { Still open (run by hand, or the app didn't close): closed the way the uninstaller does it ("close": as a new
    launch takes over; it unmutes the iPhone if PhonyScreen muted it), as an update ("--setup": it doesn't lock the
    iPhone; a copy older than 0.8.0 ignores it and may). Nothing else does
    it (CloseApplications=no; 0.8.0's hand pass: "DeleteFile failed; code 5. Access is denied." on PhonyScreen.exe). }
  Exe := ExpandConstant('{app}\PhonyScreen.exe');
  if (CheckForMutexes(ViewerMutex) or (RunningFromApp > 0)) and FileExists(Exe) then
    Exec(Exe, 'close --setup', '', SW_HIDE, ewNoWait, Code);  { (any of ours: the first-run checklist too) }
  { Gone, all of it: the window, the service, its helpers and the "close" just started. Not longer than a minute: in a
    damaged copy "close" can stand at an error message nobody sees. }
  I := 0;
  while ((RunningFromApp > 0) or CheckForMutexes(ViewerMutex)) and (I < 120) do
  begin
    Sleep(500);
    I := I + 1;
  end;
  Result := RunningFromApp = 0;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  I, Tries: Integer;
  Exe, InUse: String;
  WasOpen: Boolean;
begin
  Result := '';
  Exe := ExpandConstant('{app}\PhonyScreen.exe');
  { An update (the app started this setup and is closing) or a window open now: started again after a Cancel. }
  WasOpen := LaunchAfterSilentInstall or CheckForMutexes(ViewerMutex);
  if not CloseOurs(True) then
  begin
    Result := CantInstall('PhonyScreen is still running. Quit it from its tray icon, then run the setup again.');
    Exit;
  end;
  { Every file of the install folder must be free before anything is deleted: [InstallDelete] removes _internal
    first, and nothing puts back what was deleted (2026-12-20, docs/ROADMAP.md 10f: a file in use left 6 of 2,341
    files and a copy that couldn't start). A scanner lets go within moments: a few quiet tries, then the question;
    the same after each Try again (2026-12-22, CI: PhonyScreen.exe locked 0.13 s after it, asked at once again).
    With nobody to ask: a few more tries, as there's no Try again, then the end with nothing changed. }
  Tries := 5;
  if NobodyToAsk then
    Tries := 15;
  I := 0;
  repeat
    InUse := FirstInUse(ExpandConstant('{app}'));
    if InUse = '' then
      Break;
    I := I + 1;
    if I < Tries then
    begin
      Log('In use, a quiet try in a second: ' + InUse);
      Sleep(1000);
    end else begin
      Log('In use by another program: ' + InUse);
      if NobodyToAsk then
      begin
        if WasOpen then
          StartAgain(Exe);
        Result := CantInstall('A PhonyScreen file is in use by another program: ' + InUse + '. Nothing was changed.');
        Exit;
      end;
      { (shown even with /SUPPRESSMSGBOXES, which 0.8.1's updater passes: unanswered, nothing is changed) }
      if TaskDialogMsgBox('A PhonyScreen file is in use by another program',
           InUse + #13#10#13#10 + 'Nothing has been changed yet. Close that program, then try again.',
           mbError, MB_RETRYCANCEL, ['Try again', 'Cancel'], 0) <> IDRETRY then
      begin
        Log('Canceled with a file in use: nothing was changed');
        if WasOpen then
          StartAgain(Exe);
        Result := 'Setup was canceled. Nothing was changed.';
        Exit;
      end;
      if not CloseOurs(False) then
      begin
        Result := CantInstall('PhonyScreen is still running. Quit it from its tray icon, then run the setup again.');
        Exit;
      end;
      I := 0;  { (the quiet tries again before the next question) }
    end;
  until False;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Settings: String;
begin
  if (CurUninstallStep = usPostUninstall) and not UninstallSilent then
  begin
    Settings := ExpandConstant('{userappdata}\PhonyScreen');
    if DirExists(Settings) then
      if MsgBox('Also remove your PhonyScreen settings and log?' + #13#10 +
                'Screenshots and recordings stay.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(Settings, True, True, True);
  end;
end;

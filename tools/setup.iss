; The Windows setup program, for Inno Setup 7. tools/build_setup.py fills in Source, Output, Version and every Text,
; which come from shiroha/strings.
; It installs for one user, without an admin password, and never touches saves, links, Steam or Syncthing.

; tools/try_setup.py gives its test copy another name, ID and mutex, so it can't touch an installed app.
#ifndef Name
  #define Name "Shiroha-chan"
  #define Id "6E0B7C52-3E0C-4C0B-9C39-6D2F1B5A7E41"
  #define Mutex "Shiroha-chan-is-running"
#endif

#define Files "{app}\shiroha-files"
#define Python Files + "\python\pythonw.exe"
#define App Files + "\shiroha.pyz"

[Setup]
AppId={{{#Id}}
AppName={#Name}
AppVersion={#Version}
AppVerName={#Name}
AppMutex={#Mutex}
DefaultDirName={autopf}\{#Name}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
DisableProgramGroupPage=yes
; An update suggests what is set in the app now, not what was ticked at the last setup.
UsePreviousTasks=no
; Never end the app by force: it may be in the middle of a change. AppMutex asks to quit it instead.
CloseApplications=no
; Else the app that this setup opens could not follow the links to the saves, and neither could Steam and the
; games after a restart from the app. This protection is for setups with admin rights, which this one never has.
RedirectionGuard=no
WizardStyle=modern
SetupIconFile={#Source}\shiroha.ico
UninstallDisplayIcon={#Files}\shiroha.ico
UninstallDisplayName={#Name}
Compression=lzma2/max
SolidCompression=yes
OutputDir={#Output}
OutputBaseFilename={#Name}-Setup

[Messages]
SetupAppRunningError={#TextRunning}
UninstallAppRunningError={#TextRunning}
ConfirmUninstall={#TextUninstall}

[Tasks]
Name: login; Description: "{#TextLogin}"; Check: not TurnedOff
Name: loginagain; Description: "{#TextLogin}"; Flags: unchecked; Check: TurnedOff

[InstallDelete]
; Files of the version before. The folder has a name of its own, so nothing else can be in it.
Type: filesandordirs; Name: "{#Files}"

[Files]
Source: "{#Source}\*"; DestDir: "{#Files}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\{#Name}"; Filename: "{#Python}"; Parameters: """{#App}"" tray --open"; WorkingDir: "{#Files}"; IconFilename: "{#Files}\shiroha.ico"; AppUserModelID: "Shiroha-chan"; Comment: "{#TextAbout}"

[Run]
Filename: "{#Python}"; Parameters: """{#App}"" login on"; StatusMsg: "{#TextAdding}"; Tasks: login or loginagain
Filename: "{#Python}"; Parameters: """{#App}"" login off"; Tasks: not (login or loginagain)
Filename: "{#Python}"; Parameters: """{#App}"" tray --open"; Description: "{#TextOpen}"; Flags: postinstall nowait skipifsilent

[UninstallRun]
; Only takes away the entry of this copy
Filename: "{#Python}"; Parameters: """{#App}"" login off"; RunOnceId: "login"

[UninstallDelete]
Type: filesandordirs; Name: "{#Files}"

[Code]
{ True if a program from the installed files runs. Its own file can't be opened for writing then. }
function InUse: Boolean;
var
  Name: String;
  Tries: Integer;
begin
  Name := ExpandConstant('{#Python}');
  Result := FileExists(Name);
  Tries := 0;
  while Result and (Tries < 10) do begin  { a virus scanner, or an app that is just closing, only needs a moment }
    try
      TFileStream.Create(Name, fmOpenReadWrite or fmShareExclusive).Free;
      Result := False;
    except
      Sleep(200);
    end;
    Tries := Tries + 1;
  end;
end;

{ AppMutex is only looked at when this program opens. The app may have started since, such as at login.
  Asks to quit it until it is gone. False if the user cancels. }
function AppIsClosed(const Text: String): Boolean;
begin
  Result := True;
  while Result and (CheckForMutexes('{#Mutex}') or InUse) do
    Result := SuppressibleMsgBox(Text, mbError, MB_OKCANCEL, IDCANCEL) = IDOK;
end;

{ Comes before any file is changed }
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  if not AppIsClosed(SetupMessage(msgSetupAppRunningError)) then
    Result := SetupMessage(msgSetupAppRunningError);
end;

{ Where the app writes what is left on this PC, to show it at the end }
function LeftFile: String;
begin
  Result := GetTempDir + '{#Name} uninstalled.txt';
end;

{ The app has its own window for this: it shows every step and gives the saves back first. It ends with 10 if this
  program should go on, and with 0 if the user cancelled. Anything else means that the app does not work any more.
  Then this program asks as usual, and removes only the program. So it does with /SILENT, without asking. }
function InitializeUninstall: Boolean;
var
  Code, Number: Integer;
  Words: String;
begin
  Result := True;
  if UninstallSilent then
    Exit;
  DeleteFile(LeftFile);
  if not FileExists(ExpandConstant('{#Python}')) or not Exec(ExpandConstant('{#Python}'),
      ExpandConstant('"{#App}" uninstall --ask --left ') + AddQuotes(LeftFile), ExpandConstant('{win}'),
      SW_SHOWNORMAL, ewWaitUntilTerminated, Code) then
    Exit;
  Result := (Code <> 0) and (Code <> 10);
  if Code <> 10 then
    Exit;
  Words := '/SILENT';
  for Number := 1 to ParamCount do
    if (Pos('/LOG', Uppercase(ParamStr(Number))) = 1) or (CompareText(ParamStr(Number), '/SUPPRESSMSGBOXES') = 0) then
      Words := Words + ' ' + AddQuotes(ParamStr(Number));
  Exec(ExpandConstant('{uninstallexe}'), Words, ExpandConstant('{win}'), SW_SHOWNORMAL, ewNoWait, Code);
end;

procedure ShowWhatIsLeft;
var
  Lines: TArrayOfString;
  Text: String;
  Number: Integer;
begin
  if not LoadStringsFromFile(LeftFile, Lines) then
    Exit;
  DeleteFile(LeftFile);
  for Number := 0 to GetArrayLength(Lines) - 1 do
    Text := Text + Lines[Number] + #13#10;
  Log(Text);
  SuppressibleMsgBox(Trim(Text), mbInformation, MB_OK, IDOK);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usUninstall) and not AppIsClosed(SetupMessage(msgUninstallAppRunningError)) then
    Abort;
  if CurUninstallStep = usDone then
    ShowWhatIsLeft;
end;

{ True if this is an update, and the app does not start at login now. }
function TurnedOff: Boolean;
begin
  Result := RegKeyExists(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Uninstall\' + '{' + '{#Id}' + '}_is1')
    and not RegValueExists(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'Shiroha-chan');
end;

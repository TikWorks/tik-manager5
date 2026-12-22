; Tik Manager 5 installer for Windows (Inno Setup 6).
;
; Built by .github/workflows/package.yml:
;   iscc /DAppVersion=5.0.0.dev0 /DAppVersionNumeric=5.0.0.0 /DStageDir=<staged folder>
;        /DOutputDir=<out> packaging\windows\TikManager5.iss
; The staged folder comes from `python packaging/build.py stage win-x64 ...`.
;
; Per-user by default: no admin rights, installs to %LOCALAPPDATA%\Programs\TikManager5,
; puts bin\ (tik.cmd, tik-hub.cmd) on the user's PATH and adds "Tik Manager Hub" to the Start menu.
; /ALLUSERS installs for everyone (needs admin). Install, then a page lists the DCCs found on
; this computer with a box each (ticked when it can run Tik Manager): the ticked ones get the Tik
; Manager menu, an unticked one that had it loses it. Then Finish (which opens the hub). Silent:
;   TikManager5-<version>-win-x64-setup.exe /VERYSILENT /SUPPRESSMSGBOXES /CURRENTUSER
; installs into every DCC found; /DCC=maya,houdini only into those, /NODCC into none. /STUDIO="\\server\tik_studio" sets
; the studio folder every person on this computer starts with (TM5-172; written to
; {app}\defaults.json by `tik defaults set`; a person's own studio folder comes first). The uninstaller removes the DCC
; integrations as well. Nothing here touches the network.

#ifndef AppVersion
  #define AppVersion "0.0.0.dev0"
#endif
#ifndef AppVersionNumeric
  #define AppVersionNumeric "0.0.0.0"
#endif
#ifndef StageDir
  #define StageDir "..\..\build\stage-win-x64"
#endif
#ifndef OutputDir
  #define OutputDir "..\..\build\installers"
#endif

[Setup]
AppId={{8C7A2F4E-5B1D-4E7A-9C3B-2D6F1A0E4B57}
AppName=Tik Manager 5
AppVersion={#AppVersion}
AppVerName=Tik Manager 5 {#AppVersion}
AppPublisher=Arda Kutlu
AppPublisherURL=https://github.com/TikWorks/tik-manager5
AppSupportURL=https://github.com/TikWorks/tik-manager5
VersionInfoVersion={#AppVersionNumeric}
VersionInfoProductName=Tik Manager 5
; SignPath checks both product fields of the file it signs (signpath-artifact-configuration.xml).
VersionInfoProductVersion={#AppVersionNumeric}
; Both are the numeric version, so the check passes whichever of the two it reads.
VersionInfoProductTextVersion={#AppVersionNumeric}
; No spaces in the folder: Maya module files and DCC paths stay simple.
DefaultDirName={autopf}\TikManager5
DefaultGroupName=Tik Manager 5
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableWelcomePage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=commandline
; x64compatible needs Inno Setup 6.3; older 6.x compilers know only x64.
#if Ver < EncodeVer(6, 3, 0)
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
#else
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
#endif
MinVersion=10.0
OutputDir={#OutputDir}
OutputBaseFilename=TikManager5-{#AppVersion}-win-x64-setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ChangesEnvironment=yes
CloseApplications=yes
SetupLogging=yes
UninstallDisplayName=Tik Manager 5
UninstallDisplayIcon={app}\python\pythonw.exe
#ifdef Sign
; ISCC /Stiksign="signtool.exe sign /f cert.pfx /p ... /fd sha256 /tr <timestamp url> /td sha256 $f"
SignTool=tiksign
SignedUninstaller=yes
#endif

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[InstallDelete]
; An upgrade replaces the code whole, as on macOS and Linux: a module an earlier version had
; must not be left behind to be imported. defaults.json (the default studio) stays.
Type: filesandordirs; Name: "{app}\src"
Type: filesandordirs; Name: "{app}\bridge"
Type: filesandordirs; Name: "{app}\hub"
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\bin"
Type: filesandordirs; Name: "{app}\wheels"
Type: filesandordirs; Name: "{app}\licenses"

[Files]
Source: "{#StageDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; pythonw.exe: the hub starts without a console window.
Name: "{autoprograms}\Tik Manager Hub"; Filename: "{app}\python\pythonw.exe"; Parameters: "-E -s ""{app}\hub\run_hub.py"""; WorkingDir: "{userdocs}"; Comment: "Tik Manager 5 project hub"

[Run]
Filename: "{app}\python\python.exe"; Parameters: "-E -s -m tik_manager5.cli defaults set --studio ""{code:StudioArg}"""; WorkingDir: "{app}"; StatusMsg: "Setting the default studio..."; Flags: runhidden waituntilterminated; Check: HasStudio
Filename: "{app}\python\pythonw.exe"; Parameters: "-E -s ""{app}\hub\run_hub.py"""; WorkingDir: "{userdocs}"; Description: "Open Tik Manager Hub"; Flags: postinstall nowait skipifsilent

[UninstallRun]
Filename: "{app}\python\python.exe"; Parameters: "-E -s -m tik_manager5.cli dcc install --all --uninstall"; WorkingDir: "{app}"; Flags: runhidden waituntilterminated; RunOnceId: "TikDccUninstall"

[UninstallDelete]
; __pycache__ folders and anything else written after installation.
Type: filesandordirs; Name: "{app}"

[Code]
function NoDcc: Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), '/NODCC') = 0 then
      Result := True;
end;

function StudioParam(Param: String): String;
begin
  Result := ExpandConstant('{param:STUDIO|}');
end;

function HasStudio: Boolean;
begin
  Result := StudioParam('') <> '';
end;

// /STUDIO for the python.exe command line, inside quotes: backslashes just before the closing
// quote would escape it (\\server\tik_studio\ would get a stray quote), so they are doubled.
function StudioArg(Param: String): String;
var
  I: Integer;
begin
  Result := StudioParam('');
  I := Length(Result);
  while (I > 0) and (Result[I] = '\') do
  begin
    Result := Result + '\';
    I := I - 1;
  end;
end;

function EnvRoot: Integer;
begin
  if IsAdminInstallMode then
    Result := HKEY_LOCAL_MACHINE
  else
    Result := HKEY_CURRENT_USER;
end;

function EnvKey: String;
begin
  if IsAdminInstallMode then
    Result := 'SYSTEM\CurrentControlSet\Control\Session Manager\Environment'
  else
    Result := 'Environment';
end;

procedure AddToPath(Dir: String);
var
  Paths: String;
begin
  if not RegQueryStringValue(EnvRoot, EnvKey, 'Path', Paths) then
    Paths := '';
  if Pos(';' + Uppercase(Dir) + ';', ';' + Uppercase(Paths) + ';') > 0 then
    exit;
  if (Paths <> '') and (Copy(Paths, Length(Paths), 1) <> ';') then
    Paths := Paths + ';';
  RegWriteExpandStringValue(EnvRoot, EnvKey, 'Path', Paths + Dir);
end;

procedure RemoveFromPath(Dir: String);
var
  Paths: String;
  P: Integer;
begin
  if not RegQueryStringValue(EnvRoot, EnvKey, 'Path', Paths) then
    exit;
  Paths := ';' + Paths + ';';
  P := Pos(';' + Uppercase(Dir) + ';', Uppercase(Paths));
  if P = 0 then
    exit;
  Delete(Paths, P, Length(Dir) + 1);
  Paths := Copy(Paths, 2, Length(Paths) - 2);
  RegWriteExpandStringValue(EnvRoot, EnvKey, 'Path', Paths);
end;

// The DCCs ------------------------------------------------------------------------
// After the files are in, a page lists what `tik dcc list --tsv` found (one line per DCC:
// name, label, ticked, installed; tab separated) with a box each. Next installs into the
// ticked ones and takes Tik Manager out of an unticked one an earlier install set up.

var
  DccPage: TInputOptionWizardPage;
  DccNames: TArrayOfString;
  DccInstalled: array of Boolean;
  DccLoaded: Boolean;

// The Ready page says what the installation changes before Install is pressed (a condition
// of SignPath Foundation: no system change without a warning).
function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo,
  MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
begin
  Result := 'Setup will:' + NewLine +
    Space + '- copy Tik Manager 5 to ' + ExpandConstant('{app}') + NewLine +
    Space + '- add Tik Manager Hub to the Start menu' + NewLine +
    Space + '- add its bin folder to PATH, for the tik command' + NewLine + NewLine +
    'Next it asks which of your DCCs get the Tik Manager menu.' + NewLine + NewLine +
    'Uninstalling undoes all of this. Your projects are never touched.';
end;

procedure InitializeWizard;
begin
  DccPage := CreateInputOptionPage(wpInfoAfter, 'Install into your DCCs',
    'Choose the applications that get the Tik Manager menu.',
    'These were found on this computer. Untick any you want to leave alone; an unticked ' +
    'one that already has Tik Manager loses it. You can change it later with ' +
    '"tik dcc install --pick" in a Command Prompt.',
    False, False);
end;

// tik with the Python of this install, its output into a file (Inno Setup 6.2 has no
// ExecAndCaptureOutput).
function RunTik(Args, OutFile: String; var Code: Integer): Boolean;
begin
  Result := Exec(ExpandConstant('{cmd}'),
    '/C ""' + ExpandConstant('{app}\python\python.exe') + '" -E -s -m tik_manager5.cli ' + Args +
    ' > "' + OutFile + '" 2>&1"', ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, Code);
end;

function NextField(var Line: String): String;
var
  P: Integer;
begin
  P := Pos(#9, Line);
  if P = 0 then
  begin
    Result := Line;
    Line := '';
  end
  else
  begin
    Result := Copy(Line, 1, P - 1);
    Delete(Line, 1, P);
  end;
end;

procedure LoadDccs;
var
  Lines: TArrayOfString;
  Line, ListFile: String;
  I, N, Code: Integer;
begin
  DccLoaded := True;
  ListFile := ExpandConstant('{tmp}\dccs.tsv');
  RunTik('dcc list --tsv --output "' + ListFile + '"', ExpandConstant('{tmp}\dccs.log'), Code);
  if LoadStringsFromFile(ListFile, Lines) then
    for I := 0 to GetArrayLength(Lines) - 1 do
    begin
      Line := Trim(Lines[I]);
      if Line = '' then
        continue;
      N := GetArrayLength(DccNames);
      SetArrayLength(DccNames, N + 1);
      SetArrayLength(DccInstalled, N + 1);
      DccNames[N] := NextField(Line);
      DccPage.Add(NextField(Line));
      DccPage.Values[N] := NextField(Line) = '1';
      DccInstalled[N] := NextField(Line) = '1';
    end;
  if GetArrayLength(DccNames) = 0 then
    DccPage.SubCaptionLabel.Caption := 'No DCCs were found on this computer. If one is ' +
      'installed in an unusual folder, set TIK_MAYA_EXE (or TIK_HOUDINI_EXE and so on) and ' +
      'run "tik dcc install --pick" later.';
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PageID = DccPage.ID) and NoDcc;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = DccPage.ID) and not DccLoaded then
    LoadDccs;
end;

procedure InstallDccs(Args: String);
var
  Code: Integer;
  Log: AnsiString;
begin
  if Args = '' then
    exit;
  RunTik('dcc install ' + Args, ExpandConstant('{app}\dcc-install.log'), Code);
  if (Code <> 0) and not WizardSilent then
  begin
    LoadStringFromFile(ExpandConstant('{app}\dcc-install.log'), Log);
    MsgBox('Some DCCs could not be set up:' + #13#10#13#10 + String(Log), mbError, MB_OK);
  end;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  I: Integer;
  Add, Remove: String;
begin
  Result := True;
  if CurPageID <> DccPage.ID then
    exit;
  Add := '';
  Remove := '';
  for I := 0 to GetArrayLength(DccNames) - 1 do
    if DccPage.Values[I] then
      Add := Add + ' ' + DccNames[I]
    else if DccInstalled[I] then
      Remove := Remove + ' ' + DccNames[I];
  if Remove <> '' then
    InstallDccs('--uninstall' + Remove);
  InstallDccs(Trim(Add));
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Names: String;
begin
  if CurStep = ssPostInstall then
  begin
    AddToPath(ExpandConstant('{app}\bin'));
    // Silent installs show no pages: every DCC found, or the ones /DCC= names.
    if WizardSilent and not NoDcc then
    begin
      Names := ExpandConstant('{param:DCC|}');
      StringChangeEx(Names, ',', ' ', True);
      if Names = '' then
        InstallDccs('--all')
      else
        InstallDccs(Names);
    end;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RemoveFromPath(ExpandConstant('{app}\bin'));
end;

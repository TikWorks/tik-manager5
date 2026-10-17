; Tik Manager 5 installer for Windows (Inno Setup 6).
;
; Built by .github/workflows/package.yml:
;   iscc /DAppVersion=5.0.0.dev0 /DAppVersionNumeric=5.0.0.0 /DStageDir=<staged folder>
;        /DOutputDir=<out> packaging\windows\TikManager5.iss
; The staged folder comes from `python packaging/build.py stage win-x64 ...`.
;
; Per-user by default: no admin rights, installs to %LOCALAPPDATA%\Programs\TikManager5,
; puts bin\ (tik.cmd, tik-hub.cmd) on the user's PATH and adds "Tik Manager Hub" to the Start menu.
; /ALLUSERS installs for everyone (needs admin). Two clicks: Install, then Finish (which by
; default installs into the detected DCCs and opens the hub). Silent:
;   TikManager5-<version>-win-x64-setup.exe /VERYSILENT /SUPPRESSMSGBOXES /CURRENTUSER
; also installs into the DCCs; add /NODCC to skip that. /STUDIO="\\server\tik_studio" sets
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
AppPublisherURL=https://github.com/masqu3rad3/tik-manager5
AppSupportURL=https://github.com/masqu3rad3/tik-manager5
VersionInfoVersion={#AppVersionNumeric}
VersionInfoProductName=Tik Manager 5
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

[Files]
Source: "{#StageDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; pythonw.exe: the hub starts without a console window.
Name: "{autoprograms}\Tik Manager Hub"; Filename: "{app}\python\pythonw.exe"; Parameters: "-E -s ""{app}\hub\run_hub.py"""; WorkingDir: "{userdocs}"; Comment: "Tik Manager 5 project hub"

[Run]
Filename: "{app}\python\python.exe"; Parameters: "-E -s -m tik_manager5.cli dcc install --all"; WorkingDir: "{app}"; StatusMsg: "Installing Tik Manager into the DCCs found on this computer..."; Description: "Install Tik Manager into detected DCCs"; Flags: postinstall runhidden waituntilterminated; Check: not NoDcc
Filename: "{app}\python\python.exe"; Parameters: "-E -s -m tik_manager5.cli defaults set --studio ""{code:StudioParam}"""; WorkingDir: "{app}"; StatusMsg: "Setting the default studio..."; Flags: runhidden waituntilterminated; Check: HasStudio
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

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    AddToPath(ExpandConstant('{app}\bin'));
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RemoveFromPath(ExpandConstant('{app}\bin'));
end;

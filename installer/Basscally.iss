#define Version "0.1.0"
#define ProjectURL "https://github.com/ogundipemichael81-rgb/basscally-9-1"

[Setup]
AppId={{D6CC1D95-87F5-4FA3-BD04-8AA9CD900941}
AppName=Basscally 9.1
AppVersion={#Version}
AppPublisher=Basscally
AppPublisherURL={#ProjectURL}
AppSupportURL={#ProjectURL}/issues
AppUpdatesURL={#ProjectURL}/releases
DefaultDirName={localappdata}\Programs\Basscally 9.1
DefaultGroupName=Basscally 9.1
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0
UninstallDisplayIcon={app}\Basscally.exe
AppMutex=Local\BasscallyHeadphoneAudio
OutputDir=output
OutputBaseFilename=Basscally-9.1-Setup-v{#Version}-x64
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
LicenseFile=..\LICENSE
InfoBeforeFile=InstallerInfo.txt
VersionInfoVersion=0.1.0.0
VersionInfoCompany=Basscally
VersionInfoDescription=Basscally 9.1 headphone monitoring installer

[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked

[Files]
Source: "dist\Basscally\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "staging\driver\*"; DestDir: "{app}\VB-CABLE"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "staging\ThirdPartyLicenses\*"; DestDir: "{app}\ThirdPartyLicenses"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "InstallerInfo.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Basscally 9.1"; Filename: "{app}\Basscally.exe"; WorkingDir: "{app}"
Name: "{group}\Install VB-CABLE driver"; Filename: "{app}\VB-CABLE\VBCABLE_Setup_x64.exe"; WorkingDir: "{app}\VB-CABLE"
Name: "{group}\Restore normal Windows audio"; Filename: "{app}\Basscally.exe"; Parameters: "--restore-audio"
Name: "{group}\Restore original cable formats"; Filename: "{app}\Basscally.exe"; Parameters: "--restore-format"
Name: "{group}\Project documentation"; Filename: "{#ProjectURL}"
Name: "{group}\Uninstall Basscally 9.1"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Basscally 9.1"; Filename: "{app}\Basscally.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\VB-CABLE\VBCABLE_Setup_x64.exe"; WorkingDir: "{app}\VB-CABLE"; Verb: "runas"; Description: "Install VB-Audio VB-CABLE (if required)"; Flags: shellexec waituntilterminated skipifsilent; Check: DriverNeeded; BeforeInstall: MarkDriverInstall
Filename: "{app}\Basscally.exe"; Description: "Launch Basscally 9.1"; Flags: nowait postinstall skipifsilent; Check: CanLaunch

[Code]
var
  DriverChecked: Boolean;
  DriverMissing: Boolean;
  DriverInstallAttempted: Boolean;

function DriverNeeded(): Boolean;
var
  ExitCode: Integer;
begin
  if not DriverChecked then begin
    DriverMissing := True;
    if Exec(ExpandConstant('{app}\Basscally.exe'), '--check-driver', '', SW_HIDE,
        ewWaitUntilTerminated, ExitCode) then
      DriverMissing := ExitCode <> 0;
    DriverChecked := True;
  end;
  Result := DriverMissing;
end;

procedure MarkDriverInstall();
begin
  DriverInstallAttempted := True;
end;

function CanLaunch(): Boolean;
begin
  Result := not DriverInstallAttempted and not DriverNeeded();
end;

function NeedRestart(): Boolean;
begin
  Result := DriverInstallAttempted;
end;

#define AppName "BeatNeat"
; AppVersion is supplied by scripts/build_windows.py from pyproject.toml.
#define AppPublisher "DanTheRealMan"
#define AppExeName "BeatNeat Desktop.exe"
#define AppUserModelID "DanTheRealMan.MP3Cleaner"
#ifndef BundleRoot
  #define BundleRoot "..\..\dist\windows-app\BeatNeat"
#endif

[Setup]
AppId={{5F0549C5-7E3A-4E79-9D79-9A862553A4E7}
AppName={#AppName}
AppVersion={#AppVersion}
VersionInfoVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL=https://github.com/DanTheRealMan/beatneat
AppSupportURL=https://github.com/DanTheRealMan/beatneat/issues
AppUpdatesURL=https://github.com/DanTheRealMan/beatneat/releases
DefaultDirName={code:PreferredProgramDirectory}
DefaultGroupName=BeatNeat
UsePreviousAppDir=no
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\..\dist\windows-installer
OutputBaseFilename=beatneat-{#AppVersion}-setup
Compression=lzma2/max
; Keep the two launchers in one dictionary so the shared Python archive compresses once.
LZMADictionarySize=65536
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile=..\..\LICENSE.md
InfoBeforeFile=..\..\THIRD_PARTY_NOTICES.md
UninstallDisplayIcon={app}\{#AppExeName}
SetupIconFile=..\..\src\beatneat\assets\beatneat.ico
ChangesAssociations=no
DisableProgramGroupPage=yes
SetupMutex=BeatNeat.Setup.DanTheRealMan
RestartApplications=no
; Cancelling while files are copied over an earlier version would leave parts of both. Every page
; before that can still be cancelled.
AllowCancelDuringInstall=no

[InstallDelete]
; [Files] leaves a file alone that this version doesn't have. An older setup run over a newer
; BeatNeat would keep the newer database steps, and the older program would open, or even upgrade,
; a library that it doesn't know. The next section brings this version's steps back.
Type: files; Name: "{app}\_internal\beatneat\db\migrations\versions\*.py"

[Files]
Source: "brand-upgrade.ps1"; Flags: dontcopy
Source: "{#BundleRoot}\{#AppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#BundleRoot}\beatneat.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#BundleRoot}\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\BeatNeat"; Filename: "{app}\{#AppExeName}"; AppUserModelID: "{#AppUserModelID}"; Check: CreateStartMenuShortcut
Name: "{autodesktop}\BeatNeat"; Filename: "{app}\{#AppExeName}"; AppUserModelID: "{#AppUserModelID}"; Tasks: desktopicon; Check: CreateDesktopShortcut

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Launch BeatNeat"; Flags: nowait postinstall skipifsilent; Check: ReadyToLaunch

[UninstallDelete]
; A verified previous-program record is removed at uninstall time in CurUninstallStepChanged.

[UninstallRun]
; Remove plugin sandbox: every plugin AppContainer profile the app made for this user and the
; plugin-host runtime folder (application/plugin_sandbox_cleanup.py). Nothing else is touched.
; It never holds up or fails the uninstall: the command always exits 0 and gives up after 30 s,
; Inno ignores an [UninstallRun] exit code, and logoutput keeps what it printed in the log.
Filename: "{app}\beatneat.exe"; Parameters: "plugin sandbox remove --uninstall"; Flags: runhidden waituntilterminated logoutput skipifdoesntexist; RunOnceId: "RemovePluginSandbox"

[Code]
const
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{5F0549C5-7E3A-4E79-9D79-9A862553A4E7}_is1';

var
  BrandScriptReady, BrandPrepared, BrandComplete, HasProgramRecord: Boolean;
  RecoveryDigest, RepairDigest, RetireDigest, PreviousDirectory, KeptProgram: String;
  UpgradeMemo: TNewMemo;
  ServerPage, SignInPage: TInputOptionWizardPage;
  FreshInteractive, RestoringRegistration: Boolean;

{ During registration repair leave existing shortcuts intact, even if somebody
  edits one during copying. Publish checks the commands again before launch. }
function CreateStartMenuShortcut: Boolean;
begin
  Result := not RestoringRegistration;
end;

function CreateDesktopShortcut: Boolean;
begin
  Result := not RestoringRegistration or
    not FileExists(ExpandConstant('{autodesktop}\BeatNeat.lnk'));
end;

procedure InitializeWizard;
begin
  FreshInteractive := not WizardSilent and
    not RegValueExists(HKA, UninstallKey, 'InstallLocation');
  ServerPage := CreateInputOptionPage(wpSelectTasks, 'Connect other apps',
    'You can change this later in Settings.',
    'Choose whether to use the local server with this Windows account.', False, False);
  ServerPage.Add('Use BeatNeat with AI apps, scripts or the browser Review.' + #13#10 +
    'It then runs a small server in the background.');
  ServerPage.Values[0] := False;
  SignInPage := CreateInputOptionPage(ServerPage.ID, 'When you sign in',
    'Choose what starts with your Windows account.',
    'The icon can show status even when the server is off.', False, False);
  SignInPage.Add('Show the icon when I sign in');
  SignInPage.Add('Start the server when I sign in');
  SignInPage.Values[0] := True;
  SignInPage.Values[1] := False;
end;

procedure SavePersonalChoices;
var
  Mode: String;
  ResultCode: Integer;
begin
  if not FreshInteractive or not ServerPage.Values[0] or (PreviousDirectory <> '') then
    exit;
  if SignInPage.Values[0] then
  begin
    if SignInPage.Values[1] then Mode := 'both' else Mode := 'icon';
  end
  else if SignInPage.Values[1] then Mode := 'server' else Mode := 'manual';
  { ExecAsOriginalUser is the [Run] runasoriginaluser equivalent with an exit code.
    If no original account is available, the app refuses the elevated fallback. }
  if not ExecAsOriginalUser(ExpandConstant('{app}\{#AppExeName}'),
      '--native-status-sign-in setup ' + Mode, '', SW_HIDE, ewWaitUntilTerminated,
      ResultCode) or (ResultCode <> 0) then
    SuppressibleMsgBox('Setup could not save your sign-in choices. Open BeatNeat as ' +
      'yourself and choose Settings > Updates and diagnostics > Diagnostics and maintenance.',
      mbInformation, MB_OK, IDOK);
end;

function InitializeUninstall: Boolean;
var
  ResultCode: Integer;
  Output: TExecOutput;
  Problem: String;
  Checked: Boolean;
begin
  Result := False;
  if IsAdminInstallMode and not UninstallSilent then
    SuppressibleMsgBox('Each person can turn off the two sign-in choices in Settings ' +
      'before uninstalling BeatNeat.', mbInformation, MB_OK, IDOK);
  Checked := False;
  Problem := 'Setup cannot verify that the program folder is separate from your data. ' +
    'Close BeatNeat and its servers, then try again.';
  if ExecAndCaptureOutput(ExpandConstant('{app}\beatneat.exe'), '--native-uninstall-check',
      '', SW_HIDE, ewWaitUntilTerminated, ResultCode, Output) then
  begin
    if GetArrayLength(Output.StdOut) > 0 then
      Checked := Output.StdOut[0] = 'uninstall-check-started';
    Result := Checked and (ResultCode = 0);
    if Result and (GetArrayLength(Output.StdOut) > 0) then
      HasProgramRecord := Output.StdOut[GetArrayLength(Output.StdOut) - 1] = 'verified-previous';
    if GetArrayLength(Output.StdErr) > 0 then
      Problem := Output.StdErr[0];
  end;
  if not Checked then
  begin
    Result := not UninstallSilent and
      (SuppressibleMsgBox('The program could not start to check your data folders. ' +
        'Run setup again to repair BeatNeat, or remove only the files installed by setup. ' +
        'Close BeatNeat and its servers first. Remove those program files now?',
        mbConfirmation, MB_YESNO or MB_DEFBUTTON2, IDNO) = IDYES);
  end
  else if not Result then
    SuppressibleMsgBox(Problem, mbError, MB_OK, IDOK);
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
var
  ResultCode: Integer;
begin
  { Offer removal only after the person has confirmed this interactive uninstall. }
  if (Step = usUninstall) and not IsAdminInstallMode then
  begin
    CreateMutex('BeatNeat.Setup.DanTheRealMan');
    { Exit 3 means the elevated helper found no personal sign-in entry to remove. }
    if not Exec(ExpandConstant('{app}\{#AppExeName}'), '--native-status-sign-in remove',
        '', SW_HIDE, ewWaitUntilTerminated, ResultCode) or ((ResultCode <> 0) and (ResultCode <> 3)) then
      SuppressibleMsgBox('Your sign-in entry could not be verified and was kept.',
        mbInformation, MB_OK, IDOK);
  end;
  if (Step = usUninstall) and HasProgramRecord and not UninstallSilent then
    if not Exec(ExpandConstant('{app}\beatneat.exe'), '--native-uninstall-check --offer-kept',
        '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
      SuppressibleMsgBox('The previous program could not be checked. It was kept.',
        mbInformation, MB_OK, IDOK);
  if (Step = usPostUninstall) and HasProgramRecord then
    DeleteFile(ExpandConstant('{app}\.beatneat-previous.json'));
end;

function PreferredProgramDirectory(Param: String): String;
var
  Previous: String;
begin
  Result := ExpandConstant('{localappdata}\Programs\BeatNeat');
  if RegQueryStringValue(HKA, UninstallKey, 'InstallLocation', Previous) and
      FileExists(AddBackslash(Previous) + '{#AppExeName}') then
    Result := Previous;
end;

function BrandStep(Phase, Destination: String): String;
var
  Arguments, Scope, StateDirectory, PowerShell, Line: String;
  I: Integer;
  ResultCode: Integer;
  Output: TExecOutput;
begin
  if not BrandScriptReady then
  begin
    ExtractTemporaryFile('brand-upgrade.ps1');
    BrandScriptReady := True;
  end;
  if IsAdminInstallMode then
  begin
    Scope := 'Machine';
    StateDirectory := ExpandConstant('{commonappdata}\BeatNeat Setup');
  end
  else
  begin
    Scope := 'User';
    StateDirectory := ExpandConstant('{localappdata}\BeatNeat Setup');
  end;
  Arguments := '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File ' +
    AddQuotes(ExpandConstant('{tmp}\brand-upgrade.ps1')) +
    ' -Phase ' + Phase + ' -Scope ' + Scope +
    ' -StateDirectory ' + AddQuotes(StateDirectory) +
    ' -Programs ' + AddQuotes(ExpandConstant('{autoprograms}')) +
    ' -Desktop ' + AddQuotes(ExpandConstant('{autodesktop}')) +
    ' -Startup ' + AddQuotes(ExpandConstant('{autostartup}')) +
    ' -Pins ' + AddQuotes(ExpandConstant('{userappdata}\Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar'));
  if Phase = 'StartAfresh' then
    Arguments := Arguments + ' -ReceiptDigest ' + RecoveryDigest;
  if (Phase = 'Commit') and (RetireDigest <> '') then
    Arguments := Arguments + ' -RetireDigest ' + RetireDigest;
  if (Phase = 'Commit') and (RepairDigest <> '') then
    Arguments := Arguments + ' -RepairDigest ' + RepairDigest;
  if (Phase = 'Publish') and RestoringRegistration then
    Arguments := Arguments + ' -RestoreRegistration';
  if (Phase = 'Prepare') or ((Phase = 'Publish') and RestoringRegistration) then
    if not WizardIsTaskSelected('desktopicon') then
      Arguments := Arguments + ' -SkipDesktop';
  if Destination <> '' then
    Arguments := Arguments + ' -Destination ' + AddQuotes(RemoveBackslashUnlessRoot(Destination));
  PowerShell := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
  Result := '';
  if not ExecAndCaptureOutput(PowerShell, Arguments, '', SW_HIDE, ewWaitUntilTerminated,
      ResultCode, Output) then
    Result := 'Setup could not start the program handoff.'
  else if ResultCode <> 0 then
  begin
    Result := 'Setup could not finish the program handoff.';
    if (Phase = 'Recover') and (GetArrayLength(Output.StdOut) > 0) then
      RecoveryDigest := Output.StdOut[GetArrayLength(Output.StdOut) - 1];
    if GetArrayLength(Output.StdErr) > 0 then
      if Trim(Output.StdErr[0]) <> '' then
        Result := Output.StdErr[0];
  end
  else if (Phase = 'Prepare') and (GetArrayLength(Output.StdOut) > 0) then
  begin
    for I := 0 to GetArrayLength(Output.StdOut) - 1 do
    begin
      Line := Output.StdOut[I];
      if Line = 'restore-registration' then RestoringRegistration := True
      else if (Length(Line) = 71) and (Copy(Line, 1, 7) = 'retire-') then
        RetireDigest := Copy(Line, 8, 64)
      else if Length(Line) = 64 then RepairDigest := Line
      else Result := 'Setup could not verify the previous program.';
    end;
    if RestoringRegistration then FreshInteractive := False;
  end
  else if (Phase = 'Commit') and (GetArrayLength(Output.StdOut) > 0) then
    KeptProgram := PreviousDirectory + '.previous-' +
      Output.StdOut[GetArrayLength(Output.StdOut) - 1] + '\MP3 Cleaner.exe';
end;

function InitializeSetup: Boolean;
var
  Problem: String;
begin
  Problem := BrandStep('Recover', '');
  if (Problem <> '') and (Length(RecoveryDigest) = 64) then
  begin
    Result := False;
    if SuppressibleMsgBox(Problem + #13#10#13#10 + 'Start afresh?' + #13#10 +
        'Setup will keep the old receipt beside the new one. Check your program folder ' +
        'and sign-in shortcuts before continuing.', mbConfirmation,
        MB_YESNO or MB_DEFBUTTON2, IDNO) <> IDYES then
      exit;
    Problem := BrandStep('StartAfresh', '');
  end;
  Result := Problem = '';
  if not Result then
    SuppressibleMsgBox(Problem, mbError, MB_OK, IDOK);
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo,
  MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
begin
  Result := 'Setup removes its old mp3-cleaner.exe command. In the new installation folder, ' +
    'use beatneat.exe with the same arguments.' + NewLine + NewLine + MemoDirInfo;
  if MemoGroupInfo <> '' then Result := Result + NewLine + NewLine + MemoGroupInfo;
  if MemoTasksInfo <> '' then Result := Result + NewLine + NewLine + MemoTasksInfo;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  RecoveryProblem: String;
begin
  if RegQueryStringValue(HKA, UninstallKey, 'InstallLocation', PreviousDirectory) then
    PreviousDirectory := RemoveBackslashUnlessRoot(PreviousDirectory);
  RepairDigest := '';
  RetireDigest := '';
  RestoringRegistration := False;
  Result := BrandStep('Prepare', WizardDirValue);
  BrandPrepared := Result = '';
  if Result <> '' then
  begin
    RecoveryProblem := BrandStep('Recover', '');
    if RecoveryProblem <> '' then
      Result := Result + #13#10 + RecoveryProblem;
  end;
end;

procedure CurStepChanged(Step: TSetupStep);
var
  Problem, RecoveryProblem: String;
begin
  if Step = ssPostInstall then
  begin
    { Inno has written the registration by now. An exception here only displays
      a warning, so guard the success page, launch and return code separately. }
    Problem := BrandStep('Publish', ExpandConstant('{app}'));
    if Problem = '' then
      Problem := BrandStep('Commit', ExpandConstant('{app}'));
    BrandComplete := Problem = '';
    if BrandComplete then SavePersonalChoices;
    if not BrandComplete then
    begin
      { Put the old installation back before anyone can launch the new one.
        Recover checks the same receipt as a restart after an interrupted copy. }
      RecoveryProblem := BrandStep('Recover', '');
      BrandPrepared := False;
      if RecoveryProblem <> '' then
        Problem := Problem + #13#10#13#10 + 'Setup could not finish recovery. ' +
          RecoveryProblem;
      SuppressibleMsgBox('BeatNeat setup did not finish.' + #13#10#13#10 +
        Problem + #13#10#13#10 + 'Run setup again to retry.', mbError, MB_OK, IDOK);
    end;
  end;
end;

function ReadyToLaunch: Boolean;
begin
  Result := BrandComplete;
end;

function FirstInstall: Boolean;
begin
  { A missing Installed apps entry can belong to an existing installation. }
  Result := FreshInteractive and not FileExists(AddBackslash(WizardDirValue) + '{#AppExeName}');
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PageID = wpFinished) and not BrandComplete;
  if PageID = ServerPage.ID then Result := not FirstInstall;
  if PageID = SignInPage.ID then Result := not FirstInstall or not ServerPage.Values[0];
end;

function GetCustomSetupExitCode: Integer;
begin
  if BrandComplete then Result := 0 else Result := 20;
end;

procedure CurPageChanged(PageID: Integer);
var
  Bottom: Integer;
begin
  if (PageID = wpFinished) and FreshInteractive and
      ServerPage.Values[0] and SignInPage.Values[0] and (KeptProgram = '') then
    WizardForm.FinishedLabel.Caption := 'BeatNeat is installed.' + #13#10#13#10 +
      'Click the taskbar arrow and drag the BeatNeat icon next to the clock.';
  if (PageID <> wpFinished) or (KeptProgram = '') or (UpgradeMemo <> nil) then
    exit;
  { Keep the exact paths selectable and scrollable, even at high display scaling. }
  Bottom := WizardForm.RunList.Top + WizardForm.RunList.Height;
  WizardForm.RunList.Height := ScaleY(36);
  WizardForm.RunList.Top := Bottom - WizardForm.RunList.Height;
  WizardForm.FinishedLabel.Visible := False;
  UpgradeMemo := TNewMemo.Create(WizardForm);
  UpgradeMemo.Parent := WizardForm.FinishedLabel.Parent;
  UpgradeMemo.SetBounds(WizardForm.FinishedLabel.Left, WizardForm.FinishedLabel.Top,
    WizardForm.FinishedLabel.Width, WizardForm.RunList.Top - WizardForm.FinishedLabel.Top - ScaleY(6));
  UpgradeMemo.ReadOnly := True;
  UpgradeMemo.ScrollBars := ssVertical;
  UpgradeMemo.Text := 'Update personal shortcuts, Task Scheduler and MCP entries that use' + #13#10 +
    PreviousDirectory + '\MP3 Cleaner.exe' + #13#10#13#10 +
    'Use this for desktop shortcuts and a background server in Task Scheduler' + #13#10 +
    ExpandConstant('{app}\{#AppExeName}') + #13#10 +
    'Use this for commands and MCP, keeping the same arguments' + #13#10 +
    ExpandConstant('{app}\beatneat.exe') + #13#10#13#10 +
    'To go back, close BeatNeat and its servers. If the database changed version, restore ' +
    'a compatible backup first. Then open' + #13#10 + KeptProgram;
end;

procedure DeinitializeSetup;
var
  Problem: String;
begin
  if BrandPrepared then
  begin
    Problem := BrandStep('Recover', '');
    if Problem <> '' then
      SuppressibleMsgBox(Problem, mbError, MB_OK, IDOK);
  end;
end;

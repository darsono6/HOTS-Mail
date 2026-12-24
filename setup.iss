
#define MyAppName "HOTS Mail"
#ifndef MyAppVersion
#define MyAppVersion "1.1"
#endif
#define MyAppPublisher "Darsono"
#define MyAppExeName "HOTS Mail.exe"
#expr EmitLanguagesSection

[Setup]
AppId={{460E3268-2B3B-489D-A9C5-C088E74A7727}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
VersionInfoVersion={#MyAppVersion}.0.0
VersionInfoTextVersion={#MyAppVersion}
VersionInfoProductVersion={#MyAppVersion}
VersionInfoProductName={#MyAppName}
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription={#MyAppName} Setup
DefaultDirName={autopf}\{#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExeName}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
LicenseFile=LICENSE.txt
OutputDir=Output
OutputBaseFilename=HOTS_Mail_setup
SetupIconFile=icon.ico
SolidCompression=yes
WizardStyle=modern dynamic
; The program needs no administrator rights: by default it installs for the current user
; ({autopf} then points to %LOCALAPPDATA%\Programs); the wizard still offers an all-users install.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
; Must match the mutex held by hots_mail_launcher.pyw.
AppMutex=Local\HOTS_Mail_SingleInstance_Mutex

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "dist\hots_mail_launcher.dist\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "README.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "LICENSE.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "THIRD-PARTY-NOTICES.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; {app} holds no user data (settings, accounts and the mail cache live in %APPDATA%\HOTS Mail).
; Only a folder named like the program is removed (see IsOwnFolderName).
Type: filesandordirs; Name: "{app}"; Check: IsOwnFolderName

[Code]

var
  RemoveUserData: Boolean;

// The install folder is wiped on update and on uninstall, so it must always be a folder
// dedicated to this program. Whatever location the user picks, the program is installed in
// a subfolder named "{#MyAppName}" (D:\Apps -> D:\Apps\{#MyAppName}), so these steps can
// never touch C:\Windows, C:\Program Files, a drive root, etc.
function IsOwnFolderName(): Boolean;
begin
  Result := CompareText(ExtractFileName(RemoveBackslash(ExpandConstant('{app}'))), '{#MyAppName}') = 0;
end;

// Stricter check for the install-time wipe: the folder must also contain our own program file.
function IsOwnInstallFolder(): Boolean;
var
  Dir: String;
begin
  Dir := RemoveBackslash(ExpandConstant('{app}'));
  Result := IsOwnFolderName() and
            FileExists(Dir + '\{#MyAppExeName}');
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
  begin
    // User data lives outside {app}, so wiping a previous install is safe (removes stale files on update).
    if IsOwnInstallFolder() then
      DelTree(ExpandConstant('{app}'), True, True, True);
  end;
end;

function GetAppLanguage(): String;
var
  SettingsPath: String;
  Lines: TArrayOfString;
  I, P1, P2: Integer;
  Line, Lang: String;
begin
  Result := 'en';
  SettingsPath := ExpandConstant('{userappdata}') + '\HOTS Mail\settings.json';
  if not FileExists(SettingsPath) then
    Exit;
  if not LoadStringsFromFile(SettingsPath, Lines) then
    Exit;

  for I := 0 to GetArrayLength(Lines) - 1 do
  begin
    Line := Lines[I];
    if Pos('"language"', Line) > 0 then
    begin
      P1 := Pos(':', Line);
      if P1 = 0 then
        Continue;
      Line := Copy(Line, P1 + 1, Length(Line) - P1);
      P1 := Pos('"', Line);
      if P1 = 0 then
        Continue;
      Line := Copy(Line, P1 + 1, Length(Line) - P1);
      P2 := Pos('"', Line);
      if P2 = 0 then
        Continue;
      Lang := Copy(Line, 1, P2 - 1);

      if (Lang = 'pl') or (Lang = 'fr') or (Lang = 'de') or (Lang = 'es') or (Lang = 'en') then
        Result := Lang;
      Exit;
    end;
  end;
end;

function GetRemoveDataText(): String;
var
  Lang: String;
begin
  Lang := GetAppLanguage();

  if Lang = 'pl' then
    Result :=
      'Czy usunąć też z tego komputera ustawienia, zapisane konta i hasła oraz lokalną ' +
      'pamięć podręczną poczty? Poczta przechowywana na serwerach nie zostanie naruszona.'
  else if Lang = 'fr' then
    Result :=
      'Supprimer également de cet ordinateur vos paramètres, comptes et mots de passe ' +
      'enregistrés, ainsi que le cache local du courrier ? Le courrier stocké sur les ' +
      'serveurs n''est pas affecté.'
  else if Lang = 'de' then
    Result :=
      'Auch Ihre Einstellungen, gespeicherten Konten und Passwörter sowie den lokalen ' +
      'E-Mail-Cache von diesem Computer entfernen? E-Mails auf den Servern sind davon ' +
      'nicht betroffen.'
  else if Lang = 'es' then
    Result :=
      '¿Eliminar también de este equipo tu configuración, las cuentas y contraseñas ' +
      'guardadas y la caché local del correo? El correo almacenado en los servidores ' +
      'no se ve afectado.'
  else
    Result :=
      'Also remove your settings, saved accounts and passwords, and the local mail cache ' +
      'from this computer? Mail stored on the servers is not affected.';
end;

function IsUnderProgramFiles(Dir: String): Boolean;
begin
  Dir := Lowercase(RemoveBackslash(Dir)) + '\';
  Result := (Pos(Lowercase(RemoveBackslash(ExpandConstant('{commonpf32}'))) + '\', Dir) = 1) or
            (Pos(Lowercase(RemoveBackslash(ExpandConstant('{commonpf64}'))) + '\', Dir) = 1);
end;

function GetInstallerLanguage(): String;
var
  Name: String;
begin
  Name := Lowercase(ActiveLanguage());
  if Name = 'polish' then
    Result := 'pl'
  else if Name = 'french' then
    Result := 'fr'
  else if Name = 'german' then
    Result := 'de'
  else if Name = 'spanish' then
    Result := 'es'
  else
    Result := 'en';
end;

function GetProgramFilesText(): String;
var
  Lang: String;
begin
  Lang := GetInstallerLanguage();

  if Lang = 'pl' then
    Result :=
      'Do folderu Program Files może zapisywać tylko administrator, więc nie można w nim ' +
      'zainstalować programu tylko dla bieżącego użytkownika. Wybierz inny folder albo ' +
      'uruchom instalator ponownie i wybierz instalację dla wszystkich użytkowników.'
  else if Lang = 'fr' then
    Result :=
      'Seul un administrateur peut écrire dans Program Files : il ne peut donc pas servir à ' +
      'une installation pour l''utilisateur actuel. Choisissez un autre dossier ou relancez ' +
      'l''installateur et choisissez l''installation pour tous les utilisateurs.'
  else if Lang = 'de' then
    Result :=
      'In Program Files darf nur ein Administrator schreiben, daher ist dieser Ordner für ' +
      'eine Installation nur für den aktuellen Benutzer nicht geeignet. Wählen Sie einen ' +
      'anderen Ordner oder starten Sie das Installationsprogramm erneut und wählen Sie ' +
      'die Installation für alle Benutzer.'
  else if Lang = 'es' then
    Result :=
      'Solo un administrador puede escribir en Program Files, por lo que no sirve para una ' +
      'instalación solo para el usuario actual. Elige otra carpeta o vuelve a ejecutar el ' +
      'instalador y elige la instalación para todos los usuarios.'
  else
    Result :=
      'Only an administrator can write to Program Files, so it cannot be used for an ' +
      'installation for the current user only. Choose another folder, or run the installer ' +
      'again and choose the installation for all users.';
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Dir: String;
begin
  Result := True;
  if CurPageID = wpSelectDir then
  begin
    Dir := RemoveBackslash(WizardDirValue);
    if (not IsAdminInstallMode) and IsUnderProgramFiles(Dir) then
    begin
      MsgBox(GetProgramFilesText(), mbError, MB_OK);
      Result := False;
      Exit;
    end;
    if CompareText(ExtractFileName(Dir), '{#MyAppName}') <> 0 then
      WizardForm.DirEdit.Text := Dir + '\{#MyAppName}';
  end;
end;

// The data question is asked up front; the standard confirmation that follows is where the uninstall can still
// be cancelled. The data removal itself runs just before the files are deleted
// (the program is still there): "HOTS Mail.exe --remove-data" deletes the saved passwords of all
// accounts, the %APPDATA%\HOTS Mail folder and the program's registry key.
function InitializeUninstall(): Boolean;
begin
  Result := True;
  RemoveUserData := False;

  if not UninstallSilent then
    RemoveUserData := MsgBox(GetRemoveDataText(), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
end;

// The mailto: handler registration and the autostart entry point at the program file, so they are
// removed on every uninstall, whatever the answer about user data was.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  ResultCode: Integer;
  EmlDefault: String;
begin
  if CurUninstallStep = usUninstall then
  begin
    RegDeleteKeyIncludingSubkeys(HKCU, 'Software\Classes\HOTSMail.Url');
    RegDeleteKeyIncludingSubkeys(HKCU, 'Software\Classes\HOTSMail.Eml');
    RegDeleteValue(HKCU, 'Software\Classes\.eml\OpenWithProgids', 'HOTSMail.Eml');
    if RegQueryStringValue(HKCU, 'Software\Classes\.eml', '', EmlDefault) and (EmlDefault = 'HOTSMail.Eml') then
      RegDeleteValue(HKCU, 'Software\Classes\.eml', '');
    RegDeleteKeyIncludingSubkeys(HKCU, 'Software\HOTS Mail\Capabilities');
    RegDeleteValue(HKCU, 'Software\RegisteredApplications', '{#MyAppName}');
    RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', '{#MyAppName}');
    if RemoveUserData then
      Exec(ExpandConstant('{app}\{#MyAppExeName}'), '--remove-data', '', SW_HIDE,
           ewWaitUntilTerminated, ResultCode);
  end;
end;

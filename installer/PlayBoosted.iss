; Скрипт установщика PlayBoosted для Inno Setup 6 (https://jrsoftware.org/isinfo.php)
; Собирается командой build_installer.bat

#define AppName "PlayBoosted"
#define AppVersion "1.1.0"
#define AppExe "PlayBoosted.exe"

[Setup]
; Постоянный идентификатор приложения: по нему установщик понимает, что это обновление, а не вторая копия
AppId={{A8D91872-C678-4921-AE72-06F04D85E84F}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=PlayBoosted
; Куда ставить: пользователь может выбрать папку на отдельной странице
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; Ставим в Program Files: там файлы программы не может подменить обычная программа, поэтому запуск с правами
; администратора (нужен для разгона) без вопросов безопасен. Разрешение Windows спрашивается при установке.
PrivilegesRequired=admin
UsedUserAreasWarning=no
; прошлые версии стояли в папке пользователя: её путь не повторяем
UsePreviousAppDir=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=Output
OutputBaseFilename=PlayBoosted-Setup
SetupIconFile=..\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; Заметьте: на странице выбора папки доступна кнопка «Обзор»

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "autostart"; Description: "Запускать PlayBoosted вместе с Windows (свернутым в трей)"
Name: "desktopicon"; Description: "Создать значок на рабочем столе"; Flags: unchecked

[Files]
Source: "..\dist\PlayBoosted\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "installscript.vdf"

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Удалить {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
; задача прошлой версии могла запускать с правами файл из папки пользователя: убираем её сразу
Filename: "{app}\{#AppExe}"; Parameters: "--drop-admin-task"; Flags: runhidden waituntilterminated
; автозапуск включает сама программа, от имени человека, который ставит (та же запись, что галочка в Настройках)
Filename: "{app}\{#AppExe}"; Parameters: "--autostart-on"; Flags: runhidden waituntilterminated runasoriginaluser; Tasks: autostart
Filename: "{app}\{#AppExe}"; Description: "Запустить PlayBoosted"; Flags: nowait postinstall skipifsilent

[UninstallRun]
; При удалении: закрыть программу, убрать автозапуск и задачу планировщика (если включали «Автоперезапуск»)
Filename: "{app}\{#AppExe}"; Parameters: "--quit"; Flags: runhidden waituntilterminated; RunOnceId: "QuitApp"
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM {#AppExe}"; Flags: runhidden; RunOnceId: "KillApp"
Filename: "{app}\{#AppExe}"; Parameters: "--cleanup"; Flags: runhidden waituntilterminated; RunOnceId: "Cleanup"
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /TN PlayBoostedWatchdog /F"; Flags: runhidden; RunOnceId: "DelTask"
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /TN PlayBoostedAdmin /F"; Flags: runhidden; RunOnceId: "DelAdminTask"
Filename: "{sys}\reg.exe"; Parameters: "delete ""HKCU\Software\Microsoft\Windows\CurrentVersion\Run"" /v PlayBoosted /f"; Flags: runhidden; RunOnceId: "DelRun"

[Code]
const
  OldKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{A8D91872-C678-4921-AE72-06F04D85E84F}_is1';

// Прошлые версии ставились в папку пользователя. Удаляем такую копию её же удалением, без прав администратора:
// файл лежит в общей папке, с правами его запускать нельзя. Настройки и список игр остаются.
procedure RemoveOldUserCopy;
var
  cmd: String;
  rc, i: Integer;
begin
  if not RegQueryStringValue(HKCU, OldKey, 'UninstallString', cmd) then
    exit;
  cmd := RemoveQuotes(cmd);
  if not FileExists(cmd) then
    exit;
  if ExecAsOriginalUser(cmd, '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART', '', SW_HIDE, ewWaitUntilTerminated, rc) then
    for i := 1 to 60 do
    begin
      if not RegKeyExists(HKCU, OldKey) then
        break;
      Sleep(500);
    end;
end;

// Перед установкой или обновлением закрываем запущенную программу, иначе файл занят. Сначала просим выйти саму:
// она снимет разгон, вернёт кулер и питание. Силой закрываем, только если не послушалась (или версия старая)
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  rc: Integer;
begin
  if FileExists(ExpandConstant('{app}\{#AppExe}')) then
    Exec(ExpandConstant('{app}\{#AppExe}'), '--quit', '', SW_HIDE, ewWaitUntilTerminated, rc);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM {#AppExe}', '', SW_HIDE, ewWaitUntilTerminated, rc);
  RemoveOldUserCopy;
  Result := '';
end;

// После удаления спрашиваем, стирать ли настройки и список игр
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
  begin
    if not UninstallSilent then
      if MsgBox('Удалить также настройки и список игр PlayBoosted?' + #13#10 +
                'Если планируете поставить программу снова, лучше оставить.',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      begin
        DelTree(ExpandConstant('{userappdata}\PlayBoosted'), True, True, True);
        DelTree(ExpandConstant('{userappdata}\GameBoost'), True, True, True);
      end;
  end;
end;

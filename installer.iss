; Compiled from a temporary folder containing the public build only.
[Setup]
AppId={{086E5551-07AB-4487-B713-325DE2F82FA0}
AppName=OBS Stream Presets
AppVersion=1.0.0
AppPublisher=OBS Stream Presets
DefaultDirName={localappdata}\Programs\OBS Stream Presets
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.19041
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableWelcomePage=no
WizardStyle=modern
SetupIconFile=presets.ico
UninstallDisplayIcon={app}\StreamPresets.exe
OutputBaseFilename=OBS-Stream-Presets-Setup
Compression=lzma2
SolidCompression=yes
AppMutex=Local\OBSStreamPresetsGamePicker
CloseApplications=no
RestartApplications=no
UninstallDisplayName=OBS Stream Presets
VersionInfoCompany=OBS Stream Presets
VersionInfoVersion=1.0.0.0

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Messages]
WelcomeLabel1=Установка OBS Stream Presets
WelcomeLabel2=Программа поможет захватывать игру и настраивать эфир на YouTube, Twitch и Kick.%n%nPython уже входит в установщик. Для захвата понадобится OBS Studio. Мастер первого запуска поможет подключить его и создать отдельную коллекцию сцен.
FinishedLabel=Установка завершена. Откройте OBS Stream Presets и следуйте подсказкам мастера.

[Tasks]
Name: "desktopicon"; Description: "Создать ярлык на рабочем столе"; GroupDescription: "Ярлыки"

[Files]
Source: "dist\StreamPresets\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\OBS Stream Presets"; Filename: "{app}\StreamPresets.exe"; WorkingDir: "{app}"
Name: "{userdesktop}\OBS Stream Presets"; Filename: "{app}\StreamPresets.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\StreamPresets.exe"; Description: "Запустить мастер настройки"; Flags: nowait postinstall skipifsilent

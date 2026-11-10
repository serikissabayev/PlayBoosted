# Заливка в Steam

1. Собрать: `build_exe.bat`. Результат: папка `dist\PlayBoosted` (exe, папка `lib`, тексты лицензий, `installscript.vdf`).
2. В Steamworks: App Admin, SteamPipe, Depots. ContentRoot указывает на `dist\PlayBoosted`.
3. В скрипте депо отметить установочный скрипт:

```
"DepotBuildConfig"
{
	"DepotID" "<ID депо>"
	"ContentRoot" "..\dist\PlayBoosted\"
	"FileMapping" { "LocalPath" "*" "DepotPath" "." "recursive" "1" }
	"InstallScript" "installscript.vdf"
}
```

4. Launch option: `PlayBoosted.exe`, без аргументов, ОС Windows 64-bit.
5. `installscript.vdf` при удалении из Steam запускает `PlayBoosted.exe --cleanup`: снимает автозапуск и задачу
   планировщика, возвращает обычный режим питания и 100% процессора, сбрасывает разгон. Настройки в `%APPDATA%\PlayBoosted` остаются.
6. Установщик Inno (`build_installer.bat`) нужен только для распространения вне Steam.

Проверить перед подачей на ревью: чистая Windows 10 и 11, ноутбук без NVIDIA, запуск из клиента Steam, удаление из Steam
(записи автозапуска должны исчезнуть).

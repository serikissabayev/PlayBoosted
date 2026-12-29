# Заливка в Steam

В архиве `PlayBoosted-<версия>-Steam.zip`: `content` (сама программа) и `scripts\app_build.vdf`.
Архив собирается из `PlayBoosted-Windows-portable.zip` ветки `windows-build`. Установщик Inno в Steam не нужен.

1. Скачать Steamworks SDK. Папки `content` и `scripts` из архива положить в `sdk\tools\ContentBuilder`, с заменой.
2. В `scripts\app_build.vdf` вписать номера вместо `APP_ID` и `DEPOT_ID`.
3. Из папки `ContentBuilder` выполнить:
   `builder\steamcmd.exe +login <логин> +run_app_build ..\scripts\app_build.vdf +quit`
4. В Steamworks: SteamPipe, Builds, поставить сборку в ветку default.
5. Installation, General: launch option `PlayBoosted.exe`, без аргументов, Windows, 64-bit.
6. EULA вставить в раздел Installation, EULA.

При удалении из Steam `installscript.vdf` запускает `PlayBoosted.exe --cleanup`: закрывает программу, снимает
автозапуск, задачу планировщика и разгон, возвращает прежнее питание. Настройки в `%APPDATA%\PlayBoosted` остаются.

Сказать на странице магазина: для разгона и FPS Windows спрашивает права администратора (в Steam при каждом запуске с
разгоном); разгон работает не на всех видеокартах.

Проверить перед подачей: чистые Windows 10 и 11, ноутбук без NVIDIA, запуск, обновление и удаление через клиент Steam.
До подачи заполнить автора и контакт в `legal/EULA.txt` и `legal/PRIVACY.txt`.

# PlayBoosted для Ubuntu / Debian

Проверено на Ubuntu 24.04 (x86_64). Нужен Python 3.10+ только для запуска из исходников; из `.deb` Python не нужен.

## Установка

**Из пакета** (рекомендуется):

    sudo apt install ./PlayBoosted_1.0.0_amd64.deb

Запуск: значок «PlayBoosted» в меню приложений или команда `playboosted`.

**Из исходников:**

    sudo apt install python3 python3-venv python3-pip libxcb-cursor0 libxkbcommon-x11-0 libegl1
    ./run.sh

**Собрать `.deb` самому:** `./build_linux.sh` (нужны python3-venv и dpkg).

## Что работает

| Функция | Linux |
|---|---|
| Определение игр (Steam, Steam Proton, нативные игры, `~/Games`, ручное добавление) | да |
| Режим питания на время игры | да, через `power-profiles-daemon` (`sudo apt install power-profiles-daemon`, в Ubuntu он уже стоит) |
| Лимит процессора (макс. частота) | только от root: пишется в `/sys`; без root пропускается, режим питания всё равно переключается |
| Нагрузка GPU по процессам | NVIDIA (`nvidia-smi pmon`), AMD и Intel (DRM fdinfo, ядро 5.19+) |
| Монитор: температуры, частоты, мощность | NVIDIA через `nvidia-smi`, AMD через sysfs, CPU через hwmon, RAPL, батарея через sysfs |
| Оверлей (частоты, температуры, счётчик электричества) | да, поверх игр без рамки или в окне, на X11/XWayland |
| Оверлей: FPS | нет (PresentMon есть только под Windows), показывается «FPS — (n/a)» |
| Разгон GPU NVIDIA (Low/Medium/High/Critical) | да, нужны права root: программа предложит перезапуск через `pkexec` |
| Разгон GPU AMD | нет |
| Антидребезг мыши | нет (под Windows используется системный хук) |
| Горячая клавиша Ctrl+Shift+0 | X11/XWayland глобально (игры под Wine/Proton обычно в XWayland), иначе только когда окно программы в фокусе |
| Автозапуск и автоперезапуск | `~/.config/autostart/playboosted.desktop`, таймер `systemd --user` |
| Фон окна | градиент (Mica/Acrylic — только Windows 11) |

## Игры под Proton / Wine

Сканер ищет `.exe` в `steamapps/common/*` так же, как в Windows, а запущенную игру программа узнаёт по пути из командной строки процесса Wine. Нативные игры определяются по исполняемым ELF-файлам.

## Wayland

Для оверлея поверх игр и глобальной горячей клавиши программа запускается через XWayland (`QT_QPA_PLATFORM=xcb`, это делает команда `playboosted` и `run.sh`). Если вы запускаете её как-то иначе и оверлей прячется под игрой, задайте эту переменную сами.

## Разгон GPU: безопасность

Разгон меняет частоту видеокарты выше заводской. Возможны вылеты и перегрев, гарантия производителя может не покрывать последствия. Разгон снимается при закрытии программы, при выходе из режима Game и при температуре 87 °C.

Чтобы он заработал, нужен драйвер NVIDIA 555+ (`nvidia-smi` в системе) и права root. Для видеокарт ноутбуков прошивка часто блокирует смещение частоты: тогда в `selftest` будет строка `offset range 0..0`.

## Диагностика

    playboosted --selftest      # или: ./run.sh --selftest

Выводит питание, разгон, монитор GPU и найденные игры. Журнал: `~/.config/PlayBoosted/gameboost.log`.

## Полное удаление

    playboosted --cleanup       # убирает автозапуск, таймер, возвращает питание и разгон
    sudo apt remove playboosted
    rm -r ~/.config/PlayBoosted

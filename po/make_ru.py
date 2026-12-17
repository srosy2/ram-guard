"""Regenerate po/ru.po from po/ram-guard.pot, keeping translations in RU below.

Usage: python3 po/make_ru.py  (then: msgfmt --check -o ... po/ru.po)
"""

import ast
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))

RU = {
    "Memory is running low": "Заканчивается память",
    "Choose apps to close before the system freezes.": "Выберите программы, которые можно закрыть, пока система не зависла.",
    "Show apps": "Показать программы",
    "Later": "Позже",
    "Pause 1 hour": "Пауза на час",
    "Settings": "Настройки",
    "Quit": "Выход",
    "not a number: {value}": "не число: {value}",
    "must be between {low} and {high}": "должно быть от {low} до {high}",
    "Warns when memory runs low and lets you choose which applications to close. "
    "Without options: start the monitor (if needed) and show the list of applications.":
        "Предупреждает о нехватке памяти и даёт выбрать, какие программы закрыть. "
        "Без параметров: запускает монитор (если нужно) и показывает список программ.",
    "actions": "действия",
    "print memory usage and the heaviest applications, close nothing":
        "показать загрузку памяти и самые тяжёлые программы, ничего не закрывая",
    "start the monitor without showing a window (used by autostart)":
        "запустить монитор без окна (так запускает автозапуск)",
    "open the settings window": "открыть окно настроек",
    "start at login and start now; no root needed": "запускать при входе и запустить сейчас; root не нужен",
    "stop the monitor and remove autostart": "остановить монитор и убрать автозапуск",
    "with --uninstall: also delete settings and log": "вместе с --uninstall: удалить ещё настройки и журнал",
    "settings (for this run; add --save to keep them)": "настройки (на этот запуск; добавьте --save, чтобы сохранить)",
    "warn when RAM use is above this, %% (50-99)": "предупреждать, когда RAM занята больше, %% (50-99)",
    "warn when swap use is above this, %% (10-100)": "предупреждать, когда swap занят больше, %% (10-100)",
    "warn when memory pressure (PSI some avg10) is above this, %% (1-100)":
        "предупреждать, когда давление памяти (PSI some avg10) выше, %% (1-100)",
    "how often to check (1-3600)": "как часто проверять, секунды (1-3600)",
    "how long “Later” hides the warning (0-86400)": "на сколько «Позже» скрывает предупреждение, секунды (0-86400)",
    "write the given settings to {path}": "записать указанные настройки в {path}",
    "Memory pressure (PSI some avg10): {value:.1f}%": "Давление памяти (PSI some avg10): {value:.1f}%",
    "Warning: {reasons}": "Предупреждение: {reasons}",
    "Status: OK": "Состояние: норма",
    "Application": "Программа",
    "GTK 3 for Python is missing. Install it: sudo apt install python3-gi gir1.2-gtk-3.0, "
    "and install ram-guard with: pipx install --system-site-packages ram-guard":
        "Нет GTK 3 для Python. Установите: sudo apt install python3-gi gir1.2-gtk-3.0, "
        "а ram-guard ставьте так: pipx install --system-site-packages ram-guard",
    "--purge works only together with --uninstall": "--purge работает только вместе с --uninstall",
    "RAM Guard stopped and removed from autostart.": "RAM Guard остановлен и убран из автозапуска.",
    "Removed: {path}": "Удалено: {path}",
    "To remove the program itself: pipx uninstall ram-guard": "Чтобы удалить саму программу: pipx uninstall ram-guard",
    "Settings saved to {path}": "Настройки сохранены в {path}",
    "The running monitor picked up the new settings.": "Работающий монитор применил новые настройки.",
    "Written: {path}": "Записано: {path}",
    "RAM Guard is already running.": "RAM Guard уже запущен.",
    "No graphical session found; RAM Guard will start at next login.":
        "Графический сеанс не найден; RAM Guard запустится при следующем входе.",
    "RAM Guard started in the background (pid {pid}).": "RAM Guard запущен в фоне (pid {pid}).",
    "Check it with: ram-guard --list": "Проверить: ram-guard --list",
    "RAM Guard is already running; options apply only with --save.":
        "RAM Guard уже запущен; параметры применяются только с --save.",
    "No graphical session (DISPLAY/WAYLAND_DISPLAY is not set).": "Нет графического сеанса (не задан DISPLAY/WAYLAND_DISPLAY).",
    "{value:.1f} GB": "{value:.1f} ГБ",
    "{value:.0f} MB": "{value:.0f} МБ",
    "RAM is {percent:.0f}% full": "RAM занята на {percent:.0f}%",
    "Swap is {percent:.0f}% full": "Swap занят на {percent:.0f}%",
    "System is stalled on memory {percent:.0f}% of the time": "Система ждёт память {percent:.0f}% времени",
    "RAM {percent:.0f}% ({used} of {total})": "RAM {percent:.0f}% ({used} из {total})",
    "swap {percent:.0f}% ({used} of {total})": "swap {percent:.0f}% ({used} из {total})",
    "Processes": "Процессы",
    "Memory": "Память",
    "Refresh": "Обновить",
    "Close selected": "Закрыть выбранные",
    "Memory is OK": "С памятью всё в порядке",
    "Tick the applications you can close.": "Отметьте программы, которые можно закрыть.",
    "List updated.": "Список обновлён.",
    "Nothing selected.": "Ничего не выбрано.",
    "Closing selected applications…": "Закрываю выбранные программы…",
    "Closed: {names}. Freed {size}.": "Закрыто: {names}. Освобождено {size}.",
    "Closed: {names}. Freed {size}. Some processes could not be stopped.":
        "Закрыто: {names}. Освобождено {size}. Часть процессов не удалось завершить.",
    "Could not close: {names}.": "Не удалось закрыть: {names}.",
    "RAM Guard settings": "Настройки RAM Guard",
    "Cancel": "Отмена",
    "Save": "Сохранить",
    "Warn when RAM is above": "Предупреждать, когда RAM занята больше чем на",
    "Also warn when swap is above, %": "Предупреждать и когда swap занят больше, %",
    "Also warn when the system waits for memory more than, % of time":
        "Предупреждать и когда система ждёт память больше, % времени",
    "This kernel does not report memory pressure (PSI).": "Это ядро не сообщает давление памяти (PSI).",
    "Check every, seconds": "Проверять каждые, секунд",
    "“Later” hides the warning for, minutes": "«Позже» скрывает предупреждение на, минут",
    "Language (after restart)": "Язык (после перезапуска)",
    "System": "Как в системе",
    "{percent:.0f}% = {used} of {total}": "{percent:.0f}% = {used} из {total}",
}


def po_quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def read_pot(path: str):
    entries = []
    current = None
    for line in open(path, encoding="utf-8"):
        line = line.rstrip("\n")
        if line.startswith("msgid "):
            current = [line[6:]]
        elif line.startswith('"') and current is not None:
            current.append(line)
        elif line.startswith("msgstr") and current is not None:
            msgid = "".join(ast.literal_eval(part) for part in current)
            if msgid:
                entries.append(msgid)
            current = None
    return entries


def main() -> None:
    msgids = read_pot(os.path.join(HERE, "ram-guard.pot"))
    missing = [m for m in msgids if m not in RU]
    if missing:
        raise SystemExit("untranslated: " + repr(missing))
    out = [
        'msgid ""',
        'msgstr ""',
        '"Project-Id-Version: ram-guard\\n"',
        '"PO-Revision-Date: 2026-12-17 00:00+0000\\n"',
        '"Last-Translator: srosy2\\n"',
        '"Language-Team: Russian\\n"',
        '"Language: ru\\n"',
        '"MIME-Version: 1.0\\n"',
        '"Content-Type: text/plain; charset=UTF-8\\n"',
        '"Content-Transfer-Encoding: 8bit\\n"',
        '"Plural-Forms: nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);\\n"',
        "",
    ]
    for msgid in msgids:
        if re.search(r"%%", msgid):
            out.append("#, python-format")
        out += [f"msgid {po_quote(msgid)}", f"msgstr {po_quote(RU[msgid])}", ""]
    with open(os.path.join(HERE, "ru.po"), "w", encoding="utf-8") as handle:
        handle.write("\n".join(out))


if __name__ == "__main__":
    main()

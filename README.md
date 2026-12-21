# Анонимизатор документов — Нейробаза 2.0

Простое окно для Windows, которое локально маскирует персональные данные в документах. Внутри — открытый движок [docs-masked](https://github.com/kpshinnik/docs_masked). Консоль и установка Python не нужны.

**[Скачать программу для Windows — Anonymizer.exe](https://github.com/konstantin-vysitsky/neurobaza-anonymizer/releases/latest/download/Anonymizer.exe)**  
[Скачать ZIP с инструкцией, исходником и лицензиями — Anonymizer-Prosto.zip](https://github.com/konstantin-vysitsky/neurobaza-anonymizer/releases/latest/download/Anonymizer-Prosto.zip) · [Как пользоваться](<./Как пользоваться.txt>)

В релизе имена файлов записаны латиницей, чтобы ссылки работали надёжно. Внутри ZIP программа по-прежнему называется «Анонимизатор.exe».

![Окно анонимизатора](<./Скриншот.png>)

## Как работает

1. Откройте скачанный EXE.
2. Перетащите в окно один или несколько документов либо нажмите «Выбрать файлы…». Файлы можно перетащить и на значок EXE в проводнике.
3. Выберите папку для результата. По умолчанию — `Документы\Нейробаза-анонимизатор`.
4. Нажмите «Замаскировать документы».

В выбранной папке появятся:

- `для-агента` — замаскированные копии, только их можно показывать модели;
- `сейфы` — словари соответствий, по которым можно вернуть настоящие данные; модели их давать нельзя;
- `отчёт.txt` — число замен и результат проверки.

Оригиналы не изменяются. Если имя уже занято, новая копия получает пометку `(2)`, `(3)` и так далее. Окно запоминает выбранную папку в `%USERPROFILE%\.neurobaza_anonymizer.json`.

## Поддерживаемые файлы

DOCX, XLSX, XLSM, CSV, TSV, TXT, MD, HTML, JSON, PDF с текстовым слоем, а также RST, LOG, TEX, YAML, INI и SRT.

PDF маскируется с физическим вымарыванием текста. EXE не содержит команды снятия маски и не обращается к сети.

## Что важно знать

- Инструмент не читает сканы PDF без текстового слоя, рукописный текст и картинки. Отчёт «чисто» не даёт гарантии 100% — проверяйте результат глазами.
- Сейфы содержат исходные значения в открытом виде. Храните их отдельно от файлов для агента.
- EXE собран без цифровой подписи, поэтому Windows может показать предупреждение SmartScreen: «Подробнее» → «Выполнить в любом случае».
- Программа работает на Windows; для запуска готового EXE ничего доустанавливать не нужно.

## Исходник и сборка

`исходник/gui.py` — окно на Tkinter, `исходник/icon.ico` — иконка. Для сборки нужны Python 3.12, git и интернет.

1. Склонируйте docs-masked: `git clone https://github.com/kpshinnik/docs_masked.git <папка>`.
2. Создайте виртуальное окружение и установите `-e "<папка>[docs]"`, `tkinterdnd2`, `pyinstaller`, `pillow`.
3. Из папки `исходник` выполните команду, подставив путь к docs-masked:

```powershell
python -m PyInstaller --noconfirm --clean --onefile --windowed `
  --name "Анонимизатор" --icon icon.ico --add-data "icon.ico;." `
  --paths "<путь к docs_masked>" --collect-submodules pii_shield --hidden-import pii_shield `
  --distpath "<папка вывода>" --workpath "<папка сборки>" --specpath "<папка спецификации>" gui.py
```

Без `--paths` и `--collect-submodules pii_shield` PyInstaller на editable-установке docs-masked собирает EXE, в котором нет `pii_shield`.

Проверка EXE:

```powershell
.\Анонимизатор.exe --selftest "<любая временная папка>"
```

Программа создаст там DOCX, замаскирует его и напишет `selftest.txt`. Ожидаемый результат:

```text
ok=True
spans=3
clean=True
has_dnd=True
import_error=None
```

Сборка проверена 18.12.2026 на Windows, Python 3.12.7, docs-masked 1.0.0 (коммит `905f923`), PyInstaller 6.22.3. Учебный договор дал 19 замен и прошёл проверку чистоты; также проверены три файла сразу (DOCX, TXT, PDF), повторный запуск и создание копии с `(2)`.

## Компоненты и лицензии

- [docs-masked](https://github.com/kpshinnik/docs_masked) 1.0.0, MIT — движок маскировки. Текст лицензии: [`исходник/docs-masked_LICENSE.txt`](<./исходник/docs-masked_LICENSE.txt>).
- [tkinterdnd2](https://github.com/petronny/tkinterdnd2), MIT — перетаскивание файлов. Текст лицензии: [`исходник/tkinterdnd2_LICENSE.txt`](<./исходник/tkinterdnd2_LICENSE.txt>).

## Контрольные суммы (v1.0.0)

```text
EA95287AC65946A33487DD529624BC9F931FF860182F22AB9532D5E54BE1952B  Anonymizer.exe
13C370E1F336B77BB47D1053283B0F93F34B8ACBD3A6AD6A55D18C90FDA6379B  Anonymizer-Prosto.zip
```

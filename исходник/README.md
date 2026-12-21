# Анонимизатор-просто — исходник

Окно на Tkinter для локального docs-masked. Собирается в один `Анонимизатор.exe` через PyInstaller; студенту не нужны ни Python, ни консоль.

- `gui.py` — приложение.
- `icon.ico` — иконка окна и EXE.
- `docs-masked_LICENSE.txt`, `tkinterdnd2_LICENSE.txt` — лицензии встроенных компонентов.

## Что делает

- Перетаскивание файлов в окно (`tkinterdnd2`) и обычный выбор файлов.
- Один или несколько документов: DOCX, XLSX, XLSM, CSV, TSV, TXT, MD, HTML, JSON, PDF с текстовым слоем.
- Выбор папки для результата; путь запоминается в `%USERPROFILE%\.neurobaza_anonymizer.json`.
- В выбранной папке создаёт `для-агента` (замаскированные файлы) и `сейфы` (словари `.vault.json`).
- PDF маскирует с физическим вымарыванием (`pdf_redact=True`).
- Если имя уже занято, добавляет ` (2)`, ` (3)`.
- Пишет `отчёт.txt` в выбранную папку.
- Показывает количество замен и результат `verify`; оригиналы не меняет.
- Не даёт команду `unmask` и не обращается к сети.
- Учитывает масштаб Windows (DPI): размер окна, шрифты и отступы увеличиваются вместе с ним.
- Если окно не помещается по высоте, справа появляется прокрутка; колесо мыши тоже работает.

## Сборка

Нужны Python 3.12, git и интернет. На чистой машине:

1. `git clone https://github.com/kpshinnik/docs_masked.git <папка>`
2. Создать venv, установить `-e "<папка>[docs]"`, `tkinterdnd2`, `pyinstaller`, `pillow`.
3. Из этой папки выполнить. Путь к docs_masked подставить в `--paths`; полный путь к иконке нужен, если `--specpath` указывает в другую папку:

```powershell
$icon = (Resolve-Path .\icon.ico).Path

python -m PyInstaller --noconfirm --clean --onefile --windowed `
  --name "Анонимизатор" --icon $icon --add-data "$icon;." `
  --paths "<путь к docs_masked>" --collect-submodules pii_shield --hidden-import pii_shield `
  --distpath "<папка вывода>" --workpath "<папка сборки>" --specpath "<папка спецификации>" gui.py
```

Без `--paths` и `--collect-submodules pii_shield` PyInstaller на editable-установке docs-masked собирает EXE, в котором нет `pii_shield`.

## Проверка

```powershell
.\Анонимизатор.exe --selftest "<любая временная папка>"
```

EXE создаст там DOCX, замаскирует его и напишет `selftest.txt`:

```text
ok=True
spans=3
clean=True
has_dnd=True
import_error=None
```

Проверено 18.12.2026 на Windows, Python 3.12.7, docs-masked 1.0.0 (коммит `905f923`), PyInstaller 6.22.3, `skillspector` тут не участвует.

Вручную проверено: EXE с `Учебный договор — тест анонимизатора.docx` → окно видит файл, кнопка «Замаскировать документы» → «Готово. Файлов: 1. Замен всего: 19. Проверка чистоты пройдена.», в `для-агента` лежит `.masked.docx`, в `сейфы` — `.vault.json`. Также проверены 3 файла сразу (DOCX, TXT, PDF), повторный запуск с занятым именем и создание копии с `(2)`.

21.12.2026 исправлен масштаб. На экране 2560×1600 при масштабе Windows 200% окно теперь 1878×1412 px (940×706 логических), а не 900×760 px. Повторно проверены `--selftest`, учебный договор (19 замен, чисто), уменьшение окна (появляется прокрутка, колесо работает).

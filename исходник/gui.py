# -*- coding: utf-8 -*-
"""Нейробаза 2.0 · М3-У2 — простое окно для docs-masked.

Один файл, одно окно: выбрать документы, выбрать папку, нажать кнопку.
Оригиналы не меняются. docs-masked работает локально, без сети.
"""
from __future__ import annotations

import json
import os
import queue
import re
import sys
import threading
import traceback
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_DND = True
except Exception:  # запасной вариант: перетаскивание на значок .exe тоже работает
    DND_FILES = None
    TkinterDnD = None
    HAS_DND = False

try:
    from pii_shield import MaskConfig, mask_document, unmask_document
    from pii_shield.documents import open_document
    from pii_shield.tags import TAG_RE
    MASK_IMPORT_ERROR = None
except Exception as exc:  # pragma: no cover - показывается в окне
    MaskConfig = None
    mask_document = None
    unmask_document = None
    open_document = None
    TAG_RE = None
    MASK_IMPORT_ERROR = str(exc)


APP_NAME = "Анонимизатор документов — Нейробаза 2.0"
RESTORE_TITLE = "Вернуть исходные данные — Анонимизатор"
CONFIG_PATH = Path.home() / ".neurobaza_anonymizer.json"
DEFAULT_OUT = Path.home() / "Documents" / "Нейробаза-анонимизатор"

BG = "#F7F4FF"
WHITE = "#FFFFFF"
LAV = "#EFE7FD"
LAV2 = "#E4D7F9"
INK = "#241C4D"
MUTED = "#6B6087"
PURPLE = "#6E45C6"
PURPLE_DARK = "#5934A5"
GREEN = "#1B7A4C"
AMBER = "#9A5B00"
RED = "#B42318"
FONT = "Segoe UI"

SUPPORTED = {
    ".docx", ".xlsx", ".xlsm", ".csv", ".tsv", ".json", ".html", ".htm",
    ".xhtml", ".txt", ".md", ".rst", ".log", ".tex", ".yaml", ".ini",
    ".pdf", ".srt",
}
TYPE_LABEL = {
    ".docx": "Word", ".xlsx": "Excel", ".xlsm": "Excel", ".csv": "CSV",
    ".tsv": "TSV", ".json": "JSON", ".html": "HTML", ".htm": "HTML",
    ".xhtml": "HTML", ".txt": "текст", ".md": "Markdown", ".rst": "текст",
    ".log": "текст", ".tex": "текст", ".yaml": "YAML", ".ini": "INI",
    ".pdf": "PDF с текстом", ".srt": "субтитры",
}


def resource_path(name: str) -> Path:
    base = getattr(sys, "_MEIPASS", None)
    return Path(base) / name if base else Path(__file__).resolve().parent / name


_WINDOW_ICON_HANDLES: list[int] = []


def set_window_icon(window):
    """Поставить окну малую и большую иконки из нужных кадров ICO.

    Tk через iconbitmap загружает один кадр 32×32 и назначает его сразу
    ICON_SMALL и ICON_BIG. Windows уменьшает его для строки заголовка
    и маленькой иконки приложения, поэтому она выглядит мыльной. Берём
    отдельные HICON под текущий DPI: 16×16 и 32×32 при масштабе 100%.
    """
    try:
        window.iconbitmap(str(resource_path("icon.ico")))
    except Exception:
        pass
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        window.update_idletasks()
        hwnd = int(window.wm_frame(), 16)
        if not hwnd:
            return
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.LoadImageW.argtypes = [
            wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
            ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.SendMessageW.argtypes = [
            wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
        ]
        user32.SendMessageW.restype = ctypes.c_void_p
        try:
            dpi = int(user32.GetDpiForWindow(hwnd))
        except Exception:
            dpi = 96
        if dpi <= 0:
            dpi = 96
        path = str(resource_path("icon.ico"))
        for which, logical_size in ((0, 16), (1, 32)):  # ICON_SMALL, ICON_BIG
            size = max(1, round(logical_size * dpi / 96))
            hicon = user32.LoadImageW(None, path, 1, size, size, 0x10)  # LR_LOADFROMFILE
            if not hicon:
                continue
            user32.SendMessageW(hwnd, 0x0080, which, hicon)  # WM_SETICON
            _WINDOW_ICON_HANDLES.append(hicon)
    except Exception:
        pass


def norm(path: str | os.PathLike) -> Path:
    return Path(path).expanduser().resolve()


def load_config() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_config(data: dict) -> None:
    try:
        CONFIG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def unique_outputs(src: Path, out_dir: Path, vault_dir: Path):
    """Не перезаписывать старые результаты: добавить (2), (3), ..."""
    for n in range(1, 1000):
        tail = "" if n == 1 else f" ({n})"
        name = f"{src.stem}.masked{tail}{src.suffix}"
        vault = f"{src.name}{tail}.vault.json"
        masked_path = out_dir / name
        vault_path = vault_dir / vault
        if not masked_path.exists() and not vault_path.exists():
            return masked_path, vault_path
    raise FileExistsError("Слишком много результатов с одинаковым именем")


def unique_restore_path(src: Path, out_dir: Path) -> Path:
    """Не перезаписывать старые файлы при обратной подстановке."""
    base = re.sub(r"\.masked(?: \(\d+\))?$", "", src.stem, flags=re.IGNORECASE)
    base = base.strip() or src.stem
    for n in range(1, 1000):
        tail = "" if n == 1 else f" ({n})"
        target = out_dir / f"{base}.restored{tail}{src.suffix}"
        if not target.exists():
            return target
    raise FileExistsError("Слишком много файлов с одинаковым именем")


def vault_name_from_masked(path: Path) -> str | None:
    """Имя сейфа для файла вида «договор.masked.docx» или «договор.masked (2).docx»."""
    m = re.match(r"^(?P<base>.+)\.masked(?: \((?P<copy>\d+)\))?$",
                 path.stem, re.IGNORECASE)
    if not m:
        return None
    tail = f" ({m.group('copy')})" if m.group("copy") else ""
    return f"{m.group('base')}{path.suffix}{tail}.vault.json"


def find_vault_for(path: Path) -> tuple[Path | None, str]:
    """Найти сейф рядом с файлом. Возвращает путь и причину выбора."""
    candidates = [path.parent, path.parent / "сейфы",
                  path.parent.parent, path.parent.parent / "сейфы"]
    wanted = vault_name_from_masked(path)
    if wanted:
        for folder in candidates:
            cand = folder / wanted
            if cand.is_file():
                return cand.resolve(), "exact"
    found = set()
    for folder in candidates:
        if folder.is_dir():
            found.update(p.resolve() for p in folder.glob("*.vault.json") if p.is_file())
    if len(found) == 1:
        return next(iter(found)), "single"
    if len(found) > 1:
        return None, "many"
    return None, "none"


class AnonymizerApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.files: list[Path] = []
        self.statuses: list[str] = []
        self.busy = False
        self.last_out: Path | None = None
        self.restore_win = None
        self.config = load_config()
        self.queue: queue.Queue = queue.Queue()
        out = self.config.get("output") or str(DEFAULT_OUT)
        self.out_dir = Path(out)
        self._setup_window()
        self._build_ui()
        set_window_icon(self.root)
        self._refresh_files()

    # --------------------------------------------------------------- window
    def _setup_window(self):
        self.root.title(APP_NAME)
        # Tk измеряет шрифты в пунктах и сам пересчитывает их в пиксели по DPI.
        # Размеры окна и отступы задаём в пикселях, поэтому их масштабируем руками.
        self.scale = max(1.0, self.root.winfo_fpixels("1i") / 96.0)
        px = self._px
        wx, wy, ww, wh = self._work_area()
        margin = px(4)
        chrome_h = px(38)  # заголовок и рамка окна Windows
        w = min(px(940), max(px(600), ww - 2 * margin))
        h = min(px(790), max(px(440), wh - 2 * margin - chrome_h))
        x = wx + max(0, (ww - w) // 2)
        y = wy + max(0, (wh - h - chrome_h) // 2)
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.minsize(min(px(760), w), min(px(620), h))
        self.root.configure(bg=BG)
        # files, переданные перетаскиванием на значок .exe
        args = [a for a in sys.argv[1:] if Path(a).exists()]
        for a in args:
            self._add_path(norm(a), quiet=True)

    def _px(self, value):
        return max(1, round(value * self.scale))

    def _work_area(self):
        """Рабочий стол без панели задач, в физических пикселях."""
        if sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes
                rect = wintypes.RECT()
                if ctypes.windll.user32.SystemParametersInfoW(
                        0x0030, 0, ctypes.byref(rect), 0):
                    return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top
            except Exception:
                pass
        return 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()

    def _label(self, parent, text, size=11, weight="normal", color=INK, **kw):
        return tk.Label(parent, text=text, font=(FONT, size, weight), fg=color,
                        bg=kw.pop("bg", BG), **kw)

    def _small_button(self, parent, text, command):
        b = tk.Button(parent, text=text, command=command, font=(FONT, 10),
                      bg=WHITE, fg=INK, activebackground=LAV, activeforeground=INK,
                      relief="flat", bd=0, highlightthickness=1,
                      highlightbackground="#D9CEEF",
                      padx=self._px(12), pady=self._px(6),
                      cursor="hand2")
        return b

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        px = self._px
        # Прокрутка нужна только на невысоких экранах или при крупном масштабе.
        scroller = tk.Frame(self.root, bg=BG)
        scroller.pack(fill="both", expand=True)
        scroller.rowconfigure(0, weight=1)
        scroller.columnconfigure(0, weight=1)
        self.scroll_canvas = tk.Canvas(scroller, bg=BG, highlightthickness=0, bd=0,
                                       yscrollincrement=px(30))
        self.scroll_canvas.grid(row=0, column=0, sticky="nsew")
        self.scrollbar = ttk.Scrollbar(scroller, orient="vertical",
                                       command=self.scroll_canvas.yview)
        self.scrollbar.grid(row=0, column=1, sticky="ns")
        self.scroll_canvas.configure(yscrollcommand=self.scrollbar.set)

        self.scroll_body = tk.Frame(self.scroll_canvas, bg=BG)
        self.scroll_window = self.scroll_canvas.create_window(
            (0, 0), window=self.scroll_body, anchor="nw")
        self.scroll_body.bind(
            "<Configure>",
            lambda _e: self.scroll_canvas.configure(
                scrollregion=self.scroll_canvas.bbox("all")))
        self.scroll_canvas.bind("<Configure>", self._on_canvas_configure)
        self.root.bind_all("<MouseWheel>", self._on_mousewheel, add="+")
        self.root.after_idle(self._sync_scrollbar)

        wrap = tk.Frame(self.scroll_body, bg=BG)
        wrap.pack(fill="both", expand=True, padx=px(32), pady=(px(14), px(10)))
        wrap.columnconfigure(0, weight=1)

        self._label(wrap, "НЕЙРОБАЗА 2.0  ·  М3-У2", 9, "bold", PURPLE).grid(
            row=0, column=0, sticky="w")
        self._label(wrap, "Анонимизатор документов", 25, "bold").grid(
            row=1, column=0, sticky="w", pady=(px(4), 0))
        sub_row = tk.Frame(wrap, bg=BG)
        sub_row.grid(row=2, column=0, sticky="ew", pady=(px(4), px(10)))
        sub_row.columnconfigure(0, weight=1)
        self._label(sub_row,
                    "Локально. Оригиналы не меняются. В модель уходят только плашки.",
                    11, color=MUTED).grid(row=0, column=0, sticky="w")
        self.restore_btn = self._small_button(sub_row, "Вернуть исходные данные…",
                                              self.open_restore_window)
        self.restore_btn.grid(row=0, column=1, padx=(px(12), 0))

        # --- drop zone ---------------------------------------------------
        self.drop = tk.Frame(wrap, bg=LAV, highlightthickness=1,
                             highlightbackground="#CBB7F0", height=px(102))
        self.drop.grid(row=3, column=0, sticky="ew")
        self.drop.grid_propagate(False)
        self.drop.columnconfigure(0, weight=1)
        self.drop.rowconfigure(0, weight=1)

        self.drop_title = self._label(self.drop, "Перетащите сюда документы", 16, "bold",
                                      INK, bg=LAV)
        self.drop_title.grid(row=0, column=0, pady=(px(13), 0))
        self.drop_sub = self._label(
            self.drop,
            "или нажмите, чтобы выбрать файлы · Word, Excel, PDF, CSV, TXT",
            10, color=MUTED, bg=LAV)
        self.drop_sub.grid(row=1, column=0, pady=(px(2), px(13)))

        for w in (self.drop, self.drop_title, self.drop_sub):
            w.bind("<Button-1>", lambda _e: self.choose_files())
            try:
                w.configure(cursor="hand2")
            except Exception:
                pass
        if HAS_DND:
            for w in (self.drop, self.drop_title, self.drop_sub):
                try:
                    w.drop_target_register(DND_FILES)
                    w.dnd_bind("<<Drop>>", self.on_drop)
                except Exception:
                    pass

        # --- file list ---------------------------------------------------
        files_head = tk.Frame(wrap, bg=BG)
        files_head.grid(row=4, column=0, sticky="ew", pady=(px(12), px(4)))
        self.files_label = self._label(files_head, "Документы", 12, "bold")
        self.files_label.pack(side="left")
        self.count_label = self._label(files_head, " · пока ничего не выбрано", 10, color=MUTED)
        self.count_label.pack(side="left", padx=(px(4), 0))

        list_frame = tk.Frame(wrap, bg=WHITE, highlightthickness=1,
                              highlightbackground="#D9CEEF")
        list_frame.grid(row=5, column=0, sticky="ew")
        list_frame.columnconfigure(0, weight=1)
        self.listbox = tk.Listbox(list_frame, height=4, font=(FONT, 10),
                                  bg=WHITE, fg=INK, selectbackground=LAV2,
                                  selectforeground=INK, relief="flat", bd=0,
                                  activestyle="none", highlightthickness=0,
                                  selectmode=tk.EXTENDED)
        self.listbox.grid(row=0, column=0, sticky="ew", padx=(px(8), 0), pady=px(7))
        sb = ttk.Scrollbar(list_frame, orient="vertical", command=self.listbox.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.listbox.configure(yscrollcommand=sb.set)

        btns = tk.Frame(wrap, bg=BG)
        btns.grid(row=6, column=0, sticky="w", pady=(px(6), px(10)))
        self._small_button(btns, "Выбрать файлы…", self.choose_files).pack(side="left")
        self._small_button(btns, "Убрать выбранные", self.remove_selected).pack(
            side="left", padx=px(7))
        self._small_button(btns, "Очистить", self.clear_files).pack(side="left")

        # --- output folder ----------------------------------------------
        self._label(wrap, "Куда сохранить", 12, "bold").grid(row=7, column=0, sticky="w")
        out_row = tk.Frame(wrap, bg=BG)
        out_row.grid(row=8, column=0, sticky="ew", pady=(px(5), 0))
        out_row.columnconfigure(0, weight=1)
        self.out_var = tk.StringVar(value=str(self.out_dir))
        self.out_entry = tk.Entry(out_row, textvariable=self.out_var, font=(FONT, 10),
                                  fg=INK, bg=WHITE, relief="flat", bd=0,
                                  highlightthickness=1, highlightbackground="#D9CEEF",
                                  highlightcolor=PURPLE)
        self.out_entry.grid(row=0, column=0, sticky="ew", ipady=px(7))
        self._small_button(out_row, "Выбрать папку…", self.choose_out_dir).grid(
            row=0, column=1, padx=(px(8), 0))

        self._label(wrap,
                    "Внутри появятся две папки: «для-агента» — это отдаём модели, "
                    "и «сейфы» — словарь, его модели не показываем.",
                    10, color=MUTED).grid(row=9, column=0, sticky="w",
                                          pady=(px(5), px(12)))

        # --- action ------------------------------------------------------
        action_row = tk.Frame(wrap, bg=BG)
        action_row.grid(row=10, column=0, sticky="ew")
        action_row.columnconfigure(0, weight=1)
        self.go_btn = tk.Button(action_row, text="Замаскировать документы",
                                command=self.start_masking, font=(FONT, 14, "bold"),
                                bg=PURPLE, fg=WHITE, activebackground=PURPLE_DARK,
                                activeforeground=WHITE, relief="flat", bd=0,
                                highlightthickness=0, padx=px(16), pady=px(13),
                                cursor="hand2")
        self.go_btn.grid(row=0, column=0, sticky="ew")
        self.open_btn = self._small_button(action_row, "Открыть папку для агента",
                                           self.open_result)
        self.open_btn.configure(state="disabled")
        self.open_btn.grid(row=0, column=1, padx=(px(9), 0))

        self.progress = ttk.Progressbar(wrap, mode="determinate", maximum=100)
        self.progress.grid(row=11, column=0, sticky="ew", pady=(px(10), px(2)))

        self.status_var = tk.StringVar(value="Добавьте документы — это всё, что нужно сделать.")
        self.status_label = tk.Label(wrap, textvariable=self.status_var, font=(FONT, 10),
                                      fg=MUTED, bg=BG, justify="left", anchor="w")
        self.status_label.grid(row=12, column=0, sticky="w", pady=(px(4), 0))

        tk.Label(wrap,
                 text="Проверяйте результат глазами: инструмент не читает сканы, рукописный текст и картинки.",
                 font=(FONT, 9), fg=MUTED, bg=BG, anchor="w").grid(
            row=13, column=0, sticky="w", pady=(px(8), 0))

        self.root.bind("<Escape>", lambda _e: self.root.destroy())

    def _on_canvas_configure(self, event):
        self.scroll_canvas.itemconfigure(self.scroll_window, width=event.width)
        self.root.after_idle(self._sync_scrollbar)

    def _sync_scrollbar(self):
        if not self.scroll_canvas.winfo_exists():
            return
        need = self.scroll_body.winfo_reqheight() > self.scroll_canvas.winfo_height() + 1
        shown = bool(self.scrollbar.winfo_ismapped())
        if need and not shown:
            self.scrollbar.grid()
        elif not need and shown:
            self.scrollbar.grid_remove()
            self.scroll_canvas.yview_moveto(0)

    def _on_mousewheel(self, event):
        if isinstance(event.widget, tk.Listbox) or not event.delta:
            return
        if event.widget.winfo_toplevel() is not self.root:
            return
        if self.scroll_body.winfo_reqheight() <= self.scroll_canvas.winfo_height() + 1:
            return
        self.scroll_canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def open_restore_window(self):
        if self.restore_win is not None and self.restore_win.root.winfo_exists():
            self.restore_win.root.deiconify()
            self.restore_win.root.lift()
            self.restore_win.root.focus_force()
            return
        self.restore_win = RestoreWindow(self.root, self)

    # --------------------------------------------------------------- files
    def _add_path(self, path: Path, quiet=False):
        if path.is_dir():
            # Папку берём без вложенных папок: только документы из неё.
            candidates = [p for p in path.iterdir()
                          if p.is_file() and p.suffix.lower() in SUPPORTED]
            for p in candidates:
                self._add_path(p, quiet=True)
            if not quiet and not candidates:
                messagebox.showinfo(APP_NAME,
                                    "В папке нет документов поддерживаемого типа. "
                                    "Перетащите файлы по одному или выберите их кнопкой.")
            return
        if not path.is_file():
            return
        if path.suffix.lower() not in SUPPORTED:
            if not quiet:
                messagebox.showwarning(
                    APP_NAME,
                    f"Файл «{path.name}» этого типа пока не поддерживается.\n"
                    "Поддерживаются: Word (DOCX), Excel (XLSX, XLSM), CSV, TSV, TXT, MD, "
                    "HTML, JSON, PDF с текстовым слоем.")
            return
        if path in self.files:
            return
        self.files.append(path)
        self.statuses.append("")

    def add_paths(self, paths):
        before = len(self.files)
        for raw in paths:
            p = Path(raw)
            if p.exists():
                self._add_path(p, quiet=True)
        if len(self.files) > before:
            self._refresh_files()
            self.status_var.set("Документы добавлены. Проверьте список и нажмите «Замаскировать документы».")

    def on_drop(self, event):
        try:
            paths = self.root.tk.splitlist(event.data)
            self.add_paths(paths)
        except Exception:
            traceback.print_exc()
        try:
            return event.action
        except Exception:
            return None

    def choose_files(self):
        paths = filedialog.askopenfilenames(
            parent=self.root, title="Выберите документы",
            filetypes=[("Документы", "*.docx *.xlsx *.xlsm *.csv *.tsv *.txt *.md *.pdf *.html *.htm *.json"),
                       ("Все файлы", "*.*")])
        if paths:
            self.add_paths(paths)

    def remove_selected(self):
        idx = list(self.listbox.curselection())
        if not idx:
            return
        for i in reversed(idx):
            if i < len(self.files):
                del self.files[i]
                del self.statuses[i]
        self._refresh_files()

    def clear_files(self):
        if self.busy:
            return
        self.files.clear()
        self.statuses.clear()
        self._refresh_files()
        self.status_var.set("Добавьте документы — это всё, что нужно сделать.")
        self.progress["value"] = 0

    def _refresh_files(self):
        self.listbox.delete(0, tk.END)
        if not self.files:
            self.listbox.insert(tk.END, "    Файлы пока не выбраны")
            self.listbox.itemconfigure(0, fg=MUTED)
            self.count_label.configure(text=" · пока ничего не выбрано")
            return
        self.count_label.configure(text=f" · {len(self.files)}")
        for i, p in enumerate(self.files):
            st = self.statuses[i]
            line = f" {i + 1}.  {p.name}"
            if st:
                line += f"    —  {st}"
            self.listbox.insert(tk.END, line)
            if st.startswith("✓"):
                self.listbox.itemconfigure(i, fg=GREEN)
            elif st.startswith("⚠") or st.startswith("✕"):
                self.listbox.itemconfigure(i, fg=AMBER if st.startswith("⚠") else RED)

    # -------------------------------------------------------------- output
    def choose_out_dir(self):
        chosen = filedialog.askdirectory(parent=self.root, title="Куда сохранить результаты",
                                         initialdir=str(self.out_dir) if self.out_dir.exists() else None)
        if chosen:
            self.out_dir = Path(chosen)
            self.out_var.set(str(self.out_dir))
            self.config["output"] = str(self.out_dir)
            save_config(self.config)

    def open_result(self):
        if not self.last_out:
            return
        target = self.last_out / "для-агента"
        if target.exists():
            os.startfile(str(target))
        elif self.last_out.exists():
            os.startfile(str(self.last_out))

    # ------------------------------------------------------------ masking
    def start_masking(self):
        if self.busy:
            return
        if MASK_IMPORT_ERROR:
            messagebox.showerror(APP_NAME, "Не удалось загрузить docs-masked:\n" + MASK_IMPORT_ERROR)
            return
        if not self.files:
            messagebox.showinfo(APP_NAME, "Сначала добавьте документы: перетащите их в окно или нажмите «Выбрать файлы».")
            return

        try:
            out_dir = norm(self.out_var.get().strip())
        except Exception:
            messagebox.showerror(APP_NAME, "Путь для сохранения указан с ошибкой.")
            return
        if out_dir.exists() and not out_dir.is_dir():
            messagebox.showerror(APP_NAME, "Путь для сохранения — это файл. Выберите папку.")
            return
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "для-агента").mkdir(exist_ok=True)
            (out_dir / "сейфы").mkdir(exist_ok=True)
        except Exception as exc:
            messagebox.showerror(APP_NAME, f"Не удалось создать папку для результатов:\n{exc}")
            return

        self.out_dir = out_dir
        self.config["output"] = str(out_dir)
        save_config(self.config)

        self.busy = True
        self.last_out = out_dir
        self.open_btn.configure(state="disabled")
        self.go_btn.configure(state="disabled", text="Обрабатываю…")
        self.progress["value"] = 0
        self.status_var.set("Обрабатываю документы…")
        self.statuses = ["…"] * len(self.files)
        self._refresh_files()

        worker = threading.Thread(target=self._worker, args=(list(self.files), out_dir), daemon=True)
        worker.start()
        self.root.after(50, self._poll_queue)

    def _poll_queue(self):
        """Главный поток забирает сообщения фоновой обработки."""
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                if kind == "progress":
                    done, total = payload
                    self._progress(done, total)
                elif kind == "done":
                    self._finish(payload)
        except queue.Empty:
            pass
        if self.busy:
            self.root.after(50, self._poll_queue)

    def _worker(self, files: list[Path], out_dir: Path):
        """Фоновая работа. Tk обновляем только через root.after."""
        results = []
        for idx, src in enumerate(files):
            try:
                masked_path, vault_path = unique_outputs(src, out_dir / "для-агента", out_dir / "сейфы")
                cfg = MaskConfig()
                report = mask_document(
                    src,
                    out=masked_path,
                    cfg=cfg,
                    vault_path=vault_path,
                    pdf_redact=(src.suffix.lower() == ".pdf"),
                )
                results.append((idx, src, report.masked_path or masked_path,
                                report.vault_path or vault_path, len(report.spans), report.clean,
                                len(report.residual), None))
            except Exception as exc:
                results.append((idx, src, None, None, 0, False, 0, f"{type(exc).__name__}: {exc}"))
            self.queue.put(("progress", (idx + 1, len(files))))
        self.queue.put(("done", results))

    def _progress(self, done, total):
        if total:
            self.progress["value"] = int(done * 100 / total)

    def _finish(self, results):
        self.busy = False
        self.go_btn.configure(state="normal", text="Замаскировать документы")
        total_spans = 0
        ok = 0
        warnings = 0
        errors = 0
        for idx, src, masked_path, vault_path, spans, clean, residual, err in results:
            if err:
                self.statuses[idx] = "✕ ошибка"
                errors += 1
            elif not clean:
                self.statuses[idx] = f"⚠ замены: {spans}; проверить: {residual}"
                warnings += 1
                total_spans += spans
            else:
                self.statuses[idx] = f"✓ замены: {spans}; чисто"
                ok += 1
                total_spans += spans
        self._refresh_files()
        self.progress["value"] = 100

        if warnings or errors:
            self.status_label.configure(fg=AMBER if warnings else RED)
            msg = f"Готово с замечаниями. Чисто: {ok}; с предупреждением: {warnings}; ошибок: {errors}."
            if warnings:
                msg += " В предупреждённых файлах остались подозрительные фрагменты — смотрите глазами."
            if errors:
                msg += " Ошибки видны в списке напротив файлов."
        else:
            self.status_label.configure(fg=GREEN)
            msg = f"Готово. Файлов: {ok}. Замен всего: {total_spans}. Проверка чистоты пройдена."
        self.status_var.set(msg)

        if ok or warnings:
            self.open_btn.configure(state="normal")
        # Отчёт — простым текстом рядом с результатами.
        try:
            lines = ["Анонимизатор Нейробаза 2.0 — отчёт", ""]
            for idx, src, masked_path, vault_path, spans, clean, residual, err in results:
                lines.append(f"{src.name} | замен: {spans} | проверка: "
                             f"{'ошибка' if err else ('чисто' if clean else 'есть предупреждения')}")
                if err:
                    lines.append(f"    {err}")
                if masked_path:
                    lines.append(f"    для агента: {masked_path}")
                if vault_path:
                    lines.append(f"    сейф: {vault_path}")
            (self.last_out / "отчёт.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        except Exception:
            pass

        if warnings or errors:
            messagebox.showwarning(APP_NAME, msg)
        else:
            messagebox.showinfo(
                APP_NAME,
                msg + "\n\nНажмите «Открыть папку для агента» — там лежат файлы с плашками."
                "\n\nКогда нейросеть вернёт документ, нажмите «Вернуть исходные данные».")


class RestoreWindow:
    """Отдельное окно: замаскированный файл + сейф -> документ с настоящими данными."""

    def __init__(self, parent: tk.Tk, app: AnonymizerApp):
        self.app = app
        self.root = tk.Toplevel(parent)
        self.root.title(RESTORE_TITLE)
        self.root.configure(bg=BG)
        self.root.transient(parent)
        self.file_path: Path | None = None
        self.vault_path: Path | None = None
        self.last_result: Path | None = None
        self.busy = False
        self.closed = False
        self.queue: queue.Queue = queue.Queue()
        self._setup_window()
        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.bind("<Escape>", lambda _e: self.close())
        set_window_icon(self.root)
        self.root.after(50, self.root.focus_set)

    def _px(self, value):
        return self.app._px(value)

    def _label(self, parent, text, size=11, weight="normal", color=INK, **kw):
        return self.app._label(parent, text, size, weight, color, **kw)

    def _small_button(self, parent, text, command):
        return self.app._small_button(parent, text, command)

    def _setup_window(self):
        px = self._px
        wx, wy, ww, wh = self.app._work_area()
        margin = px(4)
        chrome_h = px(38)
        w = min(px(940), max(px(600), ww - 2 * margin))
        h = min(px(790), max(px(440), wh - 2 * margin - chrome_h))
        x = wx + max(0, (ww - w) // 2)
        y = wy + max(0, (wh - h - chrome_h) // 2)
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.minsize(min(px(760), w), min(px(620), h))

    def _build_ui(self):
        px = self._px
        scroller = tk.Frame(self.root, bg=BG)
        scroller.pack(fill="both", expand=True)
        scroller.rowconfigure(0, weight=1)
        scroller.columnconfigure(0, weight=1)
        self.scroll_canvas = tk.Canvas(scroller, bg=BG, highlightthickness=0, bd=0,
                                       yscrollincrement=px(30))
        self.scroll_canvas.grid(row=0, column=0, sticky="nsew")
        self.scrollbar = ttk.Scrollbar(scroller, orient="vertical",
                                       command=self.scroll_canvas.yview)
        self.scrollbar.grid(row=0, column=1, sticky="ns")
        self.scroll_canvas.configure(yscrollcommand=self.scrollbar.set)
        self.scroll_body = tk.Frame(self.scroll_canvas, bg=BG)
        self.scroll_window = self.scroll_canvas.create_window(
            (0, 0), window=self.scroll_body, anchor="nw")
        self.scroll_body.bind(
            "<Configure>",
            lambda _e: self.scroll_canvas.configure(
                scrollregion=self.scroll_canvas.bbox("all")))
        self.scroll_canvas.bind("<Configure>", self._on_canvas_configure)
        self.root.bind("<MouseWheel>", self._on_mousewheel)
        self.root.after_idle(self._sync_scrollbar)

        wrap = tk.Frame(self.scroll_body, bg=BG)
        wrap.pack(fill="both", expand=True, padx=px(32), pady=(px(4), px(2)))
        wrap.columnconfigure(0, weight=1)

        self._label(wrap, "НЕЙРОБАЗА 2.0  ·  М3-У2", 9, "bold", PURPLE).grid(
            row=0, column=0, sticky="w")
        self._label(wrap, "Вернуть исходные данные", 25, "bold").grid(
            row=1, column=0, sticky="w", pady=(px(4), 0))
        self._label(wrap,
                    "Файл после нейросети + сейф → документ с настоящими данными. Всё локально.",
                    11, color=MUTED).grid(row=2, column=0, sticky="w", pady=(px(4), px(10)))

        # --- файл --------------------------------------------------------
        self._label(wrap, "1. Файл после нейросети", 12, "bold").grid(
            row=3, column=0, sticky="w")
        file_row = tk.Frame(wrap, bg=BG)
        file_row.grid(row=4, column=0, sticky="ew", pady=(px(5), 0))
        file_row.columnconfigure(0, weight=1)
        self.file_var = tk.StringVar()
        self.file_entry = self._readonly_entry(file_row, self.file_var)
        self.file_entry.grid(row=0, column=0, sticky="ew", ipady=px(7))
        self._small_button(file_row, "Выбрать файл…", self.choose_file).grid(
            row=0, column=1, padx=(px(8), 0))
        self._label(wrap,
                    "Можно перетащить файл в это окно. Word, Excel, PDF, TXT, MD и другие.",
                    9, color=MUTED).grid(row=5, column=0, sticky="w", pady=(px(5), px(8)))

        # --- сейф --------------------------------------------------------
        self._label(wrap, "2. Сейф (словарь)", 12, "bold").grid(
            row=6, column=0, sticky="w")
        vault_row = tk.Frame(wrap, bg=BG)
        vault_row.grid(row=7, column=0, sticky="ew", pady=(px(5), 0))
        vault_row.columnconfigure(0, weight=1)
        self.vault_var = tk.StringVar()
        self.vault_entry = self._readonly_entry(vault_row, self.vault_var)
        self.vault_entry.grid(row=0, column=0, sticky="ew", ipady=px(7))
        self._small_button(vault_row, "Выбрать сейф…", self.choose_vault).grid(
            row=0, column=1, padx=(px(8), 0))
        self.vault_hint_var = tk.StringVar(
            value="Сейф — файл .vault.json из папки «сейфы». Его нельзя отдавать нейросети.")
        self.vault_hint = self._label(wrap, "", 9, color=MUTED,
                                      textvariable=self.vault_hint_var)
        self.vault_hint.grid(row=8, column=0, sticky="w", pady=(px(5), px(8)))

        # --- способ обратной подстановки --------------------------------
        self._label(wrap, "3. Как вернуть", 12, "bold").grid(
            row=9, column=0, sticky="w")
        self.mode_var = tk.StringVar(value="canonical")
        self.mode_buttons = {}
        self.mode_titles = {
            "canonical": "После нейросети",
            "sequential": "Точная копия замаскированного файла",
        }
        self._mode_button(wrap, "canonical").grid(
            row=10, column=0, sticky="w", pady=(px(5), 0))
        self._mode_desc(wrap, "Для ответа нейросети: вместо каждой плашки ставится основная форма "
                              "(например, ФИО в именительном падеже).",
                        "canonical").grid(
            row=11, column=0, sticky="w", padx=(px(14), 0), pady=(0, px(2)))
        self._mode_button(wrap, "sequential").grid(
            row=12, column=0, sticky="w", pady=(px(4), 0))
        self._mode_desc(wrap, "Только для того же .masked-файла без изменений. "
                              "Вернёт прежний падеж по порядку вхождений.",
                        "sequential").grid(
            row=13, column=0, sticky="w", padx=(px(14), 0), pady=(0, px(4)))

        # --- куда сохранить ---------------------------------------------
        self._label(wrap, "4. Куда сохранить", 12, "bold").grid(
            row=14, column=0, sticky="w")
        out_row = tk.Frame(wrap, bg=BG)
        out_row.grid(row=15, column=0, sticky="ew", pady=(px(5), 0))
        out_row.columnconfigure(0, weight=1)
        self.out_var = tk.StringVar(
            value=str(Path.home() / "Documents" / "Нейробаза-восстановлено"))
        self.out_entry = self._readonly_entry(out_row, self.out_var, editable=True)
        self.out_entry.grid(row=0, column=0, sticky="ew", ipady=px(7))
        self._small_button(out_row, "Выбрать папку…", self.choose_out_dir).grid(
            row=0, column=1, padx=(px(8), 0))
        self._label(wrap,
                    "Создастся новый файл с пометкой .restored. Старые файлы не перезаписываются.",
                    9, color=MUTED).grid(row=16, column=0, sticky="w", pady=(px(5), px(12)))

        # --- действие ----------------------------------------------------
        action_row = tk.Frame(wrap, bg=BG)
        action_row.grid(row=17, column=0, sticky="ew")
        action_row.columnconfigure(0, weight=1)
        self.go_btn = tk.Button(action_row, text="Вернуть исходные данные",
                                command=self.start_restore, font=(FONT, 14, "bold"),
                                bg=PURPLE, fg=WHITE, activebackground=PURPLE_DARK,
                                activeforeground=WHITE, relief="flat", bd=0,
                                highlightthickness=0, padx=px(16), pady=px(13),
                                cursor="hand2")
        self.go_btn.grid(row=0, column=0, sticky="ew")
        self.open_btn = self._small_button(action_row, "Открыть папку с результатом",
                                           self.open_result)
        self.open_btn.configure(state="disabled")
        self.open_btn.grid(row=0, column=1, padx=(px(9), 0))

        self.status_var = tk.StringVar(value="Выберите файл и сейф — этого достаточно.")
        self.status_label = self._label(wrap, "", 10, color=MUTED,
                                        textvariable=self.status_var, anchor="w",
                                        justify="left")
        self.status_label.grid(row=18, column=0, sticky="w", pady=(px(9), 0))
        self._label(wrap,
                    "Плашки, которых нет в сейфе, останутся в тексте. Результат проверяйте глазами.",
                    9, color=MUTED).grid(row=19, column=0, sticky="w", pady=(px(8), 0))

        if HAS_DND:
            try:
                self.root.drop_target_register(DND_FILES)
                self.root.dnd_bind("<<Drop>>", self._on_drop)
            except Exception:
                pass

    def _readonly_entry(self, parent, var, editable=False):
        e = tk.Entry(parent, textvariable=var, font=(FONT, 10), fg=INK, bg=WHITE,
                     relief="flat", bd=0, highlightthickness=1,
                     highlightbackground="#D9CEEF", highlightcolor=PURPLE,
                     readonlybackground=WHITE)
        if not editable:
            e.configure(state="readonly")
        return e

    def _mode_button(self, parent, value):
        btn = tk.Button(
            parent, text=self.mode_titles[value], anchor="w", justify="left",
            font=(FONT, 11, "bold"), bg=BG, fg=INK, activebackground=LAV,
            activeforeground=INK, relief="flat", bd=0, highlightthickness=1,
            highlightbackground="#E4D7F9", padx=self._px(10), pady=self._px(1),
            cursor="hand2", command=lambda v=value: self._set_mode(v))
        self.mode_buttons[value] = btn
        self._paint_mode(self.mode_var.get())
        return btn

    def _mode_desc(self, parent, text, value):
        label = self._label(parent, text, 10, color=MUTED, anchor="w", justify="left")
        label.configure(cursor="hand2")
        label.bind("<Button-1>", lambda _e, v=value: self._set_mode(v))
        return label

    def _paint_mode(self, value):
        for key, button in getattr(self, "mode_buttons", {}).items():
            active = key == value
            button.configure(
                text=("●  " if active else "○  ") + self.mode_titles[key],
                bg=LAV2 if active else BG,
                activebackground=LAV2 if active else LAV,
                highlightbackground="#B69BEA" if active else "#E4D7F9",
            )

    def _set_mode(self, value):
        self.mode_var.set(value)
        self._paint_mode(value)

    # ------------------------------------------------------------- scrolling
    def _on_canvas_configure(self, event):
        self.scroll_canvas.itemconfigure(self.scroll_window, width=event.width)
        self.root.after_idle(self._sync_scrollbar)

    def _sync_scrollbar(self):
        if self.closed or not self.scroll_canvas.winfo_exists():
            return
        need = self.scroll_body.winfo_reqheight() > self.scroll_canvas.winfo_height() + 1
        shown = bool(self.scrollbar.winfo_ismapped())
        if need and not shown:
            self.scrollbar.grid()
        elif not need and shown:
            self.scrollbar.grid_remove()
            self.scroll_canvas.yview_moveto(0)

    def _on_mousewheel(self, event):
        if not event.delta:
            return
        if self.scroll_body.winfo_reqheight() <= self.scroll_canvas.winfo_height() + 1:
            return
        self.scroll_canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    # --------------------------------------------------------------- выбор
    def choose_file(self):
        chosen = filedialog.askopenfilename(
            parent=self.root, title="Выберите файл после нейросети",
            filetypes=[("Документы", "*.docx *.xlsx *.xlsm *.csv *.tsv *.txt *.md *.pdf *.html *.htm *.json"),
                       ("Все файлы", "*.*")])
        if chosen:
            self._set_file(Path(chosen))

    def choose_vault(self):
        initial = str(self.vault_path.parent) if self.vault_path else None
        chosen = filedialog.askopenfilename(
            parent=self.root, title="Выберите сейф docs-masked",
            initialdir=initial,
            filetypes=[("Сейф docs-masked", "*.vault.json"), ("JSON", "*.json"),
                       ("Все файлы", "*.*")])
        if chosen:
            self._set_vault(Path(chosen))

    def choose_out_dir(self):
        initial = self.out_var.get().strip() or None
        chosen = filedialog.askdirectory(parent=self.root, title="Куда сохранить восстановленный файл",
                                         initialdir=initial)
        if chosen:
            self.out_var.set(chosen)

    def _set_file(self, path: Path):
        path = norm(path)
        if not path.is_file():
            messagebox.showwarning(RESTORE_TITLE, "Файл не найден.")
            return
        if path.name.lower().endswith(".vault.json"):
            self._set_vault(path)
            messagebox.showinfo(RESTORE_TITLE,
                                "Это сейф. Я подставил его в поле «Сейф». Теперь выберите файл после нейросети.")
            return
        if path.suffix.lower() not in SUPPORTED:
            messagebox.showwarning(
                RESTORE_TITLE,
                f"Файл «{path.name}» этого типа пока не поддерживается.")
            return
        self.file_path = path
        self.file_var.set(str(path))
        self.vault_path = None
        self.vault_var.set("")
        self.last_result = None
        self.open_btn.configure(state="disabled")
        default_out = path.parent
        # Не сохранять настоящие данные обратно в папку для агента.
        if default_out.name.lower() == "для-агента":
            default_out = default_out.parent
        self.out_var.set(str(default_out))
        self._suggest_vault()

    def _set_vault(self, path: Path, announce=True):
        path = norm(path)
        if not path.is_file():
            messagebox.showwarning(RESTORE_TITLE, "Сейф не найден.")
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or "pii_shield" not in raw:
                raise ValueError
        except Exception:
            messagebox.showwarning(
                RESTORE_TITLE,
                "Это не похоже на сейф docs-masked. Выберите файл .vault.json из папки «сейфы».")
            return
        self.vault_path = path
        self.vault_var.set(str(path))
        if announce:
            self.vault_hint_var.set("Сейф выбран вручную.")
            self.vault_hint.configure(fg=GREEN)

    def _suggest_vault(self):
        if not self.file_path:
            return
        found, why = find_vault_for(self.file_path)
        if found:
            self._set_vault(found, announce=False)
            if why == "exact":
                self.vault_hint_var.set(f"Сейф найден рядом: {found.name}")
                self.vault_hint.configure(fg=GREEN)
            else:
                self.vault_hint_var.set(
                    f"Рядом один сейф: {found.name}. Проверьте, что он от этого документа.")
                self.vault_hint.configure(fg=AMBER)
        elif why == "many":
            self.vault_hint_var.set("Рядом несколько сейфов. Выберите нужный вручную.")
            self.vault_hint.configure(fg=AMBER)
        else:
            self.vault_hint_var.set(
                "Сейф не найден рядом. Выберите файл .vault.json из папки «сейфы».")
            self.vault_hint.configure(fg=AMBER)

    def _on_drop(self, event):
        try:
            paths = [Path(p) for p in self.root.tk.splitlist(event.data)]
            files = [p for p in paths if p.is_file() and not p.name.lower().endswith(".vault.json")]
            vaults = [p for p in paths if p.is_file() and p.name.lower().endswith(".vault.json")]
            if files:
                self._set_file(files[0])
            if vaults:
                self._set_vault(vaults[-1])
        except Exception:
            traceback.print_exc()
        try:
            return event.action
        except Exception:
            return None

    # -------------------------------------------------------------- запуск
    def start_restore(self):
        if self.busy:
            return
        if MASK_IMPORT_ERROR or unmask_document is None:
            messagebox.showerror(RESTORE_TITLE,
                                 "Не удалось загрузить docs-masked:\n" + str(MASK_IMPORT_ERROR))
            return
        if not self.file_path or not self.file_path.is_file():
            messagebox.showinfo(RESTORE_TITLE,
                                "Сначала выберите файл после нейросети: перетащите его в окно "
                                "или нажмите «Выбрать файл…».")
            return
        if not self.vault_path or not self.vault_path.is_file():
            messagebox.showinfo(RESTORE_TITLE,
                                "Нужен сейф — файл .vault.json из папки «сейфы». "
                                "Он лежит рядом с результатами маскировки.")
            return
        try:
            out_dir = norm(self.out_var.get().strip())
        except Exception:
            messagebox.showerror(RESTORE_TITLE, "Путь для сохранения указан с ошибкой.")
            return
        if out_dir.exists() and not out_dir.is_dir():
            messagebox.showerror(RESTORE_TITLE, "Путь для сохранения — это файл. Выберите папку.")
            return
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            messagebox.showerror(RESTORE_TITLE, f"Не удалось создать папку для результата:\n{exc}")
            return

        self.busy = True
        self.open_btn.configure(state="disabled")
        self.go_btn.configure(state="disabled", text="Восстанавливаю…")
        self.status_label.configure(fg=MUTED)
        self.status_var.set("Восстанавливаю документ…")
        mode = self.mode_var.get()
        worker = threading.Thread(target=self._worker,
                                  args=(self.file_path, self.vault_path, out_dir, mode),
                                  daemon=True)
        worker.start()
        self.root.after(50, self._poll_queue)

    def _poll_queue(self):
        if self.closed:
            return
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                if kind == "done":
                    self._finish(payload)
        except queue.Empty:
            pass
        if self.busy:
            self.root.after(50, self._poll_queue)

    def _worker(self, file_path: Path, vault_path: Path, out_dir: Path, mode: str):
        try:
            if open_document is None or TAG_RE is None or unmask_document is None:
                raise RuntimeError(MASK_IMPORT_ERROR or "docs-masked не загружен")
            doc = open_document(file_path)
            units = doc.read_units()
            tag_count = sum(len(TAG_RE.findall(unit)) for unit in units)
            if tag_count == 0:
                self.queue.put(("done", {
                    "error": "В файле не найдено плашек. Выберите файл после маскировки "
                             "или проверьте, что нейросеть сохранила плашки вида #PERSON_1#."}))
                return
            target = unique_restore_path(file_path, out_dir)
            written, unknown = unmask_document(
                str(file_path), str(vault_path), out=str(target), mode=mode)
            self.queue.put(("done", {
                "written": str(written), "tags": tag_count, "unknown": list(unknown)}))
        except Exception as exc:
            msg = str(exc) or type(exc).__name__
            if "зашифрован" in msg:
                msg = "Сейф зашифрован паролем. Это окно работает с обычными сейфами без пароля."
            self.queue.put(("done", {"error": "Не удалось вернуть данные: " + msg}))

    def _finish(self, result):
        self.busy = False
        self.go_btn.configure(state="normal", text="Вернуть исходные данные")
        if "error" in result:
            self.status_label.configure(fg=RED)
            self.status_var.set(result["error"])
            messagebox.showerror(RESTORE_TITLE, result["error"])
            return
        written = Path(result["written"])
        self.last_result = written
        self.open_btn.configure(state="normal")
        tags = result.get("tags", 0)
        unknown = result.get("unknown") or []
        if unknown:
            shown = ", ".join(str(u) for u in unknown[:6])
            if len(unknown) > 6:
                shown += f" и ещё {len(unknown) - 6}"
            self.status_label.configure(fg=AMBER)
            self.status_var.set(
                f"Готово с замечаниями. Плашек в файле: {tags}; не нашлось в сейфе: {shown}.")
            messagebox.showwarning(
                RESTORE_TITLE,
                f"Файл создан: {written.name}.\n\nПлашек в файле: {tags}. "
                f"Не нашлось в сейфе: {shown}. Они остались в тексте.\n\n"
                "Проверьте, тот ли сейф выбран, и посмотрите результат глазами.")
        else:
            self.status_label.configure(fg=GREEN)
            self.status_var.set(
                f"Готово. Плашек в файле: {tags}. Файл: {written.name}")
            messagebox.showinfo(
                RESTORE_TITLE,
                f"Готово. Плашек в файле: {tags}.\n\nФайл:\n{written}\n\n"
                "Исходный файл не изменился. Проверьте результат глазами.")

    def open_result(self):
        if self.last_result and self.last_result.exists():
            os.startfile(str(self.last_result.parent))

    def close(self):
        if self.busy:
            messagebox.showinfo(RESTORE_TITLE, "Дождитесь окончания восстановления.")
            return
        self.closed = True
        if self.app.restore_win is self:
            self.app.restore_win = None
        self.root.destroy()


def main():
    # Служебная проверка собранного EXE: окно не открывается, результат — файл.
    if "--selftest" in sys.argv:
        i = sys.argv.index("--selftest")
        outdir = Path(sys.argv[i + 1]) if i + 1 < len(sys.argv) else Path.cwd() / "selftest"
        outdir.mkdir(parents=True, exist_ok=True)
        try:
            from docx import Document
            src = outdir / "тест.docx"
            d = Document()
            d.add_paragraph("Иванов Иван Иванович, телефон +7 (916) 123-45-67, почта iv.ivanov@example.ru.")
            d.save(src)
            rep = mask_document(src, out=outdir / "тест.masked.docx",
                                vault_path=outdir / "тест.vault.json",
                                cfg=MaskConfig())
            restored = outdir / "тест.restored.docx"
            _, unknown = unmask_document(
                outdir / "тест.masked.docx", outdir / "тест.vault.json",
                out=str(restored), mode="sequential")
            restore_ok = (
                not unknown
                and open_document(src).read_units() == open_document(restored).read_units()
            )
            ok = rep.clean and len(rep.spans) >= 3 and restore_ok
            (outdir / "selftest.txt").write_text(
                f"ok={ok}\nspans={len(rep.spans)}\nclean={rep.clean}\n"
                f"restore={restore_ok}\nhas_dnd={HAS_DND}\nimport_error={MASK_IMPORT_ERROR}\n",
                encoding="utf-8")
            sys.exit(0 if ok else 1)
        except Exception:
            (outdir / "selftest.txt").write_text(traceback.format_exc(), encoding="utf-8")
            sys.exit(1)
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
    root = TkinterDnD.Tk() if HAS_DND else tk.Tk()
    # Не задавать tk scaling вручную: после включения DPI awareness Tk сам
    # берёт масштаб из Windows. Фиксированное 1.25 уменьшало шрифты на 125–200%.
    AnonymizerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()

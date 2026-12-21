# -*- coding: utf-8 -*-
"""Нейробаза 2.0 · М3-У2 — простое окно для docs-masked.

Один файл, одно окно: выбрать документы, выбрать папку, нажать кнопку.
Оригиналы не меняются. docs-masked работает локально, без сети.
"""
from __future__ import annotations

import json
import os
import queue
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
    from pii_shield import MaskConfig, mask_document
    MASK_IMPORT_ERROR = None
except Exception as exc:  # pragma: no cover - показывается в окне
    MaskConfig = None
    mask_document = None
    MASK_IMPORT_ERROR = str(exc)


APP_NAME = "Анонимизатор документов — Нейробаза 2.0"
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


class AnonymizerApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.files: list[Path] = []
        self.statuses: list[str] = []
        self.busy = False
        self.last_out: Path | None = None
        self.config = load_config()
        self.queue: queue.Queue = queue.Queue()
        out = self.config.get("output") or str(DEFAULT_OUT)
        self.out_dir = Path(out)
        self._setup_window()
        self._build_ui()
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
        try:
            self.root.iconbitmap(str(resource_path("icon.ico")))
        except Exception:
            pass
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
        self._label(wrap,
                    "Локально. Оригиналы не меняются. В модель уходят только плашки.",
                    11, color=MUTED).grid(row=2, column=0, sticky="w", pady=(px(4), px(10)))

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
        if self.scroll_body.winfo_reqheight() <= self.scroll_canvas.winfo_height() + 1:
            return
        self.scroll_canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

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
            messagebox.showinfo(APP_NAME, msg + "\n\nНажмите «Открыть папку для агента» — там лежат файлы с плашками.")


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
            ok = rep.clean and len(rep.spans) >= 3
            (outdir / "selftest.txt").write_text(
                f"ok={ok}\nspans={len(rep.spans)}\nclean={rep.clean}\n"
                f"has_dnd={HAS_DND}\nimport_error={MASK_IMPORT_ERROR}\n",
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

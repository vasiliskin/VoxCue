from __future__ import annotations

import argparse
import gc
import logging
import os
import platform
import sys
import threading
import time
import traceback
from contextlib import redirect_stderr, redirect_stdout
from logging.handlers import RotatingFileHandler
from pathlib import Path

from marker_core import alignment_to_markers, write_marked_wav, write_sidecars


APP_NAME = "VoxCue"
LOG_PATH = Path.home() / ".wav_sentence_marker" / "app.log"
LANGUAGES = {
    "Итальянский": "it",
    "Английский": "en",
    "Немецкий": "de",
    "Французский": "fr",
    "Испанский": "es",
}
MODELS = {
    "Быстро (tiny)": "tiny",
    "Баланс (base)": "base",
    "Точнее (small)": "small",
    "Максимум (medium)": "medium",
}
LOGGER = logging.getLogger("wav_marker")


class LogWriter:
    """Route Whisper/tqdm console output into the diagnostic log."""
    def __init__(self, name: str):
        self.name = name
        self.buffer = ""

    def write(self, text) -> int:
        if not text:
            return 0
        self.buffer += str(text).replace("\r", "\n")
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            if line.strip():
                LOGGER.info("%s: %s", self.name, line.strip())
        return len(str(text))

    def flush(self) -> None:
        if self.buffer.strip():
            LOGGER.info("%s: %s", self.name, self.buffer.strip())
        self.buffer = ""


def setup_logging() -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        LOG_PATH, maxBytes=3_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter(
        "%(asctime)s | %(levelname)s | %(threadName)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))
    LOGGER.setLevel(logging.DEBUG)
    LOGGER.addHandler(handler)
    LOGGER.info("=" * 72)
    LOGGER.info("Application started")
    LOGGER.info("Python: %s", sys.version.replace("\n", " "))
    LOGGER.info("OS: %s", platform.platform())
    LOGGER.info("Executable: %s", sys.executable)
    LOGGER.info("Frozen: %s", getattr(sys, "frozen", False))
    LOGGER.info("Working directory: %s", Path.cwd())
    LOGGER.info("Log file: %s", LOG_PATH)


def report(callback, message: str) -> None:
    LOGGER.info(message)
    callback(message)


def configure_ffmpeg() -> None:
    """Locate the complete FFmpeg/FFprobe pair bundled with VoxCue."""
    import shutil

    if getattr(sys, "frozen", False):
        bundled = Path(sys.executable).parent / "_internal" / "ffmpeg" / "bin"
    else:
        bundled = Path(__file__).parent / "vendor" / "ffmpeg" / "bin"

    candidates = [bundled]
    if (bundled / "ffmpeg.exe").is_file() and (bundled / "ffprobe.exe").is_file():
        os.environ["PATH"] = str(bundled) + os.pathsep + os.environ.get("PATH", "")
        LOGGER.info("Bundled FFmpeg directory: %s", bundled)
        return

    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if ffmpeg and ffprobe:
        LOGGER.info("System FFmpeg: %s; FFprobe: %s", ffmpeg, ffprobe)
        return

    LOGGER.error("Complete FFmpeg pair not found. Checked: %s", candidates)
    raise FileNotFoundError(
        "Не найдены ffmpeg.exe и ffprobe.exe. Переустановите сборку VoxCue целиком."
    )


def process(audio_path: Path, text_path: Path, output_path: Path, language: str, model_name: str,
            status=lambda message: None) -> tuple[list, tuple[Path, Path, Path]]:
    started = time.perf_counter()
    LOGGER.info("Processing started")
    LOGGER.info("Audio: %s", audio_path)
    LOGGER.info("Text: %s", text_path)
    LOGGER.info("Output: %s", output_path)
    LOGGER.info("Language: %s; model: %s", language, model_name)

    if not audio_path.is_file():
        raise FileNotFoundError(f"WAV не найден: {audio_path}")
    if not text_path.is_file():
        raise FileNotFoundError(f"TXT не найден: {text_path}")
    if audio_path.resolve() == output_path.resolve():
        raise ValueError("Исходный WAV не перезаписывается. Выберите другое имя результата.")
    if language not in LANGUAGES.values():
        raise ValueError(f"Неподдерживаемый язык: {language}")
    LOGGER.info("Input sizes: audio=%d bytes; text=%d bytes", audio_path.stat().st_size, text_path.stat().st_size)

    report(status, "Инициализация библиотек…")
    configure_ffmpeg()
    LOGGER.info("Importing torch")
    import torch
    LOGGER.info("Torch imported: %s", torch.__version__)
    LOGGER.info("Importing stable_whisper")
    import stable_whisper
    LOGGER.info("stable_whisper imported")

    text = text_path.read_text(encoding="utf-8-sig").strip()
    if not text:
        raise ValueError("Текстовый файл пуст.")
    LOGGER.info("Text loaded: %d characters", len(text))

    if getattr(sys, "frozen", False):
        bundled_models = Path(sys.executable).parent / "_internal" / "models"
    else:
        bundled_models = Path(__file__).parent / "models"
    bundled_model = bundled_models / f"{model_name}.pt"
    if bundled_model.is_file():
        model_dir = bundled_models
        LOGGER.info("Using bundled model directory: %s", model_dir)
    else:
        model_dir = Path.home() / ".wav_sentence_marker" / "models"
        model_dir.mkdir(parents=True, exist_ok=True)
    model_path = model_dir / f"{model_name}.pt"
    if model_path.is_file():
        LOGGER.info("Local model found: %s (%d bytes)", model_path, model_path.stat().st_size)
    else:
        LOGGER.warning("Local model is absent; download will be attempted: %s", model_path)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    LOGGER.info("Device: %s; CUDA available: %s", device, torch.cuda.is_available())

    report(status, f"Загрузка модели {model_name}; устройство: {device}…")
    load_started = time.perf_counter()
    LOGGER.info("Calling stable_whisper.load_model")
    stdout_log = LogWriter("model stdout")
    stderr_log = LogWriter("model stderr")
    with redirect_stdout(stdout_log), redirect_stderr(stderr_log):
        model = stable_whisper.load_model(
            model_name, device=device, download_root=str(model_dir)
        )
    stdout_log.flush()
    stderr_log.flush()
    LOGGER.info("Model loaded in %.2f seconds", time.perf_counter() - load_started)

    try:
        report(status, "Выравнивание текста со звуком…")
        align_started = time.perf_counter()
        LOGGER.info("Calling model.align")
        stdout_log = LogWriter("align stdout")
        stderr_log = LogWriter("align stderr")
        with redirect_stdout(stdout_log), redirect_stderr(stderr_log):
            result = model.align(
                str(audio_path), text, language=language,
                regroup=False, verbose=False,
            )
        stdout_log.flush()
        stderr_log.flush()
        if result is None:
            raise RuntimeError("Модель не вернула результат выравнивания.")
        LOGGER.info("Alignment returned in %.2f seconds", time.perf_counter() - align_started)
        markers = alignment_to_markers(result)
        LOGGER.info("Markers extracted: %d", len(markers))
    finally:
        del model
        gc.collect()
        if device == "cuda":
            torch.cuda.empty_cache()
        LOGGER.info("Model released")

    report(status, f"Запись {len(markers)} маркеров…")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    write_marked_wav(audio_path, output_path, markers)
    LOGGER.info("Marked WAV written: %s (%d bytes)", output_path, output_path.stat().st_size)
    sidecars = write_sidecars(
        output_path, markers, audio_path, text_path, language, model_name
    )
    LOGGER.info("Sidecars written: %s", "; ".join(str(path) for path in sidecars))
    LOGGER.info("Processing finished successfully in %.2f seconds", time.perf_counter() - started)
    return markers, sidecars


def run_cli(args: argparse.Namespace) -> int:
    audio = Path(args.audio).expanduser()
    text = Path(args.text).expanduser()
    output = Path(args.output).expanduser() if args.output else audio.with_name(
        f"{audio.stem}_marked.wav"
    )
    if output.exists() and not args.overwrite:
        print(f"Ошибка: файл уже существует: {output}\nДобавьте --overwrite для замены.")
        return 2
    try:
        markers, _ = process(
            audio, text, output, args.language, args.model,
            status=lambda message: print(message, flush=True),
        )
    except Exception as exc:
        LOGGER.exception("CLI processing failed")
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    print(f"Готово: {len(markers)} маркеров\n{output}")
    return 0


def run_gui() -> None:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    LOGGER.info("Starting GUI")
    root = tk.Tk()
    root.title(APP_NAME)
    root.minsize(680, 350)
    root.resizable(True, False)

    main = ttk.Frame(root, padding=16)
    main.pack(fill="both", expand=True)
    main.columnconfigure(1, weight=1)

    audio_var = tk.StringVar()
    text_var = tk.StringVar()
    output_var = tk.StringVar()
    language_var = tk.StringVar(value="Итальянский")
    model_var = tk.StringVar(value="Баланс (base)")
    status_var = tk.StringVar(value="Выберите WAV и TXT. Одно предложение должно заканчиваться знаком . ! ? или …")

    def choose_audio() -> None:
        path = filedialog.askopenfilename(filetypes=[("WAV", "*.wav")])
        if path:
            audio_var.set(path)
            if not output_var.get():
                source = Path(path)
                output_var.set(str(source.with_name(f"{source.stem}_marked.wav")))

    def choose_text() -> None:
        path = filedialog.askopenfilename(filetypes=[("Текст", "*.txt")])
        if path:
            text_var.set(path)

    def choose_output() -> None:
        path = filedialog.asksaveasfilename(defaultextension=".wav", filetypes=[("WAV", "*.wav")])
        if path:
            output_var.set(path)

    def row(label: str, variable, command) -> None:
        index = row.counter
        ttk.Label(main, text=label).grid(row=index, column=0, sticky="w", pady=5)
        ttk.Entry(main, textvariable=variable).grid(row=index, column=1, sticky="ew", padx=8)
        ttk.Button(main, text="…", width=4, command=command).grid(row=index, column=2)
        row.counter += 1
    row.counter = 0

    row("WAV:", audio_var, choose_audio)
    row("Текст:", text_var, choose_text)
    row("Результат:", output_var, choose_output)

    ttk.Label(main, text="Язык:").grid(row=3, column=0, sticky="w", pady=5)
    ttk.Combobox(main, textvariable=language_var, values=list(LANGUAGES), state="readonly").grid(
        row=3, column=1, sticky="ew", padx=8
    )
    ttk.Label(main, text="Модель:").grid(row=4, column=0, sticky="w", pady=5)
    ttk.Combobox(main, textvariable=model_var, values=list(MODELS), state="readonly").grid(
        row=4, column=1, sticky="ew", padx=8
    )

    progress = ttk.Progressbar(main, mode="indeterminate")
    progress.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(16, 6))
    ttk.Label(main, textvariable=status_var, wraplength=640).grid(
        row=6, column=0, columnspan=3, sticky="w", pady=5
    )

    def set_running(running: bool) -> None:
        run_button.config(state="disabled" if running else "normal")
        if running:
            progress.start(12)
        else:
            progress.stop()

    def worker(audio: Path, text: Path, output: Path, language: str, model_name: str) -> None:
        try:
            markers, _ = process(
                audio, text, output, language, model_name,
                status=lambda message: root.after(0, status_var.set, message),
            )
        except Exception as exc:
            details = traceback.format_exc()
            LOGGER.error("Worker failed: %s\n%s", exc, details)
            root.after(0, lambda: finish_error(str(exc)))
        else:
            root.after(0, lambda: finish_success(output, len(markers)))

    def finish_error(message: str) -> None:
        set_running(False)
        status_var.set("Ошибка обработки.")
        messagebox.showerror(APP_NAME, f"{message}\n\nЛог: {LOG_PATH}")

    def finish_success(output: Path, count: int) -> None:
        set_running(False)
        status_var.set(f"Готово: {count} маркеров. {output}")
        LOGGER.info("Success dialog shown")
        messagebox.showinfo(
            APP_NAME,
            f"Готово: {count} маркеров.\n\nWAV: {output}\nJSON, CSV и JSX сохранены рядом.",
        )

    def open_log() -> None:
        LOGGER.info("Open log requested")
        if hasattr(os, "startfile"):
            os.startfile(str(LOG_PATH))
        else:
            import webbrowser
            webbrowser.open(LOG_PATH.as_uri())

    def start() -> None:
        try:
            audio = Path(audio_var.get())
            text = Path(text_var.get())
            output = Path(output_var.get())
            if not audio.is_file() or not text.is_file() or not output.name:
                raise ValueError("Укажите WAV, TXT и файл результата.")
            if audio.resolve() == output.resolve():
                raise ValueError("Исходный WAV не перезаписывается.")
            if output.exists() and not messagebox.askyesno(APP_NAME, "Перезаписать существующий результат?"):
                return
        except Exception as exc:
            LOGGER.warning("Validation failed: %s", exc)
            messagebox.showerror(APP_NAME, str(exc))
            return
        LOGGER.info("Process button clicked")
        set_running(True)
        status_var.set("Подготовка…")
        threading.Thread(
            target=worker,
            args=(audio, text, output, LANGUAGES[language_var.get()], MODELS[model_var.get()]),
            daemon=True,
            name="WavMarkerWorker",
        ).start()

    buttons = ttk.Frame(main)
    buttons.grid(row=7, column=0, columnspan=3, pady=(16, 0))
    run_button = ttk.Button(buttons, text="Обработать", command=start)
    run_button.pack(side="left", padx=5)
    ttk.Button(buttons, text="Открыть лог", command=open_log).pack(side="left", padx=5)
    root.mainloop()
    LOGGER.info("GUI closed")


def main() -> int:
    setup_logging()
    try:
        parser = argparse.ArgumentParser(description=APP_NAME)
        parser.add_argument("--cli", action="store_true")
        parser.add_argument("--audio")
        parser.add_argument("--text")
        parser.add_argument("--output")
        parser.add_argument("--language", choices=LANGUAGES.values(), default="it")
        parser.add_argument("--model", choices=MODELS.values(), default="base")
        parser.add_argument("--overwrite", action="store_true")
        args = parser.parse_args()
        if args.cli:
            if not args.audio or not args.text:
                parser.error("Для CLI укажите --audio и --text")
            return run_cli(args)
        run_gui()
        return 0
    except Exception:
        LOGGER.exception("Unhandled application error")
        raise


if __name__ == "__main__":
    raise SystemExit(main())

"""Tkinter GUI: a form over the same pipeline the CLI runs.

No extra dependencies (tkinter ships with Python on Windows).
Settings persist to ~/.uttsusu/settings.json.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .teacher import DEFAULT_ENGINE_URL

SETTINGS_PATH = Path.home() / ".uttsusu" / "settings.json"

DEFAULTS = {
    "text": "これはテストです",
    "engine_url": DEFAULT_ENGINE_URL,
    "speaker": "",
    "align_engine_dir": "",
    "praat": True,
    "builtin": False,
    "voicebank": "",
    "resampler": "",
    "wavtool": "",
    "out": "out.wav",
    "work_dir": "work",
    "dry_run": False,
    "tempo": "120",
    "transpose": "0",
    "flags": "",
    "vowel_drop_ms": "30",
    "consonant_drop_ms": "20",
}


def default_engine_dir() -> str:
    """OTOcetera's installed MMS+Praat engine folder, if present."""
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidate = Path(local) / "OTOcetera" / "engines" / "otocetera.mms.praat"
        if (candidate / "manifest.json").exists():
            return str(candidate)
    return ""


def load_settings(path: Path = SETTINGS_PATH) -> dict:
    settings = dict(DEFAULTS)
    settings["align_engine_dir"] = default_engine_dir()
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        settings.update({k: v for k, v in saved.items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    return settings


def save_settings(settings: dict, path: Path = SETTINGS_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings, ensure_ascii=False, indent=2),
                    encoding="utf-8")


def parse_speaker_id(value: str) -> str:
    """'123: 名前 / スタイル' or a bare '123' -> '123'."""
    head = value.split(":", 1)[0].strip()
    return head if head.isdigit() else ""


def build_argv(s: dict) -> list[str]:
    argv = ["run",
            "--text", s["text"].strip(),
            "--speaker", parse_speaker_id(s["speaker"]),
            "--engine-url", s["engine_url"].strip() or DEFAULT_ENGINE_URL,
            "--align-engine-dir", s["align_engine_dir"].strip(),
            "--voicebank", s["voicebank"].strip(),
            "--resampler", s["resampler"].strip(),
            "--wavtool", s["wavtool"].strip(),
            "--out", s["out"].strip() or "out.wav",
            "--work-dir", s["work_dir"].strip() or "work",
            "--tempo", s["tempo"].strip() or "120",
            "--transpose", s["transpose"].strip() or "0",
            "--vowel-drop-ms", s["vowel_drop_ms"].strip() or "30",
            "--consonant-drop-ms", s["consonant_drop_ms"].strip() or "20"]
    if s["flags"].strip():
        argv += ["--flags", s["flags"].strip()]
    if s["praat"]:
        argv.append("--praat")
    if s.get("builtin"):
        argv += ["--engine", "builtin"]
    if s["dry_run"]:
        argv.append("--dry-run")
    return argv


def validate(s: dict) -> list[str]:
    missing = []
    if not s["text"].strip():
        missing.append("テキスト")
    if not parse_speaker_id(s["speaker"]):
        missing.append("話者（スタイルID）")
    required = [("align_engine_dir", "解析エンジンフォルダ"),
                ("voicebank", "CVVC音源フォルダ")]
    if not s.get("builtin"):
        required += [("resampler", "resampler"),
                     ("wavtool", "wavtool")]
    for key, label in required:
        if not s[key].strip():
            missing.append(label)
    return missing


def launch() -> int:
    import contextlib
    import queue
    import threading
    import tkinter as tk
    from tkinter import filedialog, ttk

    from . import cli
    from .teacher import AivisSpeechClient

    root = tk.Tk()
    root.title("ウッツス（UTTSUSU）")
    root.geometry("760x780")
    root.minsize(640, 640)

    settings = load_settings()
    vars_ = {k: (tk.BooleanVar(value=v) if isinstance(v, bool)
                 else tk.StringVar(value=v))
             for k, v in settings.items()}
    log_queue: queue.Queue[str] = queue.Queue()

    def collect() -> dict:
        data = {k: var.get() for k, var in vars_.items()}
        data["text"] = text_box.get("1.0", "end").strip()
        return data

    def log(message: str) -> None:
        log_queue.put(message if message.endswith("\n") else message + "\n")

    def poll_log() -> None:
        while True:
            try:
                chunk = log_queue.get_nowait()
            except queue.Empty:
                break
            log_box.configure(state="normal")
            log_box.insert("end", chunk)
            log_box.see("end")
            log_box.configure(state="disabled")
        root.after(100, poll_log)

    main = ttk.Frame(root, padding=10)
    main.pack(fill="both", expand=True)
    main.columnconfigure(1, weight=1)

    row = 0

    def section(title: str) -> None:
        nonlocal row
        ttk.Label(main, text=title,
                  font=("", 10, "bold")).grid(
                      row=row, column=0, columnspan=3, sticky="w",
                      pady=(10, 2))
        row += 1

    def field(label: str, key: str, browse=None) -> ttk.Entry:
        nonlocal row
        ttk.Label(main, text=label).grid(row=row, column=0, sticky="w",
                                         padx=(0, 6), pady=2)
        entry = ttk.Entry(main, textvariable=vars_[key])
        entry.grid(row=row, column=1, sticky="ew", pady=2)
        if browse:
            ttk.Button(main, text="参照…",
                       command=lambda: browse(key)).grid(
                           row=row, column=2, padx=(6, 0), pady=2)
        row += 1
        return entry

    def browse_dir(key: str) -> None:
        chosen = filedialog.askdirectory()
        if chosen:
            vars_[key].set(chosen)

    def browse_file(key: str) -> None:
        chosen = filedialog.askopenfilename(
            filetypes=[("実行ファイル", "*.exe"), ("すべて", "*.*")])
        if chosen:
            vars_[key].set(chosen)

    def browse_save(key: str) -> None:
        chosen = filedialog.asksaveasfilename(
            defaultextension=".wav", filetypes=[("WAV", "*.wav")])
        if chosen:
            vars_[key].set(chosen)

    section("テキスト")
    text_box = tk.Text(main, height=4, wrap="word")
    text_box.insert("1.0", settings["text"])
    text_box.grid(row=row, column=0, columnspan=3, sticky="ew", pady=2)
    row += 1

    section("教師（AivisSpeech）")
    field("エンジンURL", "engine_url")
    ttk.Label(main, text="話者").grid(row=row, column=0, sticky="w",
                                      padx=(0, 6), pady=2)
    speaker_box = ttk.Combobox(main, textvariable=vars_["speaker"])
    speaker_box.grid(row=row, column=1, sticky="ew", pady=2)
    fetch_button = ttk.Button(main, text="一覧取得")
    fetch_button.grid(row=row, column=2, padx=(6, 0), pady=2)
    row += 1

    section("解析")
    field("MMS+Praatエンジン", "align_engine_dir", browse_dir)
    ttk.Checkbutton(main, text="Praat（parselmouth）でF0を推定する",
                    variable=vars_["praat"]).grid(
                        row=row, column=1, sticky="w", pady=2)
    row += 1

    section("音源・レンダラ")
    field("CVVC音源フォルダ", "voicebank", browse_dir)
    field("resampler", "resampler", browse_file)
    field("wavtool", "wavtool", browse_file)
    ttk.Checkbutton(
        main, text="内蔵エンジンを使う（resampler/wavtool不要・実験的）",
        variable=vars_["builtin"]).grid(
            row=row, column=1, sticky="w", pady=2)
    row += 1

    section("出力")
    field("出力WAV", "out", browse_save)
    field("作業フォルダ", "work_dir", browse_dir)

    section("詳細")
    detail = ttk.Frame(main)
    detail.grid(row=row, column=0, columnspan=3, sticky="ew")
    row += 1
    for i, (label, key, width) in enumerate([
            ("移調（半音）", "transpose", 6), ("テンポ", "tempo", 6),
            ("フラグ", "flags", 10),
            ("母音脱落ms", "vowel_drop_ms", 6),
            ("子音脱落ms", "consonant_drop_ms", 6)]):
        ttk.Label(detail, text=label).grid(row=0, column=2 * i,
                                           padx=(0 if i == 0 else 10, 3))
        ttk.Entry(detail, textvariable=vars_[key], width=width).grid(
            row=0, column=2 * i + 1)
    ttk.Checkbutton(main, text="dry-run（レンダリングせずコマンド列だけ表示）",
                    variable=vars_["dry_run"]).grid(
                        row=row, column=1, sticky="w", pady=2)
    row += 1

    run_button = ttk.Button(main, text="実行")
    run_button.grid(row=row, column=0, columnspan=3, sticky="ew",
                    pady=(12, 4))
    row += 1
    status = ttk.Label(main, text="待機中")
    status.grid(row=row, column=0, columnspan=3, sticky="w")
    row += 1

    log_box = tk.Text(main, height=10, wrap="word", state="disabled")
    log_box.grid(row=row, column=0, columnspan=3, sticky="nsew", pady=(4, 0))
    main.rowconfigure(row, weight=1)

    class QueueWriter:
        def write(self, text: str) -> int:
            if text:
                log_queue.put(text)
            return len(text)

        def flush(self) -> None:
            pass

    def fetch_speakers() -> None:
        fetch_button.configure(state="disabled")
        status.configure(text="話者一覧を取得中…")
        url = vars_["engine_url"].get().strip() or DEFAULT_ENGINE_URL

        def work() -> None:
            try:
                items = [f"{style['id']}: {speaker['name']} / {style['name']}"
                         for speaker in AivisSpeechClient(url).speakers()
                         for style in speaker.get("styles", [])]
            except Exception as exc:  # engine not running, etc.
                log(f"話者一覧の取得に失敗: {exc}")
                log("AivisSpeechが起動しているか確認してください。")
                items = []
            root.after(0, lambda: finish_fetch(items))

        def finish_fetch(items: list[str]) -> None:
            if items:
                speaker_box.configure(values=items)
                if not parse_speaker_id(vars_["speaker"].get()):
                    vars_["speaker"].set(items[0])
                log(f"話者を{len(items)}件取得しました。")
            status.configure(text="待機中")
            fetch_button.configure(state="normal")

        threading.Thread(target=work, daemon=True).start()

    def run_pipeline() -> None:
        data = collect()
        missing = validate(data)
        if missing:
            log("未入力: " + "、".join(missing))
            return
        save_settings(data)
        run_button.configure(state="disabled")
        status.configure(text="実行中…（解析エンジンの初回起動は時間がかかります）")
        argv = build_argv(data)
        log("$ uttsusu " + " ".join(argv))

        def work() -> None:
            writer = QueueWriter()
            try:
                with contextlib.redirect_stdout(writer), \
                        contextlib.redirect_stderr(writer):
                    code = cli.main(argv)
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 1
            except Exception as exc:
                log(f"エラー: {exc}")
                code = 1
            root.after(0, lambda: finish_run(code, data))

        def finish_run(code: int, data: dict) -> None:
            if code == 0 and not data["dry_run"]:
                log(f"完了: {data['out']}")
            status.configure(text="待機中" if code == 0 else "エラーで終了")
            run_button.configure(state="normal")

        threading.Thread(target=work, daemon=True).start()

    fetch_button.configure(command=fetch_speakers)
    run_button.configure(command=run_pipeline)
    root.protocol("WM_DELETE_WINDOW",
                  lambda: (save_settings(collect()), root.destroy()))
    poll_log()
    root.mainloop()
    return 0

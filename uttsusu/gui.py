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
    "voicebank": "",
    "resampler": "",
    "wavtool": "",
    "out": "out.wav",
    "work_dir": "work",
    "dry_run": False,
    "tempo": "240",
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
        # 旧デフォルト120のまま保存された設定は、ピッチ追従を細かくする
        # ため240へ移行する（意図的に120へ戻したい場合はGUIで変更可能）。
        if str(settings.get("tempo", "")).strip() == "120":
            settings["tempo"] = "240"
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
            "--tempo", s["tempo"].strip() or "240",
            "--transpose", s["transpose"].strip() or "0",
            "--vowel-drop-ms", s["vowel_drop_ms"].strip() or "30",
            "--consonant-drop-ms", s["consonant_drop_ms"].strip() or "20"]
    if s["flags"].strip():
        argv += ["--flags", s["flags"].strip()]
    if s["praat"]:
        argv.append("--praat")
    if s["dry_run"]:
        argv.append("--dry-run")
    return argv


def validate(s: dict) -> list[str]:
    missing = []
    if not s["text"].strip():
        missing.append("テキスト")
    if not parse_speaker_id(s["speaker"]):
        missing.append("話者（スタイルID）")
    for key, label in [("align_engine_dir", "解析エンジンフォルダ"),
                       ("voicebank", "CVVC音源フォルダ"),
                       ("resampler", "resampler"),
                       ("wavtool", "wavtool")]:
        if not s[key].strip():
            missing.append(label)
    return missing


def load_timeline(work_dir: str) -> dict:
    """notes.json + alignment.json from a finished run."""
    work = Path(work_dir or "work")
    notes_data = json.loads((work / "notes.json").read_text(
        encoding="utf-8"))
    alignment = {"phones": [], "f0": []}
    try:
        alignment = json.loads((work / "alignment.json").read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        pass
    return {"notes": notes_data.get("notes", []),
            "warnings": notes_data.get("warnings", []),
            "phones": alignment.get("phones", []),
            "f0": alignment.get("f0", [])}


_KIND_COLORS = {"CV": "#4a90d9", "VC": "#e8913a", "VV": "#58b368",
                "end": "#9b7ed9", "rest": "#cccccc"}


def show_timeline(root, work_dir: str) -> None:
    """Visual confirmation: teacher phones, notes, preutterance reach,
    crossfade zones and the F0 curve on one time axis."""
    import math
    import tkinter as tk
    from tkinter import ttk
    try:
        data = load_timeline(work_dir)
    except (OSError, ValueError) as exc:
        from tkinter import messagebox
        messagebox.showerror("タイムライン",
                             f"notes.jsonが読めません: {exc}")
        return
    notes, phones, f0 = data["notes"], data["phones"], data["f0"]
    total_ms = max([n["start_ms"] + n["duration_ms"] for n in notes]
                   + [p["end"] * 1000 for p in phones] + [1000])
    win = tk.Toplevel(root)
    win.title("タイムライン確認")
    win.geometry("1100x460")
    scale = tk.DoubleVar(value=0.35)  # px per ms
    info = ttk.Label(win, text="ノートをクリックすると詳細表示。"
                     "薄い部分=先行発声の食い込み、境界の縦線=音素境界、"
                     "下段=教師F0")
    info.pack(anchor="w", padx=6, pady=2)
    bar = ttk.Frame(win)
    bar.pack(fill="x", padx=6)
    ttk.Label(bar, text="拡大").pack(side="left")
    ttk.Scale(bar, from_=0.08, to=1.2, variable=scale,
              command=lambda _v: draw()).pack(side="left", fill="x",
                                              expand=True)
    frame = ttk.Frame(win)
    frame.pack(fill="both", expand=True)
    canvas = tk.Canvas(frame, bg="white")
    hscroll = ttk.Scrollbar(frame, orient="horizontal",
                            command=canvas.xview)
    canvas.configure(xscrollcommand=hscroll.set)
    canvas.pack(fill="both", expand=True)
    hscroll.pack(fill="x")
    detail = ttk.Label(win, text="", wraplength=1080, justify="left")
    detail.pack(anchor="w", padx=6, pady=4)
    note_items: dict[int, dict] = {}

    def draw() -> None:
        canvas.delete("all")
        note_items.clear()
        px = scale.get()
        width = int(total_ms * px) + 80
        canvas.configure(scrollregion=(0, 0, width, 380))
        def x(ms: float) -> float:
            return 40 + ms * px
        # time ruler
        step = 100 if px > 0.2 else 500
        for ms in range(0, int(total_ms) + step, step):
            canvas.create_line(x(ms), 18, x(ms), 330, fill="#eeeeee")
            canvas.create_text(x(ms), 10, text=f"{ms}ms",
                               font=("", 8), fill="#888888")
        # teacher phones
        canvas.create_text(4, 42, text="教師", anchor="w", font=("", 9))
        for p in phones:
            x0, x1 = x(p["start"] * 1000), x(p["end"] * 1000)
            vowel = p["phone"] in "aiueoN"
            canvas.create_rectangle(
                x0, 26, x1, 58,
                fill="#ffe9c9" if vowel else "#d9e8f5",
                outline="#999999")
            if x1 - x0 > 14:
                canvas.create_text((x0 + x1) / 2, 42, text=p["phone"],
                                   font=("", 9))
        # notes with preutterance reach
        canvas.create_text(4, 108, text="ノート", anchor="w",
                           font=("", 9))
        for n in notes:
            x0, x1 = x(n["start_ms"]), x(n["start_ms"]
                                          + n["duration_ms"])
            color = _KIND_COLORS.get(n["kind"], "#aaaaaa")
            pre = n.get("target_pre_ms") or 0
            if pre > 0 and n["kind"] != "rest":
                canvas.create_rectangle(x(n["start_ms"] - pre), 84,
                                        x0, 132, fill=color,
                                        stipple="gray25",
                                        outline=color)
            item = canvas.create_rectangle(x0, 84, x1, 132,
                                           fill=color, outline="#555555")
            note_items[item] = n
            canvas.create_line(x0, 76, x0, 140, fill="#cc0000",
                               width=1)
            label = n["alias"]
            if n.get("dropped"):
                label += " (脱落)"
            elif n.get("devoiced"):
                label += " (無声化)"
            if x1 - x0 > 22:
                canvas.create_text((x0 + x1) / 2, 100, text=label,
                                   font=("", 9), fill="white")
                canvas.create_text((x0 + x1) / 2, 118,
                                   text=f"{n['duration_ms']:.0f}ms",
                                   font=("", 8), fill="white")
        # F0 curve (log scale 60..600Hz)
        canvas.create_text(4, 250, text="F0", anchor="w", font=("", 9))
        canvas.create_rectangle(x(0), 160, x(total_ms), 330,
                               outline="#dddddd")
        pts = []
        for t, hz in f0:
            if hz and hz > 0:
                frac = ((math.log(hz) - math.log(60))
                        / (math.log(600) - math.log(60)))
                pts += [x(t * 1000), 330 - frac * 170]
        if len(pts) >= 4:
            canvas.create_line(*pts, fill="#cc6600", width=1)
        for hz in (100, 200, 400):
            frac = ((math.log(hz) - math.log(60))
                    / (math.log(600) - math.log(60)))
            y = 330 - frac * 170
            canvas.create_text(36, y, text=str(hz), anchor="e",
                               font=("", 8), fill="#888888")

    def on_click(event) -> None:
        item = canvas.find_closest(canvas.canvasx(event.x),
                                   canvas.canvasy(event.y))
        if item and item[0] in note_items:
            n = note_items[item[0]]
            oto = n.get("oto") or {}
            detail.configure(text=(
                f"{n['alias']} [{n['kind']}] 開始{n['start_ms']:.0f}ms "
                f"長さ{n['duration_ms']:.0f}ms "
                f"目標先行発声{n.get('target_pre_ms', 0):.0f}ms "
                f"Velocity{n['velocity']:.0f} "
                f"Intensity{n['intensity']:.0f} "
                f"oto先行{oto.get('preutterance', '-')} "
                f"オーバーラップ{oto.get('overlap', '-')} "
                f"固定{oto.get('consonant', '-')} "
                + " ".join(n.get("warnings", []))))
    canvas.bind("<Button-1>", on_click)
    draw()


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
    run_button.grid(row=row, column=0, columnspan=2, sticky="ew",
                    pady=(12, 4))
    timeline_button = ttk.Button(
        main, text="タイムライン表示",
        command=lambda: show_timeline(
            root, vars_["work_dir"].get().strip() or "work"))
    timeline_button.grid(row=row, column=2, sticky="ew",
                         pady=(12, 4), padx=(6, 0))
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
                show_timeline(root, data["work_dir"])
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

"""CLI: one pipeline, every stage inspectable as JSON in --work-dir."""
from __future__ import annotations

import argparse
import json
import shlex
import sys
from pathlib import Path

from .align import (EngineAligner, load_alignment_json,
                    energy_track, refine_silence, wav_duration)
from .notes import NoteConfig, Voicebank, build_notes
from .phonemes import moras_from_kana, moras_from_query
from .pitch import F0Track, f0_with_praat, load_f0
from .render import build_commands, execute, format_commands
from .teacher import DEFAULT_ENGINE_URL, AivisSpeechClient


def _write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                    encoding="utf-8")


def _add_note_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--tempo", type=float, default=120.0)
    p.add_argument("--transpose", type=int, default=0)
    p.add_argument("--flags", default="")
    p.add_argument("--vowel-drop-ms", type=float, default=30.0)
    p.add_argument("--consonant-drop-ms", type=float, default=20.0)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="uttsusu",
        description="AivisSpeechの演技をCVVC音源で再演する試作")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("gui", help="GUIを開く")

    p = sub.add_parser("doctor",
                       help="実機確認の事前チェック（既定はGUI保存設定）")
    p.add_argument("--engine-url", help="AivisSpeech Engine URL")
    p.add_argument("--speaker", help="AivisSpeechのスタイルID")
    p.add_argument("--align-engine-dir",
                   help="MMS+Praatエンジンフォルダ")
    p.add_argument("--voicebank", help="CVVC音源フォルダ")
    p.add_argument("--resampler")
    p.add_argument("--wavtool")

    p = sub.add_parser("speakers", help="AivisSpeechの話者一覧")
    p.add_argument("--engine-url", default=DEFAULT_ENGINE_URL)

    p = sub.add_parser("run", help="テキストから音声まで一本通す")
    p.add_argument("--text", help="読み上げる文（教師生成時）")
    p.add_argument("--speaker", type=int, help="AivisSpeechのスタイルID")
    p.add_argument("--engine-url", default=DEFAULT_ENGINE_URL)
    p.add_argument("--teacher-wav", help="生成済み教師WAV（--textの代わり）")
    p.add_argument("--query-json", help="生成済みaudio_query JSON")
    p.add_argument("--kana", help="かな読み（queryの代わり）")
    p.add_argument("--alignment-json",
                   help="音素区間JSON（エンジン解析の代わり）")
    p.add_argument("--align-engine-dir",
                   help="MMS+Praatエンジンフォルダ（manifest.jsonのある場所）")
    p.add_argument("--align-engine-cmd",
                   help="解析エンジンの起動コマンド")
    p.add_argument("--f0-json", help="F0 JSON/CSV（Praat解析の代わり）")
    p.add_argument("--praat", action="store_true",
                   help="parselmouthでF0を推定する")
    p.add_argument("--voicebank", required=True, help="CVVC音源フォルダ")
    p.add_argument("--engine", choices=("resampler", "builtin"),
                   default="resampler",
                   help="builtin=内蔵エンジン（resampler/wavtool不要）")
    p.add_argument("--resampler")
    p.add_argument("--wavtool")
    p.add_argument("--out", required=True, help="出力WAV")
    p.add_argument("--work-dir", default="work",
                   help="中間JSON・キャッシュの置き場所")
    p.add_argument("--dry-run", action="store_true",
                   help="レンダリングせずコマンド列だけ出す")
    _add_note_options(p)

    args = parser.parse_args(argv)
    if args.command == "gui":
        from .gui import launch
        return launch()
    if args.command == "doctor":
        from .doctor import format_checks, run_checks
        from .gui import load_settings
        settings = load_settings()
        for key in ("engine_url", "speaker", "align_engine_dir",
                    "voicebank", "resampler", "wavtool"):
            value = getattr(args, key)
            if value:
                settings[key] = value
        checks = run_checks(settings)
        print(format_checks(checks))
        return 1 if any(status == "ng" for status, _, _ in checks) else 0
    if args.command == "speakers":
        client = AivisSpeechClient(args.engine_url)
        for speaker in client.speakers():
            for style in speaker.get("styles", []):
                print(f"{style['id']}\t{speaker['name']} / {style['name']}")
        return 0

    work = Path(args.work_dir)
    work.mkdir(parents=True, exist_ok=True)

    # 1. Teacher
    if args.teacher_wav:
        teacher_wav = Path(args.teacher_wav)
        query = (json.loads(Path(args.query_json).read_text(encoding="utf-8"))
                 if args.query_json else None)
    else:
        if not args.text or args.speaker is None:
            parser.error("--textと--speaker、または--teacher-wavが必要です")
        client = AivisSpeechClient(args.engine_url)
        wav_bytes, query = client.synthesize(args.text, args.speaker)
        teacher_wav = work / "teacher.wav"
        teacher_wav.write_bytes(wav_bytes)
        _write_json(work / "query.json", query)

    # 2. Expected moras
    if query is not None:
        moras = moras_from_query(query)
    elif args.kana:
        moras = moras_from_kana(args.kana)
    else:
        parser.error("--query-jsonか--kanaが必要です")
    _write_json(work / "moras.json", [m.to_dict() for m in moras])

    # 3. Alignment (+ F0)
    if args.alignment_json:
        alignment = load_alignment_json(args.alignment_json)
    elif args.align_engine_dir or args.align_engine_cmd:
        aligner = EngineAligner(
            engine_dir=args.align_engine_dir,
            command=shlex.split(args.align_engine_cmd)
            if args.align_engine_cmd else None)
        alignment = aligner.align(teacher_wav, moras)
    else:
        parser.error("--alignment-jsonか--align-engine-dirが必要です")
    try:
        alignment["phones"] = refine_silence(teacher_wav,
                                             alignment["phones"])
    except Exception as exc:  # timing refinement is best-effort
        print(f"警告: 無音区間の精密化に失敗: {exc}", file=sys.stderr)
    f0: F0Track = alignment["f0"]
    if args.f0_json:
        f0 = load_f0(args.f0_json)
    elif args.praat:
        f0 = f0_with_praat(teacher_wav)
    _write_json(work / "alignment.json",
                {"phones": alignment["phones"], "f0": f0.to_list()})

    # 4. Notes
    vb = Voicebank.load(args.voicebank)
    cfg = NoteConfig(tempo=args.tempo, transpose=args.transpose,
                     flags=args.flags, vowel_drop_ms=args.vowel_drop_ms,
                     consonant_drop_ms=args.consonant_drop_ms)
    notes, warnings = build_notes(
        moras, alignment["phones"], f0, vb, cfg,
        total_duration_s=wav_duration(teacher_wav),
        energy=energy_track(teacher_wav))
    _write_json(work / "notes.json",
                {"voicebank": vb.name, "warnings": warnings,
                 "notes": [n.to_dict() for n in notes]})
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    for note in notes:
        for warning in note.warnings:
            print(f"warning: {warning}", file=sys.stderr)

    # 5. Render
    if args.engine == "builtin":
        from .builtin import render_builtin
        if args.dry_run:
            print("builtin engine (dry-run)")
            return 0
        for line in render_builtin(notes, Path(args.out),
                                   tempo=cfg.tempo):
            print(line)
        print(f"出力しました: {args.out}（中間ファイル: {work}/）")
        return 0
    if not args.resampler or not args.wavtool:
        parser.error("--engine resampler には --resampler と "
                     "--wavtool が必要です")
    commands = build_commands(notes, vb, args.resampler, args.wavtool,
                              args.out, work / "cache", cfg)
    (work / "commands.txt").write_text(format_commands(commands) + "\n",
                                       encoding="utf-8")
    if args.dry_run:
        print(format_commands(commands))
        return 0
    execute(commands, work / "cache", args.out)
    print(f"出力しました: {args.out}（中間ファイル: {work}/）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

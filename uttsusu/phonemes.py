"""Expected phoneme sequence from an AivisSpeech audio_query or kana text."""
from __future__ import annotations

from dataclasses import asdict, dataclass

VOICELESS = {"k", "ky", "s", "sh", "t", "ch", "ts", "h", "hy", "f", "p", "py"}
VOWELS = set("aiueo")


@dataclass
class Mora:
    text: str                 # kana, e.g. "か" / "きゃ" / "ん"
    consonant: str | None     # e.g. "k", "sh"; None for vowel-only moras
    vowel: str | None         # a/i/u/e/o; None for ん・っ・pause
    kind: str                 # V / CV / N / Q / rest
    phrase: int = 0
    devoiced: bool = False            # query already marks it devoiced
    devoicing_candidate: bool = False  # i/u in a devoicing environment

    def to_dict(self) -> dict:
        return asdict(self)


def _kind(text: str, consonant: str | None, vowel: str | None) -> str:
    if text in ("ん", "ン"):
        return "N"
    if text in ("っ", "ッ"):
        return "Q"
    return "CV" if consonant else "V"


def moras_from_query(query: dict) -> list[Mora]:
    """accent_phrases[].moras (+ pause_mora) -> Mora list.

    AivisSpeech returns consonant/vowel per mora (lengths/pitch are dummy
    zeros, so timing must come from audio analysis, not the query).
    An uppercase vowel (VOICEVOX convention) means devoiced.
    """
    moras: list[Mora] = []
    for phrase_idx, phrase in enumerate(query.get("accent_phrases", [])):
        for m in phrase.get("moras", []):
            # Query mora text is katakana; oto.ini aliases are usually
            # hiragana, so normalize (keeping the long-vowel mark).
            text = "".join(
                chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c
                for c in m.get("text", ""))
            consonant = m.get("consonant") or None
            vowel_raw = m.get("vowel") or None
            if text in "、。,.!?！？…・「」『』" or vowel_raw == "pau":
                # AivisSpeech can return punctuation as a mora (e.g. ","
                # with vowel "a"); it is a pause, not a vowel note.
                moras.append(Mora("", None, None, "rest", phrase_idx))
                continue
            devoiced = bool(vowel_raw and vowel_raw.isupper())
            vowel = vowel_raw.lower() if vowel_raw else None
            if vowel not in VOWELS:
                vowel = None
            kind = _kind(text, consonant, vowel)
            if kind == "N":
                # Keep vowel="N" so the next VC can use an n-prefix alias.
                consonant, vowel = "N", "N"
            if kind == "Q":
                consonant, vowel = "cl", None
            moras.append(Mora(text, consonant, vowel, kind,
                              phrase_idx, devoiced))
        if phrase.get("pause_mora"):
            moras.append(Mora("", None, None, "rest", phrase_idx))
    _mark_devoicing_candidates(moras)
    return moras


def _mark_devoicing_candidates(moras: list[Mora]) -> None:
    """i/u between voiceless consonants, or after one at a phrase end."""
    for i, mora in enumerate(moras):
        if mora.vowel not in ("i", "u") or mora.consonant not in VOICELESS:
            continue
        nxt = moras[i + 1] if i + 1 < len(moras) else None
        if nxt is None or nxt.kind == "rest" or nxt.consonant in VOICELESS:
            mora.devoicing_candidate = True


# --- kana fallback -------------------------------------------------------
_ROWS = {
    "": "あいうえお", "k": "かきくけこ", "s": "さしすせそ",
    "t": "たちつてと", "n": "なにぬねの", "h": "はひふへほ",
    "m": "まみむめも", "y": "やゆよ", "r": "らりるれろ", "w": "わを",
    "g": "がぎぐげご", "z": "ざじずぜぞ", "d": "だぢづでど",
    "b": "ばびぶべぼ", "p": "ぱぴぷぺぽ",
}
_KANA: dict[str, tuple[str | None, str]] = {}
for _cons, _row in _ROWS.items():
    _vowels = "aiueo" if len(_row) == 5 else "auo"
    for _ch, _v in zip(_row, _vowels):
        _KANA[_ch] = (_cons or None, _v)
_KANA.update({"し": ("sh", "i"), "ち": ("ch", "i"), "つ": ("ts", "u"),
              "ふ": ("f", "u"), "じ": ("j", "i"), "ぢ": ("j", "i"),
              "づ": ("z", "u"), "を": (None, "o")})
_SMALL = {"ゃ": "a", "ゅ": "u", "ょ": "o", "ぁ": "a", "ぃ": "i",
          "ぅ": "u", "ぇ": "e", "ぉ": "o"}
_PAUSES = set("、。,.!?！？\n")


def moras_from_kana(text: str) -> list[Mora]:
    moras: list[Mora] = []
    phrase = 0
    for ch in text:
        ch = chr(ord(ch) - 0x60) if "ァ" <= ch <= "ヶ" else ch
        if ch in " 　\t":
            continue
        if ch in _PAUSES:
            moras.append(Mora("", None, None, "rest", phrase))
            phrase += 1
        elif ch == "ー" and moras and moras[-1].vowel:
            v = moras[-1].vowel
            moras.append(Mora("あいうえお"["aiueo".index(v)], None, v, "V", phrase))
        elif ch in _SMALL and moras and moras[-1].kind == "CV":
            m = moras[-1]
            m.text += ch
            if ch in "ゃゅょ" and m.consonant and not m.consonant.endswith("y"):
                m.consonant = {"sh": "sh", "ch": "ch", "j": "j"}.get(
                    m.consonant, m.consonant + "y")
            m.vowel = _SMALL[ch]
        elif ch == "ん":
            moras.append(Mora("ん", "N", "N", "N", phrase))
        elif ch == "っ":
            moras.append(Mora("っ", "cl", None, "Q", phrase))
        elif ch in _KANA:
            cons, vow = _KANA[ch]
            moras.append(Mora(ch, cons, vow, "CV" if cons else "V", phrase))
        else:
            raise ValueError(f"かなとして読めません: {ch!r} "
                             "(漢字はaudio_query経由で渡してください)")
    _mark_devoicing_candidates(moras)
    return moras


def expected_phones(moras: list[Mora]) -> list[dict]:
    """Flat C/V phone sequence the aligner should find, in order."""
    phones = []
    for i, mora in enumerate(moras):
        if mora.kind == "rest":
            continue
        if mora.kind == "CV":
            phones.append({"phone": mora.consonant, "role": "C",
                           "mora": i, "text": mora.text})
            phones.append({"phone": mora.vowel, "role": "V",
                           "mora": i, "text": mora.text})
        elif mora.kind == "V":
            phones.append({"phone": mora.vowel, "role": "V",
                           "mora": i, "text": mora.text})
        elif mora.kind == "N":
            phones.append({"phone": "N", "role": "V",
                           "mora": i, "text": mora.text})
        elif mora.kind == "Q":
            phones.append({"phone": "cl", "role": "C",
                           "mora": i, "text": mora.text})
    return phones

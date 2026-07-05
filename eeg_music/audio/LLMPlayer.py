"""LLM-driven ABC notation player.

The public `play(text)` method sends a user prompt to an OpenAI-compatible API,
expects ABC notation back, converts it to note events, and plays those events
through the existing NodePlayer.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass
from fractions import Fraction

from openai import OpenAI

from eeg_music.audio.NodePlayer import NodePlayer


NOTE_RE = re.compile(r"(?P<acc>\^\^|\^|__|_|=)?(?P<note>[A-Ga-g])(?P<oct>[,']*)(?P<len>\d*(?:/\d*)?)")
REST_RE = re.compile(r"z(?P<len>\d*(?:/\d*)?)", re.IGNORECASE)

SEMITONES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
ACCIDENTALS = {"^^": 2, "^": 1, "__": -2, "_": -1, "=": 0, None: 0}
DEFAULT_OPENAI_BASE_URL = "http://127.0.0.1:8001/v1"
DEFAULT_OPENAI_API_KEY = "not-needed"
DEFAULT_OPENAI_MODEL = "eeg-music-llm"
DEFAULT_SYSTEM_PROMPT = "Generate a compact ABC notation melody. Output ABC only."


@dataclass(frozen=True)
class NoteEvent:
    freq: float | None
    duration: float
    token: str


def midi_to_freq(midi_note: int) -> float:
    return 440.0 * (2 ** ((midi_note - 69) / 12))


def length_to_multiplier(value: str) -> float:
    if not value:
        return 1.0
    if "/" not in value:
        return float(int(value))
    if value == "/":
        return 0.5
    if value.startswith("/"):
        return 1.0 / float(int(value[1:]))
    if value.endswith("/"):
        return float(int(value[:-1])) / 2.0
    return float(Fraction(value))


def abc_note_to_freq(match: re.Match[str]) -> float:
    note = match.group("note")
    octave_marks = match.group("oct") or ""

    base_octave = 5 if note.islower() else 4
    octave = base_octave + octave_marks.count("'") - octave_marks.count(",")
    semitone = SEMITONES[note.upper()] + ACCIDENTALS[match.group("acc")]
    midi_note = (octave + 1) * 12 + semitone
    return midi_to_freq(midi_note)


def strip_abc_header_and_comments(abc_text: str) -> str:
    body_lines = []
    in_body = False
    for line in abc_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("%"):
            continue
        if re.match(r"^[A-Za-z]:", stripped):
            if stripped.startswith("K:"):
                in_body = True
            continue
        if in_body:
            body_lines.append(stripped)
    return " ".join(body_lines) if body_lines else abc_text


def iter_abc_events(
    abc_text: str,
    base_duration: float = 0.35,
    max_notes: int = 64,
) -> list[NoteEvent]:
    """Parse a compact subset of ABC into playable note/rest events.

    music21 handles more ABC syntax, but this fallback is deliberately small and
    predictable for real-time LLM output.
    """
    body = strip_abc_header_and_comments(abc_text)
    events: list[NoteEvent] = []
    index = 0
    while index < len(body) and len(events) < max_notes:
        note_match = NOTE_RE.match(body, index)
        if note_match:
            token = note_match.group(0)
            events.append(
                NoteEvent(
                    freq=abc_note_to_freq(note_match),
                    duration=base_duration * length_to_multiplier(note_match.group("len")),
                    token=token,
                )
            )
            index = note_match.end()
            continue

        rest_match = REST_RE.match(body, index)
        if rest_match:
            token = rest_match.group(0)
            events.append(
                NoteEvent(
                    freq=None,
                    duration=base_duration * length_to_multiplier(rest_match.group("len")),
                    token=token,
                )
            )
            index = rest_match.end()
            continue

        index += 1

    return events


class LLMPlayer:
    """Generate ABC notation with an LLM and play it through NodePlayer."""

    def __init__(
        self,
        openai_client: OpenAI | None = None,
        node_player: NodePlayer | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str = DEFAULT_OPENAI_MODEL,
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
        max_new_tokens: int = 120,
        temperature: float = 0.2,
        instrument: str = "piano",
        base_duration: float = 0.35,
        max_notes: int = 64,
        intensity: float = 0.75,
    ):
        self.openai_client = openai_client or OpenAI(
            base_url=base_url or os.getenv("EEG_MUSIC_LLM_BASE_URL", DEFAULT_OPENAI_BASE_URL),
            api_key=api_key or os.getenv("EEG_MUSIC_LLM_API_KEY", DEFAULT_OPENAI_API_KEY),
        )
        self.model = model
        self.system_prompt = system_prompt
        self.max_new_tokens = max_new_tokens
        self.temperature = temperature
        self.node_player = node_player or NodePlayer()
        self.instrument = instrument
        self.base_duration = base_duration
        self.max_notes = max_notes
        self.intensity = intensity

    def generate(self, text: str) -> str:
        response = self.openai_client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": self.system_prompt},
                {"role": "user", "content": text},
            ],
            max_tokens=self.max_new_tokens,
            temperature=self.temperature,
        )
        content = response.choices[0].message.content
        return content.strip() if content else ""

    def parse(self, abc_text: str) -> list[NoteEvent]:
        return iter_abc_events(
            abc_text,
            base_duration=self.base_duration,
            max_notes=self.max_notes,
        )

    def play_abc(self, abc_text: str) -> list[NoteEvent]:
        events = self.parse(abc_text)
        if not events:
            print("No playable notes found in LLM output.")
            return []

        print(f"Playing {len(events)} events")
        for index, event in enumerate(events):
            if event.freq is None:
                print(f"  {index + 1:02d}: rest {event.token} dur={event.duration:.2f}s")
                import time

                time.sleep(event.duration)
                continue

            print(
                f"  {index + 1:02d}: {event.token:4s} "
                f"{event.freq:7.2f}Hz dur={event.duration:.2f}s"
            )
            # TODO: 这里要研究abc的演奏方法（实时）abc其实的输出是一个谱子，但是这个谱子的乐器要自己选
            self.node_player.play_note(
                event.freq,
                duration=event.duration,
                instrument=self.instrument,
                intensity=self.intensity,
                wait=True,
            )
        return events

    def play(self, text: str) -> str:
        abc_text = self.generate(text)
        print("\n--- LLM ABC output ---")
        print(abc_text)
        print("--- playback ---")
        self.play_abc(abc_text)
        return abc_text


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate and play ABC from an LLM")
    parser.add_argument("--base-url", default=os.getenv("EEG_MUSIC_LLM_BASE_URL", DEFAULT_OPENAI_BASE_URL))
    parser.add_argument("--api-key", default=os.getenv("EEG_MUSIC_LLM_API_KEY", DEFAULT_OPENAI_API_KEY))
    parser.add_argument("--model", default=DEFAULT_OPENAI_MODEL)
    parser.add_argument("--system-prompt", default=DEFAULT_SYSTEM_PROMPT)
    parser.add_argument("--instrument", default="piano")
    parser.add_argument("--max-new-tokens", type=int, default=120)
    parser.add_argument("--temperature", type=float, default=0.2)
    parser.add_argument("--max-notes", type=int, default=48)
    parser.add_argument("--base-duration", type=float, default=0.35)
    parser.add_argument("--prompt", default=None)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    player = LLMPlayer(
        base_url=args.base_url,
        api_key=args.api_key,
        model=args.model,
        system_prompt=args.system_prompt,
        max_new_tokens=args.max_new_tokens,
        temperature=args.temperature,
        instrument=args.instrument,
        base_duration=args.base_duration,
        max_notes=args.max_notes,
    )

    if args.prompt:
        player.play(args.prompt)
        return 0

    print("Enter a prompt to generate and play. Use Ctrl-D or /exit to quit.")
    while True:
        try:
            text = input("\nuser> ").strip()
        except EOFError:
            print()
            return 0
        if not text:
            continue
        if text in {"/exit", "/quit"}:
            return 0
        player.play(text)


if __name__ == "__main__":
    sys.exit(main())

"""Build ABC-notation SFT data for music-token LoRA training.

The first supported source is the Nottingham ABC corpus. It is small enough for
quick iteration and already uses a text format that language models can emit
directly.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import shutil
import sys
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path


DEFAULT_DATA_DIR = Path("data/abc_notation")
DEFAULT_URLS = [
    "https://ifdo.ca/~seymour/nottingham/nottingham_database.zip",
    "https://abc.sourceforge.net/NMD/nmd.zip",
]

PROMPTS = [
    "Generate an ABC notation tune for a simple melody.",
    "Write a short ABC notation melody that can be converted to MIDI.",
    "Create a playable ABC notation tune with meter, default note length, key, and body.",
    "Generate a folk-style ABC notation sequence.",
    "Write ABC notation for a compact monophonic melody.",
]


@dataclass(frozen=True)
class AbcTune:
    source_path: str
    text: str
    title: str
    meter: str
    key: str


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Download/build ABC SFT data")
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    parser.add_argument("--url", action="append", default=[],
                        help="Dataset URL. Can be passed multiple times.")
    parser.add_argument("--max-tunes", type=int, default=0,
                        help="Optional cap for fast debugging. 0 means all.")
    parser.add_argument("--val-ratio", type=float, default=0.05)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--force-download", action="store_true")
    parser.add_argument("--force-build", action="store_true")
    return parser.parse_args()


def download_file(urls: list[str], target: Path, force: bool = False) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and not force:
        return target

    last_error: Exception | None = None
    for url in urls:
        try:
            print(f"Downloading ABC dataset from {url}")
            urllib.request.urlretrieve(url, target)
            return target
        except Exception as exc:  # pragma: no cover - depends on network source
            last_error = exc
            print(f"Download failed: {url}: {exc}")

    raise RuntimeError(f"Could not download ABC dataset. Last error: {last_error}")


def extract_archive(archive_path: Path, extract_dir: Path, force: bool = False) -> Path:
    if extract_dir.exists() and force:
        shutil.rmtree(extract_dir)
    if extract_dir.exists() and any(extract_dir.rglob("*.abc")):
        return extract_dir

    extract_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive_path) as archive:
        archive.extractall(extract_dir)
    return extract_dir


def split_abc_tunes(text: str) -> list[str]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    chunks: list[list[str]] = []
    current: list[str] = []

    for line in lines:
        if line.startswith("X:") and current:
            chunks.append(current)
            current = [line]
        elif current or line.startswith("X:"):
            current.append(line)

    if current:
        chunks.append(current)

    return ["\n".join(chunk).strip() for chunk in chunks if "\nK:" in "\n".join(chunk)]


def _field(tune: str, field_name: str, default: str = "") -> str:
    match = re.search(rf"^{re.escape(field_name)}:(.*)$", tune, flags=re.MULTILINE)
    return match.group(1).strip() if match else default


def normalize_abc_tune(tune: str) -> str:
    lines = [line.rstrip() for line in tune.splitlines()]
    lines = [line for line in lines if line and not line.startswith("%%")]
    return "\n".join(lines).strip()


def load_tunes(extract_dir: Path, max_tunes: int = 0) -> list[AbcTune]:
    tunes: list[AbcTune] = []
    seen: set[str] = set()

    for abc_path in sorted(extract_dir.rglob("*.abc")):
        try:
            text = abc_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        for raw_tune in split_abc_tunes(text):
            normalized = normalize_abc_tune(raw_tune)
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            tunes.append(
                AbcTune(
                    source_path=str(abc_path),
                    text=normalized,
                    title=_field(normalized, "T", "Untitled"),
                    meter=_field(normalized, "M", "unknown"),
                    key=_field(normalized, "K", "unknown"),
                )
            )
            if max_tunes and len(tunes) >= max_tunes:
                return tunes

    return tunes


def build_prompt(tune: AbcTune, rng: random.Random) -> str:
    prompt = rng.choice(PROMPTS)
    details = []
    if tune.meter != "unknown":
        details.append(f"meter {tune.meter}")
    if tune.key != "unknown":
        details.append(f"key {tune.key}")
    if details:
        prompt += " Use " + " and ".join(details) + "."
    return prompt


def to_sft_record(tune: AbcTune, rng: random.Random) -> dict[str, str]:
    prompt = build_prompt(tune, rng)
    return {
        "text": (
            "<|user|>\n"
            f"{prompt}\n"
            "<|assistant|>\n"
            f"{tune.text}"
        ),
        "prompt": prompt,
        "response": tune.text,
        "source_path": tune.source_path,
        "title": tune.title,
        "meter": tune.meter,
        "key": tune.key,
    }


def write_jsonl(records: list[dict[str, str]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as file:
        for record in records:
            file.write(json.dumps(record, ensure_ascii=False) + "\n")


def build_dataset(data_dir: Path, urls: list[str], args: argparse.Namespace) -> None:
    archive_path = data_dir / "raw" / "abc_dataset.zip"
    extract_dir = data_dir / "raw" / "extracted"
    train_path = data_dir / "sft_train.jsonl"
    val_path = data_dir / "sft_val.jsonl"

    if train_path.exists() and val_path.exists() and not args.force_build:
        print(f"Dataset already exists: {train_path}, {val_path}")
        return

    download_file(urls, archive_path, force=args.force_download)
    extract_archive(archive_path, extract_dir, force=args.force_download)

    tunes = load_tunes(extract_dir, max_tunes=args.max_tunes)
    if not tunes:
        raise RuntimeError(f"No ABC tunes found under {extract_dir}")

    rng = random.Random(args.seed)
    rng.shuffle(tunes)

    records = [to_sft_record(tune, rng) for tune in tunes]
    val_size = max(1, int(len(records) * args.val_ratio)) if len(records) > 1 else 0
    val_records = records[:val_size]
    train_records = records[val_size:]

    write_jsonl(train_records, train_path)
    write_jsonl(val_records, val_path)

    manifest = {
        "source_urls": urls,
        "num_tunes": len(tunes),
        "num_train": len(train_records),
        "num_val": len(val_records),
        "format": "jsonl with text/prompt/response fields",
    }
    (data_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    print(f"Wrote train: {train_path} ({len(train_records)} records)")
    print(f"Wrote val:   {val_path} ({len(val_records)} records)")
    print(f"Wrote manifest: {data_dir / 'manifest.json'}")


def main() -> int:
    args = parse_args()
    data_dir = Path(args.data_dir)
    urls = args.url or DEFAULT_URLS

    try:
        build_dataset(data_dir, urls, args)
    except Exception as exc:
        print(f"Failed to build ABC dataset: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Reusable LLM loader for ABC/music-token generation.

Example:
uv run python -m eeg_music.llm.llm_loader \
    --model-name Qwen/Qwen3.5-0.8B-Base \
    --adapter-path data/models/qwen35_0_8b_abc_lora

uv run python -m eeg_music.llm.llm_loader \
    --model-name Qwen/Qwen3.5-2B-Base \
    --adapter-path data/models/qwen35_2b_abc_lora
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer


DEFAULT_MODEL = "Qwen/Qwen3.5-0.8B-Base"
DEFAULT_ADAPTER = "data/models/qwen35_0_8b_abc_lora"
DEFAULT_HF_ENDPOINT = "https://hf-mirror.com"


@dataclass
class LLMLoaderConfig:
    model_name: str = DEFAULT_MODEL
    adapter_path: str | None = DEFAULT_ADAPTER
    system_prefix: str = "Generate a compact ABC notation melody. Output ABC only."
    max_new_tokens: int = 160
    temperature: float = 0.2
    top_p: float = 0.9
    top_k: int = 40
    repetition_penalty: float = 1.05
    seed: int = 42
    hf_endpoint: str = DEFAULT_HF_ENDPOINT
    use_hf_endpoint_default: bool = True
    cpu: bool = False
    merge_adapter: bool = False


def setup_hf_endpoint(
    hf_endpoint: str = DEFAULT_HF_ENDPOINT,
    use_default: bool = True,
) -> None:
    if not use_default:
        return
    if "HF_ENDPOINT" not in os.environ and hf_endpoint:
        os.environ["HF_ENDPOINT"] = hf_endpoint



def resolve_dtype() -> torch.dtype:
    if not torch.cuda.is_available():
        return torch.float32
    if torch.cuda.is_bf16_supported():
        return torch.bfloat16
    return torch.float16


def module_device(model) -> torch.device:
    return next(model.parameters()).device


class LLMLoader:
    """Load a base LLM plus optional LoRA adapter and generate text."""

    def __init__(self, config: LLMLoaderConfig | None = None):
        self.config = config or LLMLoaderConfig()
        setup_hf_endpoint(
            self.config.hf_endpoint,
            use_default=self.config.use_hf_endpoint_default,
        )
        torch.manual_seed(self.config.seed)

        started = time.perf_counter()
        self.model, self.tokenizer = self._load_model()
        self.load_seconds = time.perf_counter() - started
        print(f"LLM loaded in {self.load_seconds:.2f}s on {module_device(self.model)}")

    def _load_model(self):
        tokenizer = AutoTokenizer.from_pretrained(
            self.config.model_name,
            trust_remote_code=True,
        )
        if tokenizer.pad_token is None:
            tokenizer.pad_token = tokenizer.eos_token

        model = AutoModelForCausalLM.from_pretrained(
            self.config.model_name,
            dtype=resolve_dtype(),
            device_map=None if self.config.cpu else "auto",
            trust_remote_code=True,
        )

        if self.config.adapter_path:
            adapter_path = Path(self.config.adapter_path)
            if not adapter_path.exists():
                raise FileNotFoundError(
                    f"LoRA adapter not found: {adapter_path}. "
                    "Use adapter_path=None to test the base model."
                )
            model = PeftModel.from_pretrained(model, str(adapter_path))
            if self.config.merge_adapter:
                model = model.merge_and_unload()

        model.eval()
        if self.config.cpu:
            model.to("cpu")

        return model, tokenizer

    def format_prompt(self, text: str) -> str:
        text = text.strip()
        if self.config.system_prefix:
            text = f"{self.config.system_prefix.strip()}\n{text}"
        return f"<|user|>\n{text}\n<|assistant|>\n"

    def generate(
        self,
        text: str,
        max_new_tokens: int | None = None,
        temperature: float | None = None,
        return_metrics: bool = False,
    ):
        prompt = self.format_prompt(text)
        inputs = self.tokenizer(prompt, return_tensors="pt")
        device = module_device(self.model)
        inputs = {key: value.to(device) for key, value in inputs.items()}

        temp = self.config.temperature if temperature is None else temperature
        started = time.perf_counter()
        with torch.inference_mode():
            output_ids = self.model.generate(
                **inputs,
                max_new_tokens=max_new_tokens or self.config.max_new_tokens,
                do_sample=temp > 0,
                temperature=temp,
                top_p=self.config.top_p,
                top_k=self.config.top_k,
                repetition_penalty=self.config.repetition_penalty,
                pad_token_id=self.tokenizer.pad_token_id,
                eos_token_id=self.tokenizer.eos_token_id,
                use_cache=True,
            )
        if torch.cuda.is_available():
            torch.cuda.synchronize()
        seconds = time.perf_counter() - started

        generated_ids = output_ids[0, inputs["input_ids"].shape[-1]:]
        output = self.tokenizer.decode(
            generated_ids,
            skip_special_tokens=True,
        ).strip()
        tokens = int(generated_ids.numel())
        metrics = {
            "seconds": seconds,
            "tokens": tokens,
            "tokens_per_second": tokens / seconds if seconds > 0 else 0.0,
        }
        if return_metrics:
            return output, metrics
        return output


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Load/test ABC LoRA model")
    parser.add_argument("--model-name", default=DEFAULT_MODEL)
    parser.add_argument("--adapter-path", default=DEFAULT_ADAPTER,
                        help="LoRA adapter path. Use --no-adapter to skip it.")
    parser.add_argument("--no-adapter", action="store_true")
    parser.add_argument("--prompt", default=None,
                        help="Single prompt. If omitted, enters interactive mode.")
    parser.add_argument("--system-prefix", default=LLMLoaderConfig.system_prefix)
    parser.add_argument("--max-new-tokens", type=int, default=160)
    parser.add_argument("--temperature", type=float, default=0.2)
    parser.add_argument("--top-p", type=float, default=0.9)
    parser.add_argument("--top-k", type=int, default=40)
    parser.add_argument("--repetition-penalty", type=float, default=1.05)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--hf-endpoint", default=DEFAULT_HF_ENDPOINT)
    parser.add_argument("--no-hf-endpoint-default", action="store_true")
    parser.add_argument("--cpu", action="store_true")
    parser.add_argument("--merge-adapter", action="store_true")
    parser.add_argument("--benchmark", type=int, default=0,
                        help="Run N generations and print timing.")
    return parser.parse_args()


def config_from_args(args: argparse.Namespace) -> LLMLoaderConfig:
    return LLMLoaderConfig(
        model_name=args.model_name,
        adapter_path=None if args.no_adapter else args.adapter_path,
        system_prefix=args.system_prefix,
        max_new_tokens=args.max_new_tokens,
        temperature=args.temperature,
        top_p=args.top_p,
        top_k=args.top_k,
        repetition_penalty=args.repetition_penalty,
        seed=args.seed,
        hf_endpoint=args.hf_endpoint,
        use_hf_endpoint_default=not args.no_hf_endpoint_default,
        cpu=args.cpu,
        merge_adapter=args.merge_adapter,
    )


def run_once(loader: LLMLoader, prompt: str) -> None:
    print("\n--- prompt ---")
    print(prompt)
    print("\n--- output ---")
    output, metrics = loader.generate(prompt, return_metrics=True)
    print(output)
    print(
        f"\n[timing] {metrics['tokens']} tokens in {metrics['seconds']:.2f}s "
        f"({metrics['tokens_per_second']:.2f} tok/s)"
    )


def benchmark(loader: LLMLoader, prompt: str, count: int) -> None:
    for index in range(count):
        output, metrics = loader.generate(prompt, return_metrics=True)
        first_line = output.splitlines()[0] if output else ""
        print(
            f"[{index + 1}/{count}] {metrics['tokens']} tokens, "
            f"{metrics['seconds']:.2f}s, "
            f"{metrics['tokens_per_second']:.2f} tok/s | {first_line[:80]}"
        )


def interactive_loop(loader: LLMLoader) -> None:
    print("Enter a prompt. Use Ctrl-D or /exit to quit.")
    while True:
        try:
            prompt = input("\nuser> ").strip()
        except EOFError:
            print()
            return
        if not prompt:
            continue
        if prompt in {"/exit", "/quit"}:
            return
        print("\nassistant>")
        output, metrics = loader.generate(prompt, return_metrics=True)
        print(output)
        print(
            f"\n[timing] {metrics['tokens']} tokens in {metrics['seconds']:.2f}s "
            f"({metrics['tokens_per_second']:.2f} tok/s)"
        )


def main() -> int:
    args = parse_args()
    try:
        loader = LLMLoader(config_from_args(args))
    except Exception as exc:
        print(f"Failed to load model: {exc}", file=sys.stderr)
        return 1

    prompt = args.prompt or "Write a short calm melody in C major, 4/4, 4 bars."
    if args.benchmark:
        benchmark(loader, prompt, args.benchmark)
    elif args.prompt:
        run_once(loader, args.prompt)
    else:
        interactive_loop(loader)

    return 0


if __name__ == "__main__":
    sys.exit(main())

"""OpenAI-compatible HTTP server for the local music LLM.

Example:
uv run python -m eeg_music.llm.server \
    --model-name Qwen/Qwen3.5-0.8B-Base \
    --adapter-path data/models/qwen35_0_8b_abc_lora

uv run python -m eeg_music.llm.server \
    --model-name Qwen/Qwen3.5-2B-Base \
    --adapter-path data/models/qwen35_2b_abc_lora
"""

from __future__ import annotations

import argparse
import sys
import time
import uuid
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from eeg_music.llm.llm_loader import (
    DEFAULT_ADAPTER,
    DEFAULT_HF_ENDPOINT,
    DEFAULT_MODEL,
    LLMLoader,
    LLMLoaderConfig,
)


DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8001
DEFAULT_SERVED_MODEL = "eeg-music-llm"


class ChatMessage(BaseModel):
    role: str
    content: str | list[dict[str, Any]] | None = None


class ChatCompletionRequest(BaseModel):
    model: str = DEFAULT_SERVED_MODEL
    messages: list[ChatMessage]
    temperature: float | None = None
    max_tokens: int | None = None
    max_completion_tokens: int | None = None
    stream: bool = False


def content_to_text(content: str | list[dict[str, Any]] | None) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content

    parts = []
    for item in content:
        if item.get("type") == "text":
            text = item.get("text", "")
            if isinstance(text, str):
                parts.append(text)
    return "\n".join(parts)


def messages_to_prompt(messages: list[ChatMessage]) -> str:
    parts = []
    for message in messages:
        text = content_to_text(message.content).strip()
        if not text:
            continue
        if message.role == "system":
            parts.append(text)
        elif message.role == "assistant":
            parts.append(f"Previous assistant response:\n{text}")
        else:
            parts.append(text)
    return "\n\n".join(parts).strip()


def create_app(
    loader: LLMLoader,
    served_model: str = DEFAULT_SERVED_MODEL,
) -> FastAPI:
    app = FastAPI(title="EEG Music LLM Server")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "model": served_model}

    @app.get("/v1/models")
    def list_models() -> dict[str, Any]:
        return {
            "object": "list",
            "data": [
                {
                    "id": served_model,
                    "object": "model",
                    "created": 0,
                    "owned_by": "eeg_music",
                }
            ],
        }

    @app.post("/v1/chat/completions")
    def chat_completions(request: ChatCompletionRequest) -> dict[str, Any]:
        if request.stream:
            raise HTTPException(
                status_code=400,
                detail="stream=true is not supported by this server.",
            )

        prompt = messages_to_prompt(request.messages)
        if not prompt:
            raise HTTPException(status_code=400, detail="messages cannot be empty.")

        max_new_tokens = request.max_completion_tokens or request.max_tokens
        output, metrics = loader.generate(
            prompt,
            max_new_tokens=max_new_tokens,
            temperature=request.temperature,
            return_metrics=True,
        )
        created = int(time.time())
        return {
            "id": f"chatcmpl-{uuid.uuid4().hex}",
            "object": "chat.completion",
            "created": created,
            "model": request.model or served_model,
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": output,
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 0,
                "completion_tokens": metrics["tokens"],
                "total_tokens": metrics["tokens"],
            },
        }

    return app


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Serve local LLM with an OpenAI-compatible API")
    parser.add_argument("--model-name", default=DEFAULT_MODEL)
    parser.add_argument("--adapter-path", default=DEFAULT_ADAPTER,
                        help="LoRA adapter path. Use --no-adapter to skip it.")
    parser.add_argument("--no-adapter", action="store_true")
    parser.add_argument("--served-model", default=DEFAULT_SERVED_MODEL)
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
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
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


def main() -> int:
    args = parse_args()
    try:
        loader = LLMLoader(config_from_args(args))
    except Exception as exc:
        print(f"Failed to load model: {exc}", file=sys.stderr)
        return 1

    app = create_app(loader, served_model=args.served_model)
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())

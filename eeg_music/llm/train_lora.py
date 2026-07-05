"""
uv run python -m eeg_music.llm.train_lora \
    --model-name Qwen/Qwen3.5-0.8B-Base \
    --train-file data/abc_notation/sft_train.jsonl \
    --val-file data/abc_notation/sft_val.jsonl \
    --output-dir data/models/qwen35_0_8b_abc_lora \
    --gradient-checkpointing

5070 out of memory了
uv run python -m eeg_music.llm.train_lora \
    --model-name Qwen/Qwen3.5-2B-Base \
    --train-file data/abc_notation/sft_train.jsonl \
    --val-file data/abc_notation/sft_val.jsonl \
    --output-dir data/models/qwen35_2b_abc_lora \
    --gradient-checkpointing
LoRA fine-tuning entrypoint for music-token LLMs."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import torch
from datasets import load_dataset
from peft import LoraConfig
from transformers import AutoModelForCausalLM, AutoTokenizer
from trl import SFTConfig, SFTTrainer


DEFAULT_MODEL = "Qwen/Qwen3.5-0.8B-Base"
DEFAULT_TRAIN_FILE = "data/abc_notation/sft_train.jsonl"
DEFAULT_VAL_FILE = "data/abc_notation/sft_val.jsonl"
DEFAULT_OUTPUT_DIR = "data/models/qwen35_0_8b_abc_lora"
DEFAULT_WANDB_CONFIG = "eeg_music/llm/wandb_config.json"
DEFAULT_HF_ENDPOINT = "https://hf-mirror.com"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="LoRA SFT for ABC/music tokens")
    parser.add_argument("--model-name", default=DEFAULT_MODEL)
    parser.add_argument("--train-file", default=DEFAULT_TRAIN_FILE)
    parser.add_argument("--val-file", default=DEFAULT_VAL_FILE)
    parser.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--text-field", default="text")
    parser.add_argument("--max-seq-length", type=int, default=1024)
    parser.add_argument("--per-device-train-batch-size", type=int, default=1)
    parser.add_argument("--gradient-accumulation-steps", type=int, default=8)
    parser.add_argument("--learning-rate", type=float, default=2e-4)
    parser.add_argument("--num-train-epochs", type=float, default=1.0)
    parser.add_argument("--logging-steps", type=int, default=10)
    parser.add_argument("--save-steps", type=int, default=200)
    parser.add_argument("--eval-steps", type=int, default=200)
    parser.add_argument("--warmup-ratio", type=float, default=0.03)
    parser.add_argument("--lora-r", type=int, default=16)
    parser.add_argument("--lora-alpha", type=int, default=32)
    parser.add_argument("--lora-dropout", type=float, default=0.05)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--gradient-checkpointing", action="store_true")
    parser.add_argument("--no-bf16", action="store_true")
    parser.add_argument("--report-to", default=None,
                        help="Trainer report target. Defaults to wandb unless --no-wandb is set.")
    parser.add_argument("--no-wandb", action="store_true")
    parser.add_argument("--wandb-config", default=DEFAULT_WANDB_CONFIG)
    parser.add_argument("--wandb-project", default=None)
    parser.add_argument("--wandb-entity", default=None)
    parser.add_argument("--wandb-run-name", default=None)
    parser.add_argument("--hf-endpoint", default=DEFAULT_HF_ENDPOINT,
                        help="Default Hugging Face endpoint when HF_ENDPOINT is not set.")
    parser.add_argument("--no-hf-endpoint-default", action="store_true",
                        help="Do not set a default HF_ENDPOINT in this script.")
    return parser.parse_args()


def validate_files(args: argparse.Namespace) -> None:
    train_file = Path(args.train_file)
    val_file = Path(args.val_file)
    if not train_file.exists():
        raise FileNotFoundError(
            f"Missing train file: {train_file}. "
            "Run: python -m eeg_music.llm.dataset"
        )
    if not val_file.exists():
        raise FileNotFoundError(
            f"Missing val file: {val_file}. "
            "Run: python -m eeg_music.llm.dataset"
        )


def load_jsonl_dataset(args: argparse.Namespace):
    data_files = {"train": args.train_file, "validation": args.val_file}
    dataset = load_dataset("json", data_files=data_files)

    # TRL treats a dataset with a `prompt` column as prompt/completion data.
    # This project trains from the fully formatted `text` column, so keep only
    # that field before handing examples to SFTTrainer.
    for split in dataset:
        remove_columns = [
            column
            for column in dataset[split].column_names
            if column != args.text_field
        ]
        if remove_columns:
            dataset[split] = dataset[split].remove_columns(remove_columns)

    return dataset


def setup_hf_endpoint(args: argparse.Namespace) -> None:
    if args.no_hf_endpoint_default:
        return
    if "HF_ENDPOINT" not in os.environ and args.hf_endpoint:
        os.environ["HF_ENDPOINT"] = args.hf_endpoint


def load_wandb_config(config_path: str) -> dict:
    path = Path(config_path)
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as file:
        return json.load(file)


def setup_wandb(args: argparse.Namespace, dataset) -> tuple[str, str | None]:
    if args.no_wandb:
        return "none", args.wandb_run_name

    config = load_wandb_config(args.wandb_config)
    api_key = config.get("api_key")
    if not api_key:
        print(
            f"W&B config missing api_key: {args.wandb_config}. "
            "Disable W&B or add a config file.",
            file=sys.stderr,
        )
        return "none", args.wandb_run_name

    project = args.wandb_project or config.get("project") or "eeg-music-llm"
    entity = args.wandb_entity or config.get("entity")
    run_name = args.wandb_run_name or (
        f"qwen35-0.8b-abc-lora-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    )

    os.environ["WANDB_API_KEY"] = api_key
    os.environ["WANDB_PROJECT"] = project
    os.environ["WANDB_MODE"] = config.get("mode", "online")
    if entity:
        os.environ["WANDB_ENTITY"] = entity

    import wandb

    wandb.init(
        project=project,
        entity=entity,
        name=run_name,
        config={
            "model_name": args.model_name,
            "train_file": args.train_file,
            "val_file": args.val_file,
            "output_dir": args.output_dir,
            "max_seq_length": args.max_seq_length,
            "per_device_train_batch_size": args.per_device_train_batch_size,
            "gradient_accumulation_steps": args.gradient_accumulation_steps,
            "effective_batch_size": (
                args.per_device_train_batch_size * args.gradient_accumulation_steps
            ),
            "learning_rate": args.learning_rate,
            "num_train_epochs": args.num_train_epochs,
            "lora_r": args.lora_r,
            "lora_alpha": args.lora_alpha,
            "lora_dropout": args.lora_dropout,
            "train_records": len(dataset["train"]),
            "validation_records": len(dataset["validation"]),
        },
    )
    wandb.run.summary["train_records"] = len(dataset["train"])
    wandb.run.summary["validation_records"] = len(dataset["validation"])

    return "wandb", run_name


def build_model_and_tokenizer(args: argparse.Namespace):
    tokenizer = AutoTokenizer.from_pretrained(args.model_name, trust_remote_code=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    use_bf16 = torch.cuda.is_available() and torch.cuda.is_bf16_supported() and not args.no_bf16
    dtype = torch.bfloat16 if use_bf16 else torch.float16 if torch.cuda.is_available() else torch.float32

    model = AutoModelForCausalLM.from_pretrained(
        args.model_name,
        torch_dtype=dtype,
        device_map="auto" if torch.cuda.is_available() else None,
        trust_remote_code=True,
    )

    if args.gradient_checkpointing:
        model.gradient_checkpointing_enable()
        model.config.use_cache = False

    return model, tokenizer, use_bf16


def main() -> int:
    args = parse_args()
    setup_hf_endpoint(args)

    try:
        validate_files(args)
    except Exception as exc:
        print(exc, file=sys.stderr)
        return 1

    print(f"Loading dataset: {args.train_file}, {args.val_file}")
    dataset = load_jsonl_dataset(args)
    report_to, run_name = setup_wandb(args, dataset)
    if args.report_to is not None:
        report_to = args.report_to

    print(f"Loading model: {args.model_name}")
    model, tokenizer, use_bf16 = build_model_and_tokenizer(args)

    peft_config = LoraConfig(
        r=args.lora_r,
        lora_alpha=args.lora_alpha,
        lora_dropout=args.lora_dropout,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=[
            "q_proj",
            "k_proj",
            "v_proj",
            "o_proj",
            "gate_proj",
            "up_proj",
            "down_proj",
        ],
    )

    train_config = SFTConfig(
        output_dir=args.output_dir,
        dataset_text_field=args.text_field,
        max_length=args.max_seq_length,
        per_device_train_batch_size=args.per_device_train_batch_size,
        per_device_eval_batch_size=1,
        gradient_accumulation_steps=args.gradient_accumulation_steps,
        learning_rate=args.learning_rate,
        num_train_epochs=args.num_train_epochs,
        logging_steps=args.logging_steps,
        save_steps=args.save_steps,
        eval_steps=args.eval_steps,
        eval_strategy="steps",
        save_strategy="steps",
        warmup_ratio=args.warmup_ratio,
        lr_scheduler_type="cosine",
        bf16=use_bf16,
        fp16=torch.cuda.is_available() and not use_bf16,
        gradient_checkpointing=args.gradient_checkpointing,
        seed=args.seed,
        report_to=report_to,
        run_name=run_name,
        packing=False,
    )

    trainer = SFTTrainer(
        model=model,
        args=train_config,
        train_dataset=dataset["train"],
        eval_dataset=dataset["validation"],
        peft_config=peft_config,
        processing_class=tokenizer,
    )

    trainer.train()
    trainer.save_model(args.output_dir)
    tokenizer.save_pretrained(args.output_dir)

    if report_to == "wandb":
        import wandb

        wandb.run.summary["output_dir"] = args.output_dir
        wandb.finish()

    print(f"Saved LoRA adapter to: {args.output_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

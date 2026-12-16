"""Run one pinned CUDA MiniLM update and exercise portable export before training."""
from pathlib import Path
import json
import tempfile
import time

from .common import LABELS, REVISIONS, STUDENT, encode_context, file_digest, write_json
from .export import CpuRoles, export


def main():
    import argparse
    import bitsandbytes as bnb
    import numpy as np
    import torch
    import transformers
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not torch.cuda.is_available() or tuple(map(int, torch.__version__.split(".")[:2])) < (2, 6):
        raise RuntimeError("Select a CUDA GPU with PyTorch 2.6 or newer.")
    args.out.mkdir(exist_ok=True, parents=True)
    begin = time.perf_counter()
    sample = {"text": "The corrected estimate was 8.7 ± 0.03 units.", "headings": ["Results"]}
    with tempfile.TemporaryDirectory(prefix="v8-gpu-smoke-") as temp:
        base = Path(temp)
        selected = base / "selected"
        tokenizer = AutoTokenizer.from_pretrained(STUDENT, revision=REVISIONS[STUDENT], trust_remote_code=False)
        model = AutoModelForSequenceClassification.from_pretrained(
            STUDENT, revision=REVISIONS[STUDENT], trust_remote_code=False, use_safetensors=False,
            num_labels=len(LABELS), id2label=dict(enumerate(LABELS)), label2id={v:i for i,v in enumerate(LABELS)},
        ).cuda().train()
        batch = tokenizer.pad(encode_context(tokenizer, sample, 256), return_tensors="pt").to("cuda")
        # Test the same NF4 CUDA backend needed later by the frozen teacher.
        qprobe = bnb.nn.Linear4bit(64, 64, compute_dtype=torch.float16, quant_type="nf4").cuda()
        with torch.no_grad():
            assert bool(torch.isfinite(qprobe(torch.ones((2, 64), device="cuda", dtype=torch.float16))).all())
        optimizer = torch.optim.AdamW(model.parameters(), lr=2e-5)
        scaler = torch.amp.GradScaler("cuda")
        with torch.autocast("cuda", dtype=torch.float16):
            loss = model(**batch, labels=torch.tensor([LABELS.index("experimental_results")], device="cuda")).loss
        if not bool(torch.isfinite(loss)):
            raise RuntimeError("GPU smoke produced a nonfinite training loss.")
        scaler.scale(loss).backward()
        scaler.step(optimizer)
        scaler.update()
        model.cpu().eval().save_pretrained(selected, safe_serialization=True)
        tokenizer.save_pretrained(selected)
        probe = file_digest(selected / "model.safetensors")
        write_json(base / "DEVELOPMENT.json", {"selected_weight_sha256": probe,
            "run": {"window": 256, "input_contract": "source-context-1", "model": STUDENT, "revision": REVISIONS[STUDENT],
                    "development_sha256": "smoke-only", "train_sha256": "smoke-only", "audit_sha256": "smoke-only"}})
        dst = base / "export"
        export(base, dst)
        vectors = [CpuRoles(dst, fmt).predict([sample]) for fmt in ("fp32", "int8")]
        if any(v.shape != (1, len(LABELS)) or not np.isfinite(v).all() for v in vectors):
            raise RuntimeError("GPU smoke artifact did not execute as a portable classifier.")
        stamp = {"scope": "single illustrative GPU update and export; no benchmark or model qualification",
            "device": torch.cuda.get_device_name(0), "torch": str(torch.__version__),
            "transformers": transformers.__version__, "bitsandbytes": bnb.__version__,
            "gpu_peak_mib": round(torch.cuda.max_memory_reserved()/2**20, 1),
            "elapsed_seconds": round(time.perf_counter()-begin, 2),
            "export_comparison": json.loads((dst / "CONTRACT.json").read_text(encoding="utf-8"))}
        receipt = args.out / "GPU-SMOKE.json"
        write_json(receipt, stamp)
        assert json.loads(receipt.read_text(encoding="utf-8")) == stamp
        print(json.dumps(stamp, indent=2))


if __name__ == "__main__":
    main()

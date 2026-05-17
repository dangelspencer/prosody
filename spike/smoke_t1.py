"""
Spike: DramaBox Tier-1 smoke test on EVO-X2 (gfx1151).
Tier 1: bnb 4-bit Gemma + bf16 DiT/VAE/vocoder, all on GPU, no torch.compile.

This is the safest *available* config: the only Gemma checkpoint downloaded
is pre-quantized, so bnb_4bit=True is required. torch.compile is disabled to
avoid Triton-on-ROCm fragility on the first attempt.
"""
import logging
import os
import sys
import time

# Set HF_HOME so the model_downloader cache resolution matches Phase 2's pre-stage.
os.environ.setdefault("HF_HOME", os.path.expanduser("~/spike/hf"))

# Make DramaBox importable
DRAMABOX_DIR = os.path.expanduser("~/spike/DramaBox")
sys.path.insert(0, DRAMABOX_DIR)
sys.path.insert(0, os.path.join(DRAMABOX_DIR, "src"))
sys.path.insert(0, os.path.join(DRAMABOX_DIR, "ltx2"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("smoke_t1")

# Resolve checkpoint paths via DramaBox's own downloader (cache already populated)
from model_downloader import get_all_paths
paths = get_all_paths()
log.info("checkpoints: transformer=%s", paths["transformer"])
log.info("checkpoints: full_checkpoint=%s", paths["audio_components"])
log.info("checkpoints: gemma_root=%s", paths["gemma_root"])


# Monkey-patch torchaudio.save -> soundfile.write because the installed
# torchcodec (torchaudio 2.10 nightly's required backend) is ABI-incompatible
# with torch 2.10.0+rocm7.13.0 nightly (undefined symbol: torch_from_blob).
# soundfile is pure-Python and already a DramaBox requirement.
import torchaudio
import soundfile as sf
def _sf_save(path, wav, sample_rate, *args, **kwargs):
    arr = wav.detach().cpu().numpy() if hasattr(wav, "detach") else wav
    if arr.ndim == 2 and arr.shape[0] in (1, 2) and arr.shape[1] > arr.shape[0]:
        arr = arr.T
    sf.write(path, arr, sample_rate)
torchaudio.save = _sf_save


import torch
log.info("torch=%s cuda=%s device=%s",
         torch.__version__, torch.cuda.is_available(), torch.cuda.get_device_name(0))

from inference_server import TTSServer

t_init = time.time()
server = TTSServer(
    checkpoint=paths["transformer"],
    full_checkpoint=paths["audio_components"],
    gemma_root=paths["gemma_root"],
    device="cuda",
    dtype="bf16",
    compile_model=False,
    bnb_4bit=True,
)
log.info("=== TTSServer init: %.1fs ===", time.time() - t_init)

# Device-placement debug — confirm modules landed on the GPU
def report_device(name, obj):
    if obj is None:
        log.info("  %s: None", name)
        return
    p = None
    try:
        if hasattr(obj, "parameters"):
            p = next(obj.parameters(), None)
    except Exception:
        pass
    log.info("  %s: device=%s dtype=%s", name,
             p.device if p is not None else "n/a",
             p.dtype if p is not None else "n/a")

for attr in [
    "_prompt_encoder", "_velocity_model", "_audio_conditioner", "_audio_decoder",
]:
    obj = getattr(server, attr, None)
    report_device(attr, obj)
    # If it's a container, also probe its key submodules
    if obj is not None:
        for sub in ["text_encoder", "_warm_text_encoder", "feature_extractor",
                    "audio_connector", "video_connector", "vae", "vocoder",
                    "encoder", "decoder"]:
            sm = getattr(obj, sub, None)
            if sm is not None and hasattr(sm, "parameters"):
                report_device(f"  {attr}.{sub}", sm)

# Render one line
prompt = (
    'A man speaks in a calm voice, "This is a smoke test of DramaBox on the EVO-X2. '
    'If you can hear this, the ROCm path is working."'
)
out_wav = os.path.expanduser("~/spike/output/smoke_t1.wav")
ref_wav = os.path.expanduser("~/spike/output/reference.wav")

log.info("=== generating ===")
log.info("prompt: %s", prompt)
log.info("voice_ref: %s", ref_wav)
log.info("output: %s", out_wav)

t_gen = time.time()
server.generate_to_file(
    prompt=prompt,
    output=out_wav,
    voice_ref=ref_wav,
    seed=42,
    watermark=False,
)
log.info("=== generate: %.1fs ===", time.time() - t_gen)
log.info("done")

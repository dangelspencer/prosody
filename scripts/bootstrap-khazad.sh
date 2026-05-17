#!/usr/bin/env bash
# bootstrap-khazad.sh
#
# Idempotent provisioner for the durable prosody render environment on
# khazad (sdangel@172.16.1.61). Turns the throwaway spike layout into a
# stable ~/prosody/ tree:
#
#   ~/prosody/
#   ├── venv/           Python venv with ROCm torch nightly + DramaBox deps
#   ├── DramaBox/       Cloned at pinned commit d537297
#   ├── hf/             HF_HOME root; cache lives at hf/.cache/dramabox/
#   ├── lib/            Server script lives here (rsync'd from local)
#   ├── episodes/       Render outputs land here per episode
#   ├── logs/           Server stderr captures
#   └── env.sh          Shell env exports for the server
#
# Run from the local Mac:
#   ssh sdangel@172.16.1.61 'bash -s' < scripts/bootstrap-khazad.sh
#
# Workarounds the DramaBox spike (2026-05-16) identified and this script
# codifies (see docs/spikes/dramabox-evox2.md):
#   1. bitsandbytes 0.49.2's version detector picks "rocm83.so" under torch
#      nightly 7.13 — symlink rocm72.so to that name. ABI-compatible.
#   2. torchaudio.save -> soundfile.write — handled in lib/dramabox-server.py
#      at import time. Not in this script.

set -euo pipefail

PROSODY_DIR="$HOME/prosody"
DRAMABOX_REPO="https://github.com/resemble-ai/DramaBox.git"
DRAMABOX_PIN="d537297"
TORCH_INDEX="https://rocm.nightlies.amd.com/v2/gfx1151/"

step()  { printf "\n\033[1;36m==>\033[0m %s\n" "$*"; }
note()  { printf "    \033[2m%s\033[0m\n" "$*"; }
ok()    { printf "    \033[1;32m✓\033[0m %s\n" "$*"; }
skip()  { printf "    \033[2m·\033[0m %s (already done)\n" "$*"; }

# -----------------------------------------------------------------------------
step "Create ~/prosody tree"
mkdir -p "$PROSODY_DIR"/{venv,DramaBox,hf,lib,episodes,logs}
ok "$PROSODY_DIR"

# -----------------------------------------------------------------------------
step "Clone or update DramaBox (pinned to $DRAMABOX_PIN)"
cd "$PROSODY_DIR/DramaBox"
if [ ! -d .git ]; then
  cd "$PROSODY_DIR"
  rm -rf DramaBox
  git clone --quiet "$DRAMABOX_REPO" DramaBox
  cd DramaBox
  note "fresh clone"
else
  git fetch --quiet
  note "fetched"
fi
git checkout --quiet "$DRAMABOX_PIN"
ok "HEAD at $(git log -1 --format='%h %s' | cut -c1-72)"

# -----------------------------------------------------------------------------
step "Patch requirements.txt (drop torch pins for ROCm nightly compat)"
cd "$PROSODY_DIR/DramaBox"
# Re-apply each run — git checkout will have reset the file
sed -i -E 's|^torch==2\.8\.0$|# torch pin dropped for ROCm nightly compat|' requirements.txt
sed -i -E 's|^torchaudio==2\.8\.0$|# torchaudio pin dropped for ROCm nightly compat|' requirements.txt
if grep -qE '^torch==' requirements.txt; then
  echo "ERROR: torch pin still present after patch" >&2
  exit 1
fi
ok "torch pins removed"

# -----------------------------------------------------------------------------
step "Create or refresh venv"
if [ ! -x "$PROSODY_DIR/venv/bin/python" ]; then
  python3 -m venv "$PROSODY_DIR/venv"
  ok "venv created"
else
  skip "venv exists"
fi
# shellcheck source=/dev/null
source "$PROSODY_DIR/venv/bin/activate"
python -m pip install --quiet -U pip setuptools wheel

# -----------------------------------------------------------------------------
step "Install PyTorch (gfx1151 nightly from TheRock)"
if python -c "import torch" 2>/dev/null; then
  skip "torch already importable (version $(python -c 'import torch; print(torch.__version__)'))"
else
  pip install --quiet --index-url "$TORCH_INDEX" torch torchaudio
  ok "torch + torchaudio installed"
fi

# -----------------------------------------------------------------------------
step "Install bitsandbytes"
if python -c "import bitsandbytes" 2>/dev/null; then
  skip "bitsandbytes already importable"
else
  pip install --quiet bitsandbytes
  ok "bitsandbytes installed"
fi

# -----------------------------------------------------------------------------
step "Apply bnb rocm72 -> rocm83 symlink (workaround #1)"
BNB_DIR="$(python -c 'import bitsandbytes, os; print(os.path.dirname(bitsandbytes.__file__))')"
cd "$BNB_DIR"
if [ -e libbitsandbytes_rocm83.so ]; then
  skip "libbitsandbytes_rocm83.so exists"
else
  if [ ! -e libbitsandbytes_rocm72.so ]; then
    echo "ERROR: libbitsandbytes_rocm72.so not found — bnb wheel layout changed?" >&2
    ls -la "$BNB_DIR" | grep -i rocm >&2 || true
    exit 1
  fi
  ln -s libbitsandbytes_rocm72.so libbitsandbytes_rocm83.so
  ok "symlinked rocm72 -> rocm83"
fi

# -----------------------------------------------------------------------------
step "Install DramaBox dependencies"
cd "$PROSODY_DIR/DramaBox"
pip install --quiet -r requirements.txt
ok "DramaBox requirements installed"

# -----------------------------------------------------------------------------
# Sanity-check bnb AFTER all deps are installed (avoids partial-env false negatives)
step "Verify bnb is importable + GPU-callable"
TMP=$(mktemp)
python -m bitsandbytes > "$TMP" 2>&1 || true
if grep -q 'SUCCESS!' "$TMP"; then
  ok "bnb diagnostic reports SUCCESS!"
else
  echo "ERROR: bnb diagnostic did not report SUCCESS — output below:" >&2
  cat "$TMP" >&2
  exit 1
fi
rm -f "$TMP"

# -----------------------------------------------------------------------------
step "Pre-stage HuggingFace weights (~16 GB; cached after first run)"
export HF_HOME="$PROSODY_DIR/hf"
mkdir -p "$HF_HOME"
EXPECTED_DIT="$HF_HOME/.cache/dramabox/models--ResembleAI--Dramabox/snapshots"
SPIKE_CACHE="$HOME/spike/hf/.cache/dramabox"
if [ -d "$EXPECTED_DIT" ] && find "$EXPECTED_DIT" -name 'dramabox-dit-v1.safetensors' | grep -q .; then
  skip "weights already cached at $HF_HOME"
elif [ -d "$SPIKE_CACHE" ] && find "$SPIKE_CACHE" -name 'dramabox-dit-v1.safetensors' | grep -q .; then
  # Reuse the spike's 16 GB download — symlink rather than copy.
  mkdir -p "$HF_HOME/.cache"
  ln -sfn "$SPIKE_CACHE" "$HF_HOME/.cache/dramabox"
  ok "linked spike cache: $HF_HOME/.cache/dramabox -> $SPIKE_CACHE"
else
  note "downloading 16.5 GB; this takes ~45 min on first run"
  python -m src.model_downloader
  ok "weights pre-staged"
fi

# -----------------------------------------------------------------------------
step "Drop ~/prosody/env.sh"
cat > "$PROSODY_DIR/env.sh" <<EOF
# Sourced by lib/dramabox-server.py invocations.
export HF_HOME="$PROSODY_DIR/hf"
# shellcheck source=/dev/null
source "$PROSODY_DIR/venv/bin/activate"
EOF
ok "env.sh written"

# -----------------------------------------------------------------------------
step "Verify end-to-end imports"
python <<'PY'
import os, sys
os.environ["HF_HOME"] = os.path.expanduser("~/prosody/hf")
sys.path.insert(0, os.path.expanduser("~/prosody/DramaBox"))
sys.path.insert(0, os.path.expanduser("~/prosody/DramaBox/src"))
sys.path.insert(0, os.path.expanduser("~/prosody/DramaBox/ltx2"))
import torch
print(f"    torch={torch.__version__}  cuda={torch.cuda.is_available()}  hip={torch.version.hip}")
from inference_server import TTSServer
from model_downloader import get_all_paths
paths = get_all_paths()
for k, v in paths.items():
    print(f"    {k}: {v}")
print("    TTSServer importable: OK")
PY
ok "imports verified"

# -----------------------------------------------------------------------------
echo
echo "    bootstrap complete: $PROSODY_DIR"
echo "    next: rsync lib/dramabox-server.py to $PROSODY_DIR/lib/"

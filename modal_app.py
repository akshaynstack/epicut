"""Experimental Modal deployment for PeakCut.

Run ephemerally (stops when Ctrl+C'd):
    .venv\\Scripts\\modal serve modal_app.py

Deploy persistently:
    .venv\\Scripts\\modal deploy modal_app.py
"""
import os
import subprocess
import modal

app = modal.App("peakcut")

volume = modal.Volume.from_name("peakcut-data", create_if_missing=True)

image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install(
        "ffmpeg",
        "ca-certificates",
        "bzip2",
        "curl",
        "unzip",
        "fonts-noto-core",
        "fonts-noto-cjk",
        "fonts-noto-color-emoji",
    )
    # yt-dlp needs a JavaScript runtime for YouTube
    .run_commands("curl -fsSL https://deno.land/install.sh | DENO_INSTALL=/usr/local sh")
    .pip_install_from_requirements("requirements.txt")
    # Install the CUDA build of sherpa-onnx + NVIDIA runtime libraries so ASR & ffmpeg NVENC run on the GPU
    .pip_install(
        "sherpa-onnx==2.0.1+cuda12.cudnn9.onnxruntime1.28.2",
        extra_options="-f https://k2-fsa.github.io/sherpa/onnx/cuda.html",
    )
    .pip_install(
        "nvidia-cublas-cu12",
        "nvidia-cudnn-cu12>=9,<10",
        "nvidia-cufft-cu12",
        "nvidia-curand-cu12",
        "nvidia-cuda-runtime-cu12",
        "nvidia-cuda-nvrtc-cu12",
        "nvidia-nvjitlink-cu12",
    )
    .env(
        {
            "PEAKCUT_DATA": "/data",
            "PEAKCUT_TMP": "/tmp/peakcut-tmp",
            "PEAKCUT_MODELS": "/opt/peakcut-models",
            "PEAKCUT_HOST": "0.0.0.0",
            "PEAKCUT_PORT": "8765",
            "PEAKCUT_PUBLIC_URL": "https://akshay-4--peakcut-web.us-east.modal.run",
            "PEAKCUT_TRUST_PROXY": "1",
            "PEAKCUT_ACCOUNTS": "1",
            "PEAKCUT_MAX_JOBS_PER_USER": "5",
            "PEAKCUT_MAX_UPLOAD_MB": "500",
            "PEAKCUT_MAX_USER_GB": "10",
            "PEAKCUT_FETCH_MODEL": "0",
            "PEAKCUT_ASR_PROVIDER": "cuda",
            "PEAKCUT_ASR_MODEL": "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-fp16",
            "PEAKCUT_ASR_BATCH": "8",
            "PYTHONUNBUFFERED": "1",
        }
    )
    .workdir("/app")
    .add_local_dir("studio", remote_path="/app/studio", copy=True)
    .add_local_dir("web", remote_path="/app/web", copy=True)
    # Bake the English (~1120 MB fp16 for GPU) and Kannada (~190 MB IndicConformer) speech models into /opt/peakcut-models
    .run_commands(
        "PEAKCUT_DATA=/tmp/build-data python -m studio.fetch_model && "
        "PEAKCUT_DATA=/tmp/build-data python -m studio.fetch_model kn && "
        "rm -rf /tmp/build-data"
    )
)


@app.function(
    image=image,
    volumes={"/data": volume},
    gpu="T4",
    cpu=4.0,
    memory=16384,
    timeout=3600,
    scaledown_window=900,
    max_containers=1,
    # Uncomment after creating Modal secret `epicut-secrets` with GOOGLE_CLIENT_ID & GOOGLE_CLIENT_SECRET:
    # secrets=[modal.Secret.from_name("epicut-secrets")],
)
@modal.concurrent(max_inputs=100)
@modal.web_server(8765, startup_timeout=120)
def web():
    import glob
    import sysconfig
    libs = sorted(glob.glob(f"{sysconfig.get_paths()['purelib']}/nvidia/*/lib"))
    env = os.environ.copy()
    if libs:
        env["LD_LIBRARY_PATH"] = ":".join(libs + ([env["LD_LIBRARY_PATH"]] if env.get("LD_LIBRARY_PATH") else []))
    admin_email = env.get("PEAKCUT_ADMIN_EMAIL", "").strip()
    if admin_email:
        subprocess.run(["python", "-m", "studio.admin", "grant", admin_email], env=env, check=False)
    subprocess.Popen(["python", "-m", "studio.server"], env=env)


@app.function(image=image, volumes={"/data": volume})
def grant_admin(email: str):
    """One-time CLI helper: .venv\\Scripts\\modal run modal_app.py::grant_admin --email you@example.com"""
    subprocess.run(["python", "-m", "studio.admin", "grant", email], check=True)
    volume.commit()

"""Picture engine lifecycle without the GPU (ComfyUI runs on the CPU with CUDA hidden). Nothing is painted.

Checks: the private ComfyUI starts without add-ons, has the nodes and model files our workflow needs, the idle timer
closes it, and the Windows job object kills it when AI Studio dies abruptly (taskkill /F, like a closed window).
Run:  .venv\\Scripts\\python.exe tests\\images_engine_check.py        (scratch data, port 8191; ~2 minutes)
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRATCH = ROOT / "cache" / "test_scratch_images"
PORT = 8191


def child(mode: str) -> None:
    os.environ.update(CUDA_VISIBLE_DEVICES="-1", AI_STUDIO_DATA_DIR=str(SCRATCH / "data"),
                      AI_STUDIO_PERSONA_DIR=str(SCRATCH / "personas"), AI_STUDIO_OUTPUTS_DIR=str(SCRATCH / "outputs"),
                      AI_STUDIO_VOICES_DIR=str(SCRATCH / "voices"), AI_STUDIO_SPEECH_DIR=str(SCRATCH / "speech"))
    sys.path.insert(0, str(ROOT))
    from app.config import CONFIG
    CONFIG["comfy_port"] = PORT
    CONFIG["image_idle_minutes"] = 0.25 if mode == "idle" else 60
    CONFIG["comfy_extra_args"] = ["--cpu"]
    import httpx
    from app import images
    t0 = time.time()
    images.ENGINE.ensure()
    out = {"comfy_pid": images.ENGINE.proc.pid, "start_s": round(time.time() - t0, 1), "job": bool(images.ENGINE.job),
           "ram_gb": round(images.ENGINE.ram_gb(), 2)}
    info = httpx.get(f"{images.URL}/object_info", timeout=60).json()
    jobs = images.workflow("x", "", 1024, 1024, 20, 3.0, 1, "x").values()
    out["nodes"] = all(j["class_type"] in info for j in jobs)
    out["inputs"] = all(set(j["inputs"]) <= {k for part in info[j["class_type"]]["input"].values() for k in part}
                        and set(info[j["class_type"]]["input"].get("required", {})) <= set(j["inputs"]) for j in jobs)
    out["moss_clip_type"] = "moss_image" in info["CLIPLoader"]["input"]["required"]["type"][0]
    # no add-on nodes (ComfyUI itself has TRELLIS.2 nodes built in, so look for UltraTex's, which only the add-on has)
    out["no_3d_addons"] = not any(k.startswith("UTX") for k in info)
    out["unet_listed"] = images.UNET in info["UNETLoader"]["input"]["required"]["unet_name"][0]
    out["clip_listed"] = images.CLIP in info["CLIPLoader"]["input"]["required"]["clip_name"][0]
    out["vae_listed"] = images.VAE in info["VAELoader"]["input"]["required"]["vae_name"][0]
    if mode == "idle":
        time.sleep(50)
        out["closed_when_idle"] = not images.ENGINE.running()
        print(json.dumps(out), flush=True)
        return
    print(json.dumps(out), flush=True)
    time.sleep(600)      # the parent kills us


def alive(pid: int) -> bool:
    r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True)
    return str(pid) in r.stdout


def main() -> int:
    py = sys.executable
    fails = []
    # 1) start, inspect, kill the parent hard -> ComfyUI must go too
    p = subprocess.Popen([py, __file__, "child", "kill"], stdout=subprocess.PIPE, text=True, cwd=str(ROOT))
    line = p.stdout.readline()
    try:
        res = json.loads(line)
    except ValueError:
        p.kill()
        print("child failed:", line, p.stdout.read()[-2000:])
        return 1
    print("started:", res)
    for k in ("job", "nodes", "inputs", "moss_clip_type", "no_3d_addons", "unet_listed", "clip_listed", "vae_listed"):
        if not res.get(k):
            fails.append(k)
    comfy = res["comfy_pid"]
    subprocess.run(["taskkill", "/F", "/PID", str(p.pid)], capture_output=True)    # no /T: only AI Studio dies
    time.sleep(4)
    gone = not alive(comfy)
    print("ComfyUI gone after AI Studio was killed:", gone)
    if not gone:
        fails.append("job_object_kill")
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(comfy)], capture_output=True)
    # 2) idle close
    r = subprocess.run([py, __file__, "child", "idle"], capture_output=True, text=True, cwd=str(ROOT), timeout=400)
    res2 = json.loads(r.stdout.strip().splitlines()[-1])
    print("idle run:", res2)
    if not res2.get("closed_when_idle"):
        fails.append("idle_close")
    if alive(res2["comfy_pid"]):
        fails.append("idle_process_left")
    print("RESULT:", "PASS" if not fails else "FAIL " + ", ".join(fails))
    return 1 if fails else 0


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "child":
        child(sys.argv[2])
    else:
        sys.exit(main())

"""GPU test for the optional Video tool: queue one Wan 2.2 5B text-to-video job on the private video server
(video\\start_video.bat must be running, port 8192) and time it. Any Python works (standard library only):

    python tests\\video_gpu_test.py "prompt" [frames] [steps]

Same graph and settings as ComfyUI's "Wan 2.2 5B" template (video_wan2_2_5B_ti2v): 1280x704, 24 fps, uni_pc/simple,
cfg 5, shift 8. Prints seconds, peak VRAM (nvidia-smi) and the output file.
"""
import json, subprocess, sys, threading, time, urllib.request

URL = "http://127.0.0.1:8192"
NEG = ("色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，整体发灰，最差质量，低质量，JPEG压缩残留，丑陋的，残缺的，"
       "多余的手指，画得不好的手部，画得不好的脸部，畸形的，毁容的，形态畸形的肢体，手指融合，静止不动的画面，杂乱的背景，三条腿，背景人很多，倒着走")


def graph(prompt, frames=121, steps=20, seed=42):
    return {
        "37": {"class_type": "UNETLoader", "inputs": {"unet_name": "wan2.2_ti2v_5B_fp16.safetensors", "weight_dtype": "default"}},
        "38": {"class_type": "CLIPLoader", "inputs": {"clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors", "type": "wan", "device": "default"}},
        "39": {"class_type": "VAELoader", "inputs": {"vae_name": "wan2.2_vae.safetensors"}},
        "48": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["37", 0], "shift": 8}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["38", 0], "text": prompt}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["38", 0], "text": NEG}},
        "55": {"class_type": "Wan22ImageToVideoLatent", "inputs": {"vae": ["39", 0], "width": 1280, "height": 704, "length": frames, "batch_size": 1}},
        "3": {"class_type": "KSampler", "inputs": {"model": ["48", 0], "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["55", 0],
                                                   "seed": seed, "steps": steps, "cfg": 5, "sampler_name": "uni_pc", "scheduler": "simple", "denoise": 1}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["39", 0]}},
        "57": {"class_type": "CreateVideo", "inputs": {"images": ["8", 0], "fps": 24}},
        "58": {"class_type": "SaveVideo", "inputs": {"video": ["57", 0], "filename_prefix": "video/test", "format": "auto", "codec": "auto"}},
    }


def get(path):
    with urllib.request.urlopen(URL + path, timeout=30) as r:
        return json.load(r)


def main():
    prompt = sys.argv[1]
    frames = int(sys.argv[2]) if len(sys.argv) > 2 else 121
    steps = int(sys.argv[3]) if len(sys.argv) > 3 else 20
    peak, stop = [0], threading.Event()

    def sample():
        while not stop.is_set():
            try:
                out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                                     capture_output=True, text=True, timeout=10).stdout
                peak[0] = max(peak[0], int(out.split()[0]))
            except Exception:
                pass
            stop.wait(2)

    threading.Thread(target=sample, daemon=True).start()
    body = json.dumps({"prompt": graph(prompt, frames, steps)}).encode()
    req = urllib.request.Request(URL + "/prompt", data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        pid = json.load(r)["prompt_id"]
    t0 = time.time()
    print(f"queued {pid}: {frames} frames, {steps} steps", flush=True)
    while True:
        time.sleep(5)
        h = get(f"/history/{pid}")
        if pid in h:
            break
        if int(time.time() - t0) % 60 < 5:
            print(f"  {time.time() - t0:5.0f} s  peak VRAM {peak[0]} MiB", flush=True)
    stop.set()
    st = h[pid]["status"]
    print(f"status {st.get('status_str')} after {time.time() - t0:.0f} s, peak VRAM {peak[0]} MiB")
    for msg in st.get("messages", []):
        if msg[0] in ("execution_error",):
            print(json.dumps(msg[1], ensure_ascii=False)[:2000])
    for node in h[pid].get("outputs", {}).values():
        for k, v in node.items():
            print("output", k, v)


if __name__ == "__main__":
    main()

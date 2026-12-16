"""Delete the private video drafts made with video\\start_video.bat (kept in comfy\\video). Local only, nothing is uploaded.

    python -I video_drafts.py            menu
    python -I video_drafts.py --list     only show what is there

Only ever touches comfy\\video (never ComfyUI\\input or ComfyUI\\output, which the Images page uses).
Deleting is permanent (not the Recycle Bin), so prompts and videos are really gone.
"""
import json, os, shutil, sys, urllib.request

VID = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "comfy", "video")
URL = "http://127.0.0.1:8192"
KEEP = {os.path.normcase(os.path.join(VID, "user", "default", "comfy.settings.json"))}  # the privacy setting
PARTS = {  # name: (folder, what it holds)
    "videos": ("output", "finished videos"),
    "pictures": ("input", "pictures you uploaded (image to video)"),
    "workflows": ("user", "saved workflows = your prompts"),
    "temp": ("temp", "previews"),
}


def files(folder):
    root = os.path.join(VID, folder)
    out = []
    for d, _, names in os.walk(root):
        for n in names:
            p = os.path.join(d, n)
            if os.path.normcase(p) not in KEEP:
                out.append(p)
    return out


def size(paths):
    return sum(os.path.getsize(p) for p in paths if os.path.exists(p))


def server_running():
    try:
        with urllib.request.urlopen(URL + "/system_stats", timeout=2):
            return True
    except Exception:
        return False


def post(path, body):
    req = urllib.request.Request(URL + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10):
        pass


def clear_server():
    """Prompts also sit in the running server's queue/history (memory only): clear them."""
    if not server_running():
        return "video server not running (its history is gone already)"
    try:
        post("/queue", {"clear": True})
        post("/history", {"clear": True})
        return "cleared the running video server's queue + history"
    except Exception as e:
        return f"could not clear the running server's history ({e}); close start_video.bat to drop it"


def show():
    print(f"\n  Private video folder: {VID}\n")
    for key, (folder, what) in PARTS.items():
        f = files(folder)
        print(f"  {key:10} {len(f):4} file(s)  {size(f) / 1e6:9.1f} MB   {what}")
    print("  history    " + ("in the running video server (memory only)" if server_running() else "none (server closed)"))


def delete(keys):
    gone, failed = 0, []
    for key in keys:
        for p in files(PARTS[key][0]):
            try:
                os.remove(p)
                gone += 1
            except OSError as e:
                failed.append(f"{p}: {e}")
        # remove empty sub-folders (keep the top folders and user\default)
        root = os.path.join(VID, PARTS[key][0])
        for d, subs, names in sorted(os.walk(root), key=lambda t: -len(t[0])):
            if d != root and os.path.normcase(d) != os.path.normcase(os.path.join(VID, "user", "default")) \
                    and not os.listdir(d):
                shutil.rmtree(d, ignore_errors=True)
    print(f"\n  deleted {gone} file(s)")
    print("  " + clear_server())
    for f in failed:
        print("  NOT deleted (in use? close start_video.bat and run again): " + f)
    print("  Tip: if the video page is open in your browser, reload it so the old prompt leaves the screen.")


def main():
    if not os.path.isdir(VID):
        print(f"No private video folder yet ({VID}) - nothing to delete.")
        return 0
    show()
    if "--list" in sys.argv:
        return 0
    print("""
  1  Delete EVERYTHING   videos + uploaded pictures + prompts/workflows + history
  2  Delete prompts only workflows + history + previews (keep the videos; they hold no prompt inside)
  3  Delete videos only
  4  Open the videos folder (delete single files by hand)
  0  Cancel""")
    choice = input("\n  Choice: ").strip()
    plan = {"1": list(PARTS), "2": ["workflows", "temp"], "3": ["videos"]}.get(choice)
    if choice == "4":
        os.startfile(os.path.join(VID, "output"))
        return 0
    if not plan:
        print("  Cancelled, nothing deleted.")
        return 0
    if input(f"  Permanently delete {', '.join(plan)}? Type y to confirm: ").strip().lower() != "y":
        print("  Cancelled, nothing deleted.")
        return 0
    delete(plan)
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""把 playwright 录屏（webm）转成 PPT 可用的 GIF / MP4。

- GIF：python-pptx 插入后放映时自动循环播放，不需要点任何键
- MP4：h264，体积小，可另存备用

用法： E:/python/python.exe scripts/make_ppt_video.py
"""
import json
import subprocess
import sys
from pathlib import Path

import imageio_ffmpeg

ROOT = Path(__file__).resolve().parent.parent
VID = ROOT / "ppt_assets/_capture/video"
OUT = ROOT / "ppt_assets"
FF = imageio_ffmpeg.get_ffmpeg_exe()

# name: (起点, 终点, 宽, 裁剪 w:h:x:y 或 None, fps)
JOBS = {
    "motion_ask": ("ask", 2.55, 9.90, 1240, None, 12),
    "motion_tqa": ("tqa", 2.25, 14.30, 1100, "1100:700:0:0", 10),
}


def run(args):
    r = subprocess.run([FF, "-y", *args], capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stderr[-1500:])
        sys.exit(1)


def main():
    for name, (src, ss, to, width, crop, fps) in JOBS.items():
        webm = VID / f"{src}.webm"
        if not webm.exists():
            print("missing", webm)
            continue
        vf = []
        if crop:
            vf.append(f"crop={crop}")
        vf.append(f"fps={fps}")
        vf.append(f"scale={width}:-2:flags=lanczos")
        chain = ",".join(vf)

        mp4 = OUT / f"{name}.mp4"
        run(["-ss", str(ss), "-to", str(to), "-i", str(webm),
             "-vf", chain, "-an", "-c:v", "libx264", "-crf", "20",
             "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(mp4)])

        gif = OUT / f"{name}.gif"
        run(["-ss", str(ss), "-to", str(to), "-i", str(webm),
             "-vf", f"{chain},split[a][b];[a]palettegen=max_colors=160:stats_mode=diff[p];"
                    f"[b][p]paletteuse=dither=sierra2_4a:diff_mode=rectangle",
             "-loop", "0", str(gif)])

        print(f"{name}: gif {gif.stat().st_size/1024:.0f}KB  mp4 {mp4.stat().st_size/1024:.0f}KB")

    # 时长写一份清单，做成 PPT 备注时用
    info = {}
    for name, (src, ss, to, *_rest) in JOBS.items():
        info[name] = {"source": src, "from": ss, "to": to, "seconds": round(to - ss, 2)}
    (OUT / "motion_manifest.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()

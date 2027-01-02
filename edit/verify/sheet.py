import subprocess, sys
from PIL import Image, ImageDraw
video = "edit/preview.mp4"
times = [float(x) for x in sys.argv[2].split(",")]
out = sys.argv[1]; cols = int(sys.argv[3]); tw = int(sys.argv[4])
th = tw * 9 // 16
rows = (len(times) + cols - 1) // cols
sheet = Image.new("RGB", (tw * cols, th * rows), "black")
for i, t in enumerate(times):
    p = f"edit/verify/_f.png"
    subprocess.run(["ffmpeg","-hide_banner","-loglevel","error","-y","-ss",str(t),"-i",video,"-frames:v","1","-vf",f"scale={tw}:-2",p],check=True)
    im = Image.open(p).convert("RGB").resize((tw,th))
    d = ImageDraw.Draw(im); d.rectangle([0,0,70,20],fill="red"); d.text((4,4),f"{t:.2f}s",fill="white")
    sheet.paste(im, ((i%cols)*tw, (i//cols)*th))
sheet.save(out); print("saved", out)

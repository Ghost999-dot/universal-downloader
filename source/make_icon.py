"""Generate a crisp icon.ico for Universal Downloader.
   Anti-aliased (drawn at 8x then downscaled) purple gradient + white download arrow.
   Run:  python make_icon.py   (needs Pillow:  pip install pillow)
"""
from PIL import Image, ImageDraw

UP = 8                     # supersample factor -> smooth, anti-aliased edges
S  = 256 * UP
def u(v): return int(v * UP)

# ── vertical purple gradient ──────────────────────────────────────────────────
grad = Image.new("RGBA", (S, S))
gd   = ImageDraw.Draw(grad)
top  = (196, 141, 253)     # light purple  #c48dfd
bot  = (109,  40, 217)     # deep purple   #6d28d9
for y in range(S):
    t = y / (S - 1)
    gd.line([(0, y), (S, y)], fill=(
        int(top[0] + (bot[0] - top[0]) * t),
        int(top[1] + (bot[1] - top[1]) * t),
        int(top[2] + (bot[2] - top[2]) * t), 255))

# ── rounded-square body (mask the gradient) ───────────────────────────────────
img  = Image.new("RGBA", (S, S), (0, 0, 0, 0))
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle([u(12), u(12), S - u(12), S - u(12)],
                                       radius=u(58), fill=255)
img.paste(grad, (0, 0), mask)

# ── white download glyph (stem + head + tray), rounded ────────────────────────
d  = ImageDraw.Draw(img)
cx = S // 2
W  = (255, 255, 255, 255)
d.rounded_rectangle([cx - u(17), u(58), cx + u(17), u(150)], radius=u(12), fill=W)   # stem
d.polygon([(cx - u(54), u(132)), (cx + u(54), u(132)), (cx, u(204))], fill=W)         # head
d.rounded_rectangle([cx - u(60), u(206), cx + u(60), u(228)], radius=u(11), fill=W)   # tray

# ── downscale for anti-aliasing, save multi-size .ico ─────────────────────────
icon = img.resize((256, 256), Image.LANCZOS)
icon.save("icon.ico", sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])
icon.save("_iconpreview.png")
print("wrote icon.ico (anti-aliased gradient)")

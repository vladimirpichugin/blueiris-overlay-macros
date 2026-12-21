"""Camera illustration and selectable weather preview for the Tk overview."""

import tkinter as tk
from functools import lru_cache

from PIL import Image, ImageDraw, ImageOps, ImageTk

from ui_theme import BACKGROUND, NAVY


def camera_mark(size):
    icon = Image.new("RGBA", (160, 160), NAVY)
    draw = ImageDraw.Draw(icon)
    color = "#4de1c1"
    for x, dx in ((16, 1), (144, -1)):
        for y, dy in ((24, 1), (136, -1)):
            draw.line([(x, y + 28 * dy), (x, y), (x + 32 * dx, y)], fill=color, width=12)
    draw.ellipse((39, 39, 121, 121), outline=color, width=12)
    draw.ellipse((64, 64, 96, 96), fill=color)
    return icon.resize((size, size), Image.Resampling.LANCZOS)


@lru_cache(maxsize=1)
def _landscape():
    # Keep the original illustration's 840 x 320 coordinate space.
    sky = Image.new("RGB", (1, 320))
    for y in range(320):
        mix = min(y / 237, 1)
        sky.putpixel(
            (0, y), tuple(round(a + (b - a) * mix) for a, b in zip((51, 91, 122), (174, 219, 206)))
        )
    scale = 3
    scene = sky.resize((840 * scale, 320 * scale))
    draw = ImageDraw.Draw(scene)

    def polygon(color, points):
        draw.polygon([(round(x * scale), round(y * scale)) for x, y in points], fill=color)

    draw.ellipse(tuple(n * scale for n in (589, 50, 665, 126)), fill="#e1f4dd")
    polygon(
        "#749fae",
        [
            (0, 121),
            (81, 80),
            (105, 95),
            (118, 91),
            (148, 109),
            (190, 90),
            (260, 120),
            (291, 111),
            (366, 140),
            (465, 77),
            (491, 86),
            (514, 81),
            (574, 124),
            (597, 114),
            (649, 135),
            (694, 124),
            (731, 89),
            (764, 101),
            (840, 65),
            (840, 320),
            (0, 320),
        ],
    )
    polygon(
        "#bad6d3",
        [
            (408, 113),
            (465, 77),
            (491, 86),
            (514, 81),
            (547, 105),
            (510, 90),
            (488, 98),
            (468, 88),
            (448, 109),
            (453, 96),
        ],
    )
    polygon(
        "#44778e",
        [
            (0, 150),
            (118, 126),
            (189, 134),
            (245, 158),
            (309, 168),
            (385, 193),
            (422, 180),
            (489, 169),
            (546, 139),
            (566, 140),
            (609, 128),
            (686, 91),
            (719, 99),
            (773, 134),
            (840, 122),
            (840, 320),
            (0, 320),
        ],
    )
    polygon(
        "#2b596e",
        [
            (0, 91),
            (86, 129),
            (148, 137),
            (217, 174),
            (247, 178),
            (367, 211),
            (452, 216),
            (568, 195),
            (624, 178),
            (708, 172),
            (840, 97),
            (840, 320),
            (0, 320),
        ],
    )
    polygon("#76a4ad", [(146, 211), (638, 211), (479, 229), (523, 243), (399, 261), (194, 246)])
    polygon("#b0d1cc", [(248, 219), (421, 219), (311, 222)])
    polygon("#b0d1cc", [(387, 229), (484, 229), (426, 231)])

    def forest(color, groups):
        pine = [
            (0, 0),
            (-7, 23),
            (-4, 22),
            (-12, 41),
            (-7, 39),
            (-17, 62),
            (-11, 60),
            (-22, 84),
            (-3, 80),
            (-3, 92),
        ]
        pine += [(-x, y) for x, y in reversed(pine)]
        trees = [
            (0, 26, 0.8),
            (16, 38, 0.73),
            (40, 3, 1.13),
            (64, 28, 0.9),
            (91, 6, 1.12),
            (108, 37, 0.8),
        ]
        for x, y, s in groups:
            for tx, ty, k in trees:
                polygon(color, [(x + s * (tx + i * k), y + s * (ty + j * k)) for i, j in pine])

    forest(
        "#1b4355",
        [(20, 128, 1), (145, 163, 0.72), (521, 189, 0.54), (584, 152, 0.88), (681, 119, 1.18)],
    )
    polygon(
        "#1b4355",
        [
            (0, 153),
            (113, 181),
            (189, 210),
            (328, 243),
            (399, 261),
            (465, 238),
            (581, 210),
            (672, 185),
            (840, 179),
            (840, 320),
            (0, 320),
        ],
    )
    forest("#112d41", [(-59, 36, 2.3), (673, 52, 2.1), (518, 170, 1.3)])
    polygon(
        "#112d41",
        [
            (0, 158),
            (182, 232),
            (330, 256),
            (459, 254),
            (645, 217),
            (840, 170),
            (840, 320),
            (0, 320),
        ],
    )
    return scene


class Preview(tk.Canvas):
    def __init__(self, parent):
        super().__init__(parent, width=1, height=1, highlightthickness=0, background=BACKGROUND)
        self.sky = self.create_image(0, 0, anchor="nw")
        self.photo = None
        self.caption = tk.Text(
            self,
            width=1,
            height=1,
            background="#091d2d",
            foreground="white",
            borderwidth=0,
            highlightthickness=0,
            wrap="word",
            state="disabled",
            exportselection=False,
        )
        self.overlay = self.create_window(0, 0, anchor="sw", window=self.caption)
        self._text = ""
        self._scale = 1
        self._resize_job = None
        self.bind("<Configure>", self._resize)

    def destroy(self):
        if self._resize_job:
            self.after_cancel(self._resize_job)
        super().destroy()

    def update_overlay(self, text, scale):
        text = text or "No overlay yet"
        if text != self._text:
            self._text = text
            self.caption.configure(state="normal")
            self.caption.delete("1.0", "end")
            self.caption.insert("1.0", text)
            self.caption.configure(state="disabled")
        self._scale = scale
        self._resize()

    def _resize(self, _event=None):
        if self._resize_job:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(40, self.draw)

    def draw(self):
        if self._resize_job:
            self.after_cancel(self._resize_job)
            self._resize_job = None
        width, height = self.winfo_width(), self.winfo_height()
        if min(width, height) < 8:
            return
        if self.photo is None or (width, height) != (
            self.photo.width(),
            self.photo.height(),
        ):
            scene = ImageOps.fit(_landscape(), (width, height), method=Image.Resampling.BILINEAR)
            mask = Image.new("L", scene.size)
            ImageDraw.Draw(mask).rounded_rectangle(
                (0, 0, width - 1, height - 1), radius=round(11 * self._scale), fill=255
            )
            scene.putalpha(mask)
            self.photo = ImageTk.PhotoImage(scene, master=self)
            self.itemconfigure(self.sky, image=self.photo)
        size = round(max(18 * self._scale, min(width * 0.03, 30 * self._scale)))
        pad = round(18 * self._scale)
        font = ("Segoe UI Semibold", -size)
        self.caption.configure(font=font, padx=round(12 * self._scale), pady=round(7 * self._scale))
        # Measure with Tk's renderer and leave room for selecting/copying long overlays.
        item = self.create_text(
            0, 0, font=font, text=self._text, width=max(1, width - 4 * pad), anchor="nw"
        )
        left, top, right, bottom = self.bbox(item)
        self.delete(item)
        self.coords(self.overlay, pad, height - pad)
        self.itemconfigure(
            self.overlay,
            width=max(1, min(right - left + 2 * pad, width - 2 * pad)),
            height=max(1, min(bottom - top + pad, height - 2 * pad)),
        )

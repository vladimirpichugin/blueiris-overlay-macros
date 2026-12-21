"""Desktop theme and Windows DPI handling for Tk."""

import ctypes
import sys
from ctypes import wintypes
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk

NAVY = "#11263c"
INK = "#172f46"
MUTED = "#576e82"
BACKGROUND = "#f2f5f8"
ACCENT = "#087762"
FONT = "OverlayBody"
BOLD = "OverlayButton"
LOG = "OverlayLog"


def _photo(root, image):
    photo = ImageTk.PhotoImage(image, master=root)
    # Ttk's image elements live as long as the interpreter, including across windows.
    owner = root._root()
    if not hasattr(owner, "_overlay_images"):
        owner._overlay_images = []
    owner._overlay_images.append(photo)
    return photo


def _background(style, root, role, radius, colors):
    """Nine-slice backgrounds keep the corners round without resizing text or icons."""
    name = f"Overlay{role}{radius}.border"
    if name in style.element_names():
        return name

    def draw(fill, outline):
        # ttk tiles the centre for each repaint. A single-pixel tile stalls Tk on Windows.
        size = 2 * (radius + 1) + 64
        image = Image.new("RGBA", (size * 4, size * 4))
        ImageDraw.Draw(image).rounded_rectangle(
            (0, 0, image.width - 1, image.height - 1),
            radius=radius * 4,
            fill=fill,
            outline=outline,
            width=4,
        )
        return _photo(root, image.resize((size, size), Image.Resampling.LANCZOS))

    default, *states = colors
    style.element_create(
        name,
        "image",
        draw(*default),
        *((state, draw(*pair)) for state, *pair in states),
        border=radius + 1,
        padding=0,
        width=1,
        height=1,
        sticky="nsew",
    )
    return name


def configure(root, factor):
    def px(value):
        return round(value * factor)

    root.configure(background=BACKGROUND)
    style = ttk.Style(root)
    if style.theme_use() != "clam":
        style.theme_use("clam")
    fonts = root.tk.call("font", "names")
    for name, family in ((FONT, "Segoe UI"), (BOLD, "Segoe UI Semibold"), (LOG, "Consolas")):
        command = "configure" if name in fonts else "create"
        root.tk.call("font", command, name, "-family", family, "-size", -px(14))

    style.configure(".", font=FONT, foreground=INK, background="white", focuscolor=ACCENT)
    style.configure("TFrame", background=BACKGROUND)
    style.configure("Plain.TFrame", background="white")
    style.configure("Rail.TFrame", background=NAVY)
    style.configure("TLabel", background="white", foreground=INK)
    style.configure("Title.TLabel", background=BACKGROUND, font=("Segoe UI", -px(26), "bold"))
    style.configure("Heading.TLabel", font=("Segoe UI Semibold", -px(16)))
    style.configure("Hint.TLabel", foreground=MUTED, font=("Segoe UI", -px(13)))
    style.configure(
        "Version.TLabel", foreground="#9eb4c9", background=NAVY, font=("Segoe UI", -px(13))
    )
    style.configure(
        "Brand.TLabel", foreground="white", background=NAVY, font=("Segoe UI", -px(16), "bold")
    )
    surface = _background(style, root, "Card", px(12), [("white", "#dfe6ee")])
    style.configure("Card.TFrame", background=BACKGROUND)
    style.layout("Card.TFrame", [(surface, {"sticky": "nsew"})])

    button = _background(
        style,
        root,
        "Button",
        px(6),
        [
            ("white", "#c9d6e0"),
            ("disabled", "#edf2f6", "#dce5eb"),
            ("pressed", "#e2ebf0", "#90adbe"),
            ("active", "#f5fafc", "#90adbe"),
            ("focus", "white", ACCENT),
        ],
    )
    primary = _background(
        style,
        root,
        "Primary",
        px(6),
        [
            (ACCENT, ACCENT),
            ("disabled", "#edf2f6", "#dce5eb"),
            ("pressed", "#045c4c", "#045c4c"),
            ("active", "#045c4c", "#045c4c"),
            ("focus", ACCENT, NAVY),
        ],
    )
    nav = _background(
        style,
        root,
        "Nav",
        px(7),
        [
            (NAVY, None),
            ("focus", "#245067", ACCENT),
            ("selected", "#245067", None),
            ("active", "#1b3851", None),
        ],
    )

    def element(name, *children):
        options = {"sticky": "nsew"}
        if children:
            options["children"] = list(children)
        return name, options

    for role, border in (
        ("TButton", button),
        ("Primary.TButton", primary),
        ("Nav.TButton", nav),
        ("About.TMenubutton", nav),
    ):
        style.layout(role, [element(border, element("Button.padding", element("Button.label")))])
    line = int(root.tk.call("font", "metrics", BOLD, "-linespace"))
    style.configure(
        "TButton",
        font=BOLD,
        width=0,
        anchor="center",
        padding=(px(14), (px(38) - line) // 2),
        background="white",
    )
    style.map("TButton", background=[], foreground=[("disabled", "#8192a3")])
    style.configure("Header.TButton", background=BACKGROUND)
    style.configure("Primary.TButton", foreground="white", background=BACKGROUND)
    style.map("Primary.TButton", foreground=[("disabled", "#8192a3")])
    for name in ("Nav.TButton", "About.TMenubutton"):
        style.configure(
            name,
            font=FONT,
            anchor="w",
            padding=(px(13), (px(44) - line) // 2),
            background=NAVY,
            foreground="#c8d7e4",
            borderwidth=0,
            relief="flat",
        )
        style.map(
            name,
            background=[],
            foreground=[("selected", "white"), ("active", "white")],
            font=[("selected", BOLD)],
        )

    style.configure("Status.TLabel", foreground=MUTED, background=BACKGROUND)
    style.configure("Header.TCheckbutton", background=BACKGROUND)
    style.map("Header.TCheckbutton", background=[("active", BACKGROUND)])
    style.configure("TCheckbutton", indicatorsize=px(14), indicatormargin=(0, 0, px(5), 0))
    style.map("TCheckbutton", background=[("active", "white")])
    style.configure(
        "TEntry",
        padding=(px(9), px(7)),
        bordercolor="#bccedb",
        lightcolor="white",
        darkcolor="white",
    )
    style.map("TEntry", bordercolor=[("focus", ACCENT)], fieldbackground=[("readonly", "white")])
    root.option_add("*TEntry.font", FONT)
    style.configure(
        "TNotebook",
        background="white",
        borderwidth=0,
        tabmargins=0,
        bordercolor="white",
        lightcolor="white",
        darkcolor="white",
    )
    tab = _background(
        style,
        root,
        "Tab",
        px(6),
        [
            ("white", None),
            ("focus", "#e2f4ee", ACCENT),
            ("selected", "#e2f4ee", None),
            ("active", "#edf2f6", None),
        ],
    )
    style.layout(
        "TNotebook.Tab", [element(tab, element("Notebook.padding", element("Notebook.label")))]
    )
    style.configure(
        "TNotebook.Tab", font=BOLD, padding=(px(12), px(8)), foreground=MUTED, background="white"
    )
    style.map(
        "TNotebook.Tab",
        foreground=[("selected", ACCENT)],
        padding=[],
        expand=[],
        background=[("selected", "#e2f4ee"), ("active", "#edf2f6")],
    )
    style.configure("Vertical.TScrollbar", arrowsize=px(14))


_user32 = ctypes.windll.user32 if sys.platform == "win32" else None
if _user32:
    _user32.MonitorFromWindow.restype = wintypes.HMONITOR


class _MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("monitor", wintypes.RECT),
        ("work", wintypes.RECT),
        ("flags", wintypes.DWORD),
    ]


def enable_dpi_awareness():
    """The packaged app has a manifest. Set the same mode before Tk in python.exe."""
    if not _user32 or getattr(sys, "frozen", False):
        return
    set_context = getattr(_user32, "SetProcessDpiAwarenessContext", None)
    if set_context and set_context(ctypes.c_void_p(-4)):  # PER_MONITOR_AWARE_V2
        return
    _user32.SetProcessDPIAware()


def window_dpi(root):
    get_dpi = getattr(_user32, "GetDpiForWindow", None)
    if get_dpi:
        dpi = get_dpi(wintypes.HWND(root.winfo_id()))
        if dpi:
            return dpi
    return round(root.winfo_fpixels("1i"))


def available_size(root, dpi):
    if not _user32:
        return root.winfo_screenwidth(), root.winfo_screenheight() - 70
    monitor = _user32.MonitorFromWindow(wintypes.HWND(root.winfo_id()), 2)
    info = _MonitorInfo()
    info.size = ctypes.sizeof(info)
    if _user32.GetMonitorInfoW(wintypes.HMONITOR(monitor), ctypes.byref(info)):
        width = info.work.right - info.work.left
        height = info.work.bottom - info.work.top
    else:
        width, height = root.winfo_screenwidth(), root.winfo_screenheight()
    # Reserve the non-client area of a resizable window with a title bar.
    rect = wintypes.RECT(0, 0, width, height)
    adjust = getattr(_user32, "AdjustWindowRectExForDpi", None)
    if adjust:
        adjust(ctypes.byref(rect), 0x00CF0000, False, 0, dpi)  # WS_OVERLAPPEDWINDOW
    else:
        _user32.AdjustWindowRectEx(ctypes.byref(rect), 0x00CF0000, False, 0)
    return 2 * width - (rect.right - rect.left), 2 * height - (rect.bottom - rect.top)


def layout_metrics(parent):
    """Record original logical distances so changes of monitor never accumulate rounding."""
    for child in parent.winfo_children():
        if child.winfo_manager() == "grid":
            info = child.grid_info()
            for key in ("padx", "pady"):
                value = info[key]
                if value:
                    yield child, key, value if isinstance(value, tuple) else (value,)
        if isinstance(child, ttk.Frame) and (padding := child.cget("padding")):
            yield child, "padding", tuple(int(str(x)) for x in padding)
        yield from layout_metrics(child)


def scale_layout(metrics, factor):
    for child, key, distances in metrics:
        scaled = tuple(round(v * factor) for v in distances)
        if key == "padding":
            child.configure(padding=scaled)
        else:
            hidden = not child.winfo_manager()
            child.grid_configure(**{key: scaled if len(scaled) > 1 else scaled[0]})
            if hidden:
                child.grid_remove()

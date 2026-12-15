"""
TextZoneEditor.pyw

Municipal Nutrition Office - Mogpog. Visual editor for banner overlays
and profile management.
Developed by Jerome Laurente of MNO-Mogpog.

Double-click this file to open a window where you can:
  - Create a new PROFILE for a different department (e.g. "Municipal
    Health Office"), choosing whether it uses landscape photos, portrait
    photos, or both.
  - Upload that department's own header + banner artwork.
  - Click and drag directly on the banner image to draw the box where
    the event title text should be placed, with a live preview.
  - Switch between profiles any time using the dropdown at the top.

The main watermarking app (NutritionWatermark.pyw) automatically picks
up every profile you set up here.

ZOOMING IN FOR PRECISION
--------------------------
  - Use the [-] / [+] buttons, or "Fit to Window" / "1:1 Pixels".
  - Ctrl + mouse wheel zooms in/out centered on your cursor.
  - Plain mouse wheel scrolls up/down; Shift + wheel scrolls left/right.

FILES THIS APP EXPECTS NEXT TO IT (same folder as NutritionWatermark.pyw)
----------------------------------------------------------------------------
    TextZoneEditor.pyw
    watermark_core.py
    profiles/<profile_id>/overlays/...
    profiles/<profile_id>/zones.json
    fonts/LiberationSerif-Bold.ttf
"""

import os
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import watermark_core as core

VIEWPORT_W = 820
VIEWPORT_H = 520

MIN_DISPLAY_SCALE = 0.05   # 5% of real image size
MAX_DISPLAY_SCALE = 3.0    # 300% of real image size
ZOOM_STEP = 1.25

ORIENTATION_LABELS = {
    "landscape": "Landscape Banner",
    "portrait": "Portrait Banner",
}
LABEL_TO_ORIENTATION = {v: k for k, v in ORIENTATION_LABELS.items()}

SAMPLE_TEXT_DEFAULT = "Sample Event Title\nSecond Line"


def validate_transparency(path):
    """Returns True if the image looks like it has real transparency.
    Used to warn (not block) when someone uploads a flattened PNG that
    would cover the whole photo instead of just showing a ribbon shape."""
    try:
        img = Image.open(path)
        if img.mode != "RGBA":
            return False
        return img.getchannel("A").getextrema()[0] < 255
    except Exception:
        return True  # unknown - don't block on a read error


class NewProfileDialog(tk.Toplevel):
    def __init__(self, parent, on_create):
        super().__init__(parent)
        self.title("New Profile")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.on_create = on_create

        pad = {"padx": 14, "pady": 8}

        tk.Label(self, text="Department / Office Name:",
                 font=("Segoe UI", 10, "bold")).pack(anchor="w", **pad)
        self.name_var = tk.StringVar()
        entry = tk.Entry(self, textvariable=self.name_var, width=40, font=("Segoe UI", 11))
        entry.pack(padx=14)
        entry.focus_set()

        tk.Label(self, text="Which photo orientations will this profile use?",
                 font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=14, pady=(14, 4))
        self.landscape_var = tk.BooleanVar(value=True)
        self.portrait_var = tk.BooleanVar(value=True)
        tk.Checkbutton(self, text="Landscape (wider than tall)",
                       variable=self.landscape_var).pack(anchor="w", padx=24)
        tk.Checkbutton(self, text="Portrait (taller than wide)",
                       variable=self.portrait_var).pack(anchor="w", padx=24, pady=(0, 10))

        btn_row = tk.Frame(self)
        btn_row.pack(pady=14)
        tk.Button(btn_row, text="Cancel", command=self.destroy).pack(side="left", padx=6)
        tk.Button(btn_row, text="Create Profile", font=("Segoe UI", 10, "bold"),
                  bg="#5fa885", fg="white", command=self.submit).pack(side="left", padx=6, ipadx=8)

    def submit(self):
        name = self.name_var.get().strip()
        if not name:
            messagebox.showerror("Missing name", "Please enter a name for this profile.", parent=self)
            return
        orientations = []
        if self.landscape_var.get():
            orientations.append("landscape")
        if self.portrait_var.get():
            orientations.append("portrait")
        if not orientations:
            messagebox.showerror("Choose at least one",
                                  "Please select at least one orientation (landscape and/or portrait).",
                                  parent=self)
            return
        self.destroy()
        self.on_create(name, orientations)


class ZoneEditorApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("MNO Mogpog - Text Zone Editor")
        self.geometry("900x920")
        self.resizable(False, False)

        self.active_profile_id = None
        self.orientation = "landscape"

        self.raw_overlay = None       # original full-res PIL image (RGBA)
        self.cached_backdrop = None   # full-res overlay+sample-text, composited on gray
        self.base_scale = 1.0
        self.zoom_level = 1.0
        self.scale = 1.0
        self.display_w = 0
        self.display_h = 0
        self.tk_image = None
        self.current_box = None
        self.drag_start = None
        self.rect_id = None

        pad = {"padx": 12, "pady": 6}

        tk.Label(self, text="MNO Mogpog - Text Zone Editor",
                 font=("Segoe UI", 14, "bold")).pack(anchor="w", padx=12, pady=(12, 0))
        tk.Label(self, text="Developed by Jerome Laurente of MNO-Mogpog",
                 font=("Segoe UI", 9, "italic"), fg="#666666").pack(anchor="w", padx=12, pady=(0, 8))

        # --- profile row ------------------------------------------------------
        profile_row = tk.Frame(self)
        profile_row.pack(fill="x", **pad)
        tk.Label(profile_row, text="Profile:", width=10, anchor="w").pack(side="left")
        self.profile_var = tk.StringVar()
        self.profile_combo = ttk.Combobox(profile_row, textvariable=self.profile_var,
                                           state="readonly", width=32)
        self.profile_combo.pack(side="left", padx=4)
        self.profile_combo.bind("<<ComboboxSelected>>", self.on_profile_change)
        tk.Button(profile_row, text="New Profile...", command=self.open_new_profile_dialog).pack(side="left", padx=6)
        tk.Button(profile_row, text="Delete Profile", command=self.delete_active_profile).pack(side="left", padx=6)

        # --- orientation row ------------------------------------------------------
        orient_row = tk.Frame(self)
        orient_row.pack(fill="x", padx=12)
        tk.Label(orient_row, text="Editing:", width=10, anchor="w").pack(side="left")
        self.orientation_var = tk.StringVar(value=ORIENTATION_LABELS["landscape"])
        orient_combo = ttk.Combobox(orient_row, textvariable=self.orientation_var,
                                     values=list(ORIENTATION_LABELS.values()),
                                     state="readonly", width=20)
        orient_combo.pack(side="left", padx=4)
        orient_combo.bind("<<ComboboxSelected>>", self.on_orientation_change)

        tk.Button(orient_row, text="Set Header Image...",
                  command=lambda: self.upload_overlay("header")).pack(side="left", padx=(16, 4))
        tk.Button(orient_row, text="Set Banner Image...",
                  command=lambda: self.upload_overlay("banner")).pack(side="left", padx=4)

        self.status_var = tk.StringVar(value="")
        tk.Label(self, textvariable=self.status_var, fg="#555555").pack(anchor="w", padx=12, pady=(4, 0))

        # --- editor area (either the canvas UI, or an empty-state message) ------
        self.editor_container = tk.Frame(self)
        self.editor_container.pack(fill="both", padx=12, pady=6)

        self.empty_state_frame = tk.Frame(self.editor_container)
        tk.Label(self.empty_state_frame,
                 text="This orientation isn't set up for this profile yet.\n\n"
                      "Use \"Set Header Image...\" and \"Set Banner Image...\" above "
                      "(both are transparent PNGs) to get started.",
                 fg="#777777", justify="center", font=("Segoe UI", 11),
                 wraplength=700).pack(pady=80)

        self.canvas_state_frame = tk.Frame(self.editor_container)
        self._build_canvas_state_ui(self.canvas_state_frame)

        # --- buttons ------------------------------------------------------
        btn_row = tk.Frame(self)
        btn_row.pack(pady=10)
        tk.Button(btn_row, text="Reset to Default", command=self.reset_default,
                  font=("Segoe UI", 10)).pack(side="left", padx=6, ipadx=6, ipady=4)
        self.save_btn = tk.Button(btn_row, text="Save Zone", font=("Segoe UI", 12, "bold"),
                                   bg="#5fa885", fg="white", command=self.save_zone)
        self.save_btn.pack(side="left", padx=6, ipadx=14, ipady=6)

        tk.Label(self, text="Once saved, the main watermark app will automatically use "
                             "this profile and position - no other changes needed.",
                 fg="#777777").pack(anchor="w", padx=12, pady=(0, 8))

        self.refresh_profiles()

    # ------------------------------------------------------------------
    def _build_canvas_state_ui(self, parent):
        zoom_row = tk.Frame(parent)
        zoom_row.pack(fill="x")
        tk.Label(zoom_row, text="Zoom:").pack(side="left")
        tk.Button(zoom_row, text="-", width=3, command=self.zoom_out).pack(side="left", padx=2)
        self.zoom_pct_var = tk.StringVar(value="100%")
        tk.Label(zoom_row, textvariable=self.zoom_pct_var, width=6, anchor="center").pack(side="left")
        tk.Button(zoom_row, text="+", width=3, command=self.zoom_in).pack(side="left", padx=2)
        tk.Button(zoom_row, text="Fit to Window", command=self.zoom_fit).pack(side="left", padx=(12, 4))
        tk.Button(zoom_row, text="1:1 Pixels", command=self.zoom_actual).pack(side="left", padx=4)
        tk.Label(zoom_row, text="   (Ctrl + scroll wheel also zooms, centered on your cursor)",
                 fg="#888888").pack(side="left")

        tk.Label(parent, text="Click and drag on the image below to draw the box where "
                               "the event title text should go.",
                 fg="#333333", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(6, 0))

        canvas_frame = tk.Frame(parent)
        canvas_frame.pack(pady=8)

        self.canvas = tk.Canvas(canvas_frame, width=VIEWPORT_W, height=VIEWPORT_H,
                                 bg="#dddddd", cursor="crosshair")
        vbar = ttk.Scrollbar(canvas_frame, orient="vertical", command=self.canvas.yview)
        hbar = ttk.Scrollbar(canvas_frame, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=vbar.set, xscrollcommand=hbar.set)

        self.canvas.grid(row=0, column=0)
        vbar.grid(row=0, column=1, sticky="ns")
        hbar.grid(row=1, column=0, sticky="ew")

        self.canvas.bind("<Button-1>", self.on_press)
        self.canvas.bind("<B1-Motion>", self.on_drag)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)
        self.canvas.bind("<Enter>", lambda e: self.canvas.focus_set())
        self.canvas.bind("<Control-MouseWheel>", self.on_wheel_zoom)
        self.canvas.bind("<Control-Button-4>", self.on_wheel_zoom)
        self.canvas.bind("<Control-Button-5>", self.on_wheel_zoom)
        self.canvas.bind("<MouseWheel>", self.on_wheel_pan_v)
        self.canvas.bind("<Shift-MouseWheel>", self.on_wheel_pan_h)
        self.canvas.bind("<Button-4>", self.on_wheel_pan_v)
        self.canvas.bind("<Button-5>", self.on_wheel_pan_v)

        self.coords_var = tk.StringVar(value="No box drawn yet.")
        tk.Label(parent, textvariable=self.coords_var, fg="#555555").pack(anchor="w")

        tk.Label(parent, text="Sample text for preview (won't be saved anywhere):",
                 fg="#555555").pack(anchor="w", pady=(8, 0))
        self.sample_text = tk.Text(parent, height=2, width=60, font=("Segoe UI", 10))
        self.sample_text.pack(pady=4)
        self.sample_text.insert("1.0", SAMPLE_TEXT_DEFAULT)
        self.sample_text.bind("<KeyRelease>", lambda e: self.rebuild_full_preview())

    # ------------------------------------------------------------------
    # Profile management
    # ------------------------------------------------------------------
    def refresh_profiles(self, select_id=None):
        profiles = core.list_profiles()
        self.profile_map = {}
        labels = []
        for pid, name, orientations in profiles:
            labels.append(name)
            self.profile_map[name] = pid

        self.profile_combo.configure(values=labels)

        if not labels:
            self.profile_var.set("")
            self.active_profile_id = None
            self.status_var.set("No profiles yet. Click \"New Profile...\" to create one.")
            self.show_empty_state()
            return

        target_id = select_id or core.get_last_used_profile_id()
        target_label = None
        for label, pid in self.profile_map.items():
            if pid == target_id:
                target_label = label
                break
        if target_label is None:
            target_label = labels[0]

        self.profile_var.set(target_label)
        self.on_profile_change()

    def on_profile_change(self, event=None):
        pid = self.profile_map.get(self.profile_var.get())
        if not pid:
            return
        self.active_profile_id = pid
        core.set_last_used_profile(pid)
        self.load_orientation(self.orientation)

    def open_new_profile_dialog(self):
        NewProfileDialog(self, on_create=self.handle_new_profile)

    def handle_new_profile(self, name, orientations):
        pid = core.create_profile(name, orientations)
        self.refresh_profiles(select_id=pid)
        messagebox.showinfo(
            "Profile created",
            f"\"{name}\" created.\n\nNow use \"Set Header Image...\" and "
            f"\"Set Banner Image...\" above to upload artwork for each "
            f"orientation you selected."
        )

    def delete_active_profile(self):
        if not self.active_profile_id:
            return
        name = core.profile_name(self.active_profile_id)
        if not messagebox.askyesno(
            "Delete profile",
            f"Delete \"{name}\" and all its overlay images?\nThis cannot be undone."
        ):
            return
        core.delete_profile(self.active_profile_id)
        self.refresh_profiles()

    # ------------------------------------------------------------------
    # Orientation / overlay loading
    # ------------------------------------------------------------------
    def on_orientation_change(self, event=None):
        label = self.orientation_var.get()
        self.load_orientation(LABEL_TO_ORIENTATION[label])

    def load_orientation(self, orientation):
        self.orientation = orientation
        self.orientation_var.set(ORIENTATION_LABELS[orientation])

        if not self.active_profile_id:
            self.show_empty_state()
            return

        usable = core.profile_has_usable_orientation(self.active_profile_id, orientation)
        if not usable:
            in_profile = orientation in core.profile_orientations(self.active_profile_id)
            if in_profile:
                self.status_var.set(f"{ORIENTATION_LABELS[orientation]}: missing header and/or banner image.")
            else:
                self.status_var.set(f"{ORIENTATION_LABELS[orientation]} is not part of this profile yet.")
            self.show_empty_state()
            return

        path = core.profile_overlay_path(self.active_profile_id, "banner", orientation)
        self.raw_overlay = Image.open(path).convert("RGBA")
        img_w, img_h = self.raw_overlay.size
        self.base_scale = min(VIEWPORT_W / img_w, VIEWPORT_H / img_h, 1.0)
        self.zoom_level = 1.0

        self.current_box = core.profile_get_zone(self.active_profile_id, orientation, image_size=(img_w, img_h))
        self.status_var.set(f"{ORIENTATION_LABELS[orientation]}: ready to edit.")
        self.show_canvas_state()
        self.rebuild_full_preview()
        self.canvas.xview_moveto(0)
        self.canvas.yview_moveto(0)

    def show_empty_state(self):
        self.canvas_state_frame.pack_forget()
        self.empty_state_frame.pack(fill="both", expand=True)

    def show_canvas_state(self):
        self.empty_state_frame.pack_forget()
        self.canvas_state_frame.pack(fill="both", expand=True)

    # ------------------------------------------------------------------
    def upload_overlay(self, part):
        if not self.active_profile_id:
            messagebox.showwarning("No profile", "Please create or select a profile first.")
            return

        kind_label = "header" if part == "header" else "banner"
        path = filedialog.askopenfilename(
            title=f"Select the {kind_label} image for {ORIENTATION_LABELS[self.orientation]} "
                  f"(PNG with transparent background)",
            filetypes=[("PNG images", "*.png")]
        )
        if not path:
            return

        if not validate_transparency(path):
            proceed = messagebox.askyesno(
                "No transparency detected",
                "This image doesn't appear to have a transparent background.\n"
                "It may cover your whole photo instead of just showing the "
                "logo/ribbon shape.\n\nUse it anyway?"
            )
            if not proceed:
                return

        core.add_orientation_to_profile(self.active_profile_id, self.orientation)
        core.set_profile_overlay(self.active_profile_id, self.orientation, part, path)
        self.refresh_profiles(select_id=self.active_profile_id)
        self.load_orientation(self.orientation)

    # ------------------------------------------------------------------
    # Zoom controls
    # ------------------------------------------------------------------
    def zoom_to(self, new_zoom_level, anchor_widget=None):
        if self.raw_overlay is None:
            return

        old_scale = self.scale if self.scale else self.base_scale
        if anchor_widget is None:
            anchor_widget = (VIEWPORT_W / 2, VIEWPORT_H / 2)
        ax, ay = anchor_widget

        canvas_x_before = self.canvas.canvasx(ax)
        canvas_y_before = self.canvas.canvasy(ay)
        real_x = canvas_x_before / old_scale
        real_y = canvas_y_before / old_scale

        min_zoom = MIN_DISPLAY_SCALE / self.base_scale
        max_zoom = MAX_DISPLAY_SCALE / self.base_scale
        self.zoom_level = max(min_zoom, min(max_zoom, new_zoom_level))

        self.render_and_show()

        new_scale = self.scale
        canvas_x_target = real_x * new_scale
        canvas_y_target = real_y * new_scale
        scroll_left = canvas_x_target - ax
        scroll_top = canvas_y_target - ay

        if self.display_w > 0:
            self.canvas.xview_moveto(max(0.0, scroll_left / self.display_w))
        if self.display_h > 0:
            self.canvas.yview_moveto(max(0.0, scroll_top / self.display_h))

    def zoom_in(self):
        self.zoom_to(self.zoom_level * ZOOM_STEP)

    def zoom_out(self):
        self.zoom_to(self.zoom_level / ZOOM_STEP)

    def zoom_fit(self):
        self.zoom_to(1.0)
        self.canvas.xview_moveto(0)
        self.canvas.yview_moveto(0)

    def zoom_actual(self):
        if self.base_scale <= 0:
            return
        self.zoom_to(1.0 / self.base_scale)

    def on_wheel_zoom(self, event):
        going_in = getattr(event, "delta", 0) > 0 or getattr(event, "num", None) == 4
        factor = ZOOM_STEP if going_in else (1 / ZOOM_STEP)
        self.zoom_to(self.zoom_level * factor, anchor_widget=(event.x, event.y))

    def on_wheel_pan_v(self, event):
        delta = getattr(event, "delta", 0)
        if delta:
            steps = -1 if delta > 0 else 1
        else:
            steps = -1 if getattr(event, "num", None) == 4 else 1
        self.canvas.yview_scroll(steps, "units")

    def on_wheel_pan_h(self, event):
        delta = getattr(event, "delta", 0)
        if delta:
            steps = -1 if delta > 0 else 1
        else:
            steps = -1 if getattr(event, "num", None) == 4 else 1
        self.canvas.xview_scroll(steps, "units")

    # ------------------------------------------------------------------
    # Mouse handling - drawing the box (zoom/pan aware via canvasx/canvasy)
    # ------------------------------------------------------------------
    def on_press(self, event):
        x = self.canvas.canvasx(event.x)
        y = self.canvas.canvasy(event.y)
        x = max(0, min(x, self.display_w))
        y = max(0, min(y, self.display_h))
        self.drag_start = (x, y)
        if self.rect_id:
            self.canvas.delete(self.rect_id)
        self.rect_id = self.canvas.create_rectangle(
            x, y, x, y, outline="#ff3b30", width=2, dash=(5, 3)
        )

    def on_drag(self, event):
        if not self.drag_start or self.rect_id is None:
            return
        x = self.canvas.canvasx(event.x)
        y = self.canvas.canvasy(event.y)
        x = max(0, min(x, self.display_w))
        y = max(0, min(y, self.display_h))
        sx, sy = self.drag_start
        self.canvas.coords(self.rect_id, sx, sy, x, y)

    def on_release(self, event):
        if not self.drag_start or self.rect_id is None:
            return
        x = self.canvas.canvasx(event.x)
        y = self.canvas.canvasy(event.y)
        x = max(0, min(x, self.display_w))
        y = max(0, min(y, self.display_h))
        sx, sy = self.drag_start
        left, right = sorted((sx, x))
        top, bottom = sorted((sy, y))

        if (right - left) < 4 or (bottom - top) < 4:
            self.drag_start = None
            return

        real_box = (
            round(left / self.scale), round(top / self.scale),
            round(right / self.scale), round(bottom / self.scale),
        )
        self.current_box = real_box
        self.drag_start = None
        self.rebuild_full_preview()

    # ------------------------------------------------------------------
    def get_sample_lines(self):
        text = self.sample_text.get("1.0", "end").strip()
        return [ln for ln in text.split("\n") if ln.strip()] or ["Sample Text"]

    def rebuild_full_preview(self):
        if self.raw_overlay is None or self.current_box is None:
            return
        lines = self.get_sample_lines()
        try:
            preview = core.render_banner_with_text(
                self.raw_overlay, self.current_box, lines, core.FONT_PATH
            )
        except Exception as e:
            self.coords_var.set(f"Preview error: {e}")
            return

        backdrop = Image.new("RGBA", preview.size, (230, 230, 230, 255))
        backdrop.alpha_composite(preview)
        self.cached_backdrop = backdrop
        self.render_and_show()

    def render_and_show(self):
        if self.cached_backdrop is None:
            return

        actual_scale = self.base_scale * self.zoom_level
        disp_w = max(1, round(self.cached_backdrop.width * actual_scale))
        disp_h = max(1, round(self.cached_backdrop.height * actual_scale))
        display_img = self.cached_backdrop.resize((disp_w, disp_h), Image.LANCZOS).convert("RGB")

        self.tk_image = ImageTk.PhotoImage(display_img)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor="nw", image=self.tk_image)
        self.canvas.configure(scrollregion=(0, 0, disp_w, disp_h))

        self.scale = actual_scale
        self.display_w, self.display_h = disp_w, disp_h

        if self.current_box:
            l, t, r, b = self.current_box
            self.rect_id = self.canvas.create_rectangle(
                l * actual_scale, t * actual_scale, r * actual_scale, b * actual_scale,
                outline="#ff3b30", width=2, dash=(5, 3)
            )
            self.coords_var.set(
                f"Box (real image pixels): left={l}, top={t}, right={r}, bottom={b}   "
                f"(size {r - l} x {b - t})"
            )

        self.zoom_pct_var.set(f"{round(actual_scale * 100)}%")

    # ------------------------------------------------------------------
    def reset_default(self):
        if not self.active_profile_id or self.raw_overlay is None:
            return
        default_box = core.profile_default_zone(
            self.active_profile_id, self.orientation, image_size=self.raw_overlay.size
        )
        if default_box:
            self.current_box = default_box
            self.rebuild_full_preview()

    def save_zone(self):
        if not self.active_profile_id:
            messagebox.showwarning("No profile", "Please select a profile first.")
            return
        if not self.current_box:
            messagebox.showwarning("No box drawn", "Please draw a box on the image first.")
            return
        ok = core.profile_save_zone(self.active_profile_id, self.orientation, self.current_box)
        if ok:
            messagebox.showinfo(
                "Saved",
                f"Text zone saved for {ORIENTATION_LABELS[self.orientation]} "
                f"in \"{core.profile_name(self.active_profile_id)}\".\n\n"
                "The main watermark app will use this automatically next time "
                "you run it - no other changes needed."
            )
        else:
            messagebox.showerror("Error", "Could not save the zone file.")


if __name__ == "__main__":
    missing = core.missing_required_files()
    if missing:
        msg = "Missing required file(s):\n" + "\n".join(missing)
        try:
            messagebox.showerror("Missing files", msg)
        except Exception:
            print(msg)
        sys.exit(1)

    app = ZoneEditorApp()
    app.mainloop()

"""
NutritionWatermark.pyw

Municipal Nutrition Office - Mogpog photo watermarking tool.
Developed by Jerome Laurente of MNO-Mogpog.

Double-click this file to open a simple window (no command line needed).
Pick a profile, type the event title, pick your photos folder, click
"Apply Watermark".

PROFILES
--------
A "profile" is one department/office's own header + banner overlay
artwork (e.g. "Municipal Nutrition Office", "Municipal Health Office").
Each profile can support landscape photos only, portrait only, or both -
whatever that department actually has designed.

Use the "Manage Profiles..." button (or open TextZoneEditor.pyw directly)
to create new profiles, upload their overlay artwork, and draw where the
event text should go for each one.

WHAT IT DOES
------------
For every photo in the folder you pick, this app:
  1. Adds the selected profile's header (logos + office name) to the TOP
     of the photo.
  2. Draws your event title INSIDE that profile's banner ribbon and adds
     it to the BOTTOM of the photo.
  3. Automatically uses the landscape or portrait overlay depending on
     each photo's own orientation. Photos of an orientation the active
     profile doesn't support are simply skipped (and reported in the log)
     rather than causing an error.
  4. Automatically shrinks the event title text so it always fits neatly
     inside the ribbon shape and never spills outside it.
  5. Saves everything into a NEW output folder (auto-created as
     "watermarked" inside your photos folder) - your originals are
     never modified.
  6. Optionally shrinks large photos to a max width to save file size.

QUALITY OF LIFE FEATURES
--------------------------
  - Preview button: watermark just ONE photo first so you can check it.
  - Remembers your last event title, folders, and active profile.
  - Warns before overwriting files that already exist in the output folder.
  - "Open Output Folder" button once processing finishes.
  - Progress bar so you can see how far along a big batch is.

FILES THIS APP EXPECTS NEXT TO IT (don't move/separate them)
--------------------------------------------------------------
    NutritionWatermark.pyw
    TextZoneEditor.pyw
    watermark_core.py
    profiles/<profile_id>/overlays/...
    profiles/<profile_id>/zones.json
    fonts/LiberationSerif-Bold.ttf
"""

import os
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import watermark_core as core

ZONE_EDITOR_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "TextZoneEditor.pyw")


def open_path(path):
    """Opens a file or folder with whatever the OS considers default."""
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)  # noqa: this only exists on Windows
        elif sys.platform == "darwin":
            subprocess.run(["open", path], check=False)
        else:
            subprocess.run(["xdg-open", path], check=False)
        return True
    except Exception:
        return False


def describe_orientations(orientations):
    if set(orientations) == {"landscape", "portrait"}:
        return "Landscape + Portrait"
    if orientations == ["landscape"]:
        return "Landscape only"
    if orientations == ["portrait"]:
        return "Portrait only"
    return ", ".join(orientations) if orientations else "no overlays yet"


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.settings = core.load_settings()

        self.title("MNO Mogpog - Photo Watermark Tool")
        self.geometry("660x820")
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

        self.input_dir = tk.StringVar(value=self.settings.get("last_input_dir", ""))
        self.output_dir = tk.StringVar(value=self.settings.get("last_output_dir", ""))
        self.resize_enabled = tk.BooleanVar(value=self.settings.get("resize_enabled", False))
        self.max_width_var = tk.StringVar(value=str(self.settings.get("max_width", 1920)))

        self.profile_map = {}   # display label -> profile_id
        self.profile_var = tk.StringVar(value="")

        pad = {"padx": 12, "pady": 6}

        # --- Title + credit -------------------------------------------------
        tk.Label(self, text="MNO Mogpog - Photo Watermark Tool",
                 font=("Segoe UI", 14, "bold")).pack(anchor="w", padx=12, pady=(12, 0))
        tk.Label(self, text="Developed by Jerome Laurente of MNO-Mogpog",
                 font=("Segoe UI", 9, "italic"), fg="#666666").pack(anchor="w", padx=12, pady=(0, 8))

        # --- Profile selector ------------------------------------------------------
        profile_row = tk.Frame(self)
        profile_row.pack(fill="x", **pad)
        tk.Label(profile_row, text="Profile:", width=16, anchor="w").pack(side="left")
        self.profile_combo = ttk.Combobox(profile_row, textvariable=self.profile_var,
                                           state="readonly", width=40)
        self.profile_combo.pack(side="left", fill="x", expand=True)
        self.profile_combo.bind("<<ComboboxSelected>>", self.on_profile_change)
        tk.Button(profile_row, text="Manage Profiles...",
                  command=self.open_zone_editor).pack(side="left", padx=6)

        self.profile_info_var = tk.StringVar(value="")
        tk.Label(self, textvariable=self.profile_info_var, fg="#555555").pack(anchor="w", padx=12)

        # --- HEIC support banner (only shown if pillow-heif isn't installed) ---
        self.heic_banner = tk.Frame(self, bg="#fff3cd")
        tk.Label(
            self.heic_banner,
            text="iPhone photos (.HEIC) won't be processed until HEIC support is installed.",
            bg="#fff3cd", fg="#5c4a1a", wraplength=460, justify="left",
        ).pack(side="left", padx=(12, 6), pady=6)
        self.heic_install_btn = tk.Button(
            self.heic_banner, text="Install HEIC Support",
            command=self.install_heic_support,
        )
        self.heic_install_btn.pack(side="left", padx=6, pady=6)
        self.refresh_heic_banner()

        # --- Event title ------------------------------------------------------
        tk.Label(self, text="Event Title (goes inside the banner ribbon)",
                 font=("Segoe UI", 10, "bold")).pack(anchor="w", **pad)
        tk.Label(self, text="Press Enter for a line break, or leave it as one "
                             "line and it will still fit automatically.",
                 fg="#555555").pack(anchor="w", padx=12)

        self.title_text = tk.Text(self, height=3, width=60, font=("Segoe UI", 11))
        self.title_text.pack(padx=12, pady=6)
        self.title_text.insert("1.0", self.settings.get("last_event_title", ""))

        # --- Photos folder ------------------------------------------------------
        row1 = tk.Frame(self)
        row1.pack(fill="x", **pad)
        tk.Label(row1, text="Photos Folder:", width=16, anchor="w").pack(side="left")
        tk.Entry(row1, textvariable=self.input_dir).pack(side="left", fill="x", expand=True)
        tk.Button(row1, text="Browse...", command=self.pick_input).pack(side="left", padx=6)

        # --- Save to folder ------------------------------------------------------
        row2 = tk.Frame(self)
        row2.pack(fill="x", **pad)
        tk.Label(row2, text="Save To Folder:", width=16, anchor="w").pack(side="left")
        tk.Entry(row2, textvariable=self.output_dir).pack(side="left", fill="x", expand=True)
        tk.Button(row2, text="Browse...", command=self.pick_output).pack(side="left", padx=6)

        tk.Label(self, text="Auto-filled as a \"watermarked\" folder inside your photos "
                             "folder. Change it above if you want a different location - "
                             "it will be created automatically either way.",
                 fg="#555555", wraplength=620, justify="left").pack(anchor="w", padx=12)

        # --- Resize option ------------------------------------------------------
        row3 = tk.Frame(self)
        row3.pack(fill="x", **pad)
        tk.Checkbutton(row3, text="Shrink large photos to max width:",
                        variable=self.resize_enabled).pack(side="left")
        tk.Entry(row3, textvariable=self.max_width_var, width=6).pack(side="left", padx=4)
        tk.Label(row3, text="px  (smaller files, faster to upload/share)",
                 fg="#555555").pack(side="left")

        # --- Buttons ------------------------------------------------------
        btn_row = tk.Frame(self)
        btn_row.pack(pady=10)

        self.preview_btn = tk.Button(
            btn_row, text="Preview 1 Photo", font=("Segoe UI", 10),
            command=self.start_preview
        )
        self.preview_btn.pack(side="left", padx=6, ipadx=6, ipady=4)

        self.run_btn = tk.Button(
            btn_row, text="Apply Watermark", font=("Segoe UI", 12, "bold"),
            bg="#5fa885", fg="white", command=self.start_run
        )
        self.run_btn.pack(side="left", padx=6, ipadx=10, ipady=6)

        self.open_folder_btn = tk.Button(
            btn_row, text="Open Output Folder", font=("Segoe UI", 10),
            command=self.open_output_folder
        )
        self.open_folder_btn.pack(side="left", padx=6, ipadx=6, ipady=4)

        # --- Progress bar ------------------------------------------------------
        self.progress_label_var = tk.StringVar(value="")
        tk.Label(self, textvariable=self.progress_label_var, fg="#333333").pack(anchor="w", padx=12)
        self.progress_bar = ttk.Progressbar(self, orient="horizontal", length=620, mode="determinate")
        self.progress_bar.pack(padx=12, pady=(0, 8))

        # --- Log ------------------------------------------------------
        tk.Label(self, text="Log:", anchor="w").pack(anchor="w", padx=12)
        self.log_box = tk.Text(self, height=13, width=78, state="disabled",
                                bg="#f5f5f5", font=("Consolas", 9))
        self.log_box.pack(padx=12, pady=6)

        self.refresh_profiles(select_id=self.settings.get("last_profile_id"))

    # ------------------------------------------------------------------
    # Profiles
    # ------------------------------------------------------------------
    def refresh_profiles(self, select_id=None):
        profiles = core.list_profiles()
        self.profile_map = {}
        labels = []
        for pid, name, orientations in profiles:
            label = f"{name}  ({describe_orientations(orientations)})"
            self.profile_map[label] = pid
            labels.append(label)

        self.profile_combo.configure(values=labels)

        if not labels:
            self.profile_var.set("")
            self.profile_info_var.set(
                "No profiles yet. Click \"Manage Profiles...\" to create one."
            )
            self.set_buttons_enabled(False)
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
        self.set_buttons_enabled(True)
        self.on_profile_change()

    def on_profile_change(self, event=None):
        pid = self.profile_map.get(self.profile_var.get())
        if not pid:
            return
        core.set_last_used_profile(pid)
        orientations = core.profile_orientations(pid)
        usable = [o for o in orientations if core.profile_has_usable_orientation(pid, o)]
        if not usable:
            self.profile_info_var.set(
                "This profile has no overlay images yet - add them in Manage Profiles."
            )
            self.set_buttons_enabled(False)
        else:
            self.profile_info_var.set(f"This profile supports: {describe_orientations(usable)}")
            self.set_buttons_enabled(True)

    def get_active_profile_id(self):
        return self.profile_map.get(self.profile_var.get())

    def open_zone_editor(self):
        try:
            subprocess.Popen([sys.executable, ZONE_EDITOR_PATH])
        except Exception as e:
            messagebox.showerror("Couldn't open", f"Couldn't open Text Zone Editor:\n{e}")
            return
        messagebox.showinfo(
            "Text Zone Editor opened",
            "Manage your profiles in the new window.\n\n"
            "Come back here and click this app's profile dropdown again "
            "afterward to refresh the list."
        )

    # ------------------------------------------------------------------
    # HEIC support (iPhone photos)
    # ------------------------------------------------------------------
    def refresh_heic_banner(self):
        if core.HEIC_SUPPORTED:
            self.heic_banner.pack_forget()
        else:
            # Only shown when unsupported; safe to pack() plainly since it's
            # created (and first packed) right after the profile info label,
            # before any other widgets exist below it.
            self.heic_banner.pack(fill="x", padx=12, pady=(0, 6))

    def install_heic_support(self):
        self.heic_install_btn.configure(state="disabled", text="Installing...")
        self.log("")

        def worker():
            core.install_heic_support(log=self.log)

            def finish():
                self.heic_install_btn.configure(state="normal", text="Install HEIC Support")
                self.refresh_heic_banner()
                if core.HEIC_SUPPORTED:
                    messagebox.showinfo(
                        "HEIC support installed",
                        "iPhone (.HEIC) photos will now be converted automatically."
                    )
                else:
                    messagebox.showerror(
                        "Install failed",
                        "Couldn't install HEIC support. Check the log below for details, "
                        "and make sure this computer has an internet connection."
                    )
            self.after(0, finish)

        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------------
    # Folder pickers
    # ------------------------------------------------------------------
    def pick_input(self):
        folder = filedialog.askdirectory(title="Select the folder with your photos")
        if folder:
            self.input_dir.set(folder)
            self.output_dir.set(os.path.join(folder, "watermarked"))

    def pick_output(self):
        folder = filedialog.askdirectory(title="Select where to save watermarked photos")
        if folder:
            self.output_dir.set(folder)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def get_event_lines(self):
        text = self.title_text.get("1.0", "end").strip()
        return text.split("\n")

    def get_max_width(self):
        if not self.resize_enabled.get():
            return None
        try:
            value = int(self.max_width_var.get())
            return max(200, value)
        except ValueError:
            return None

    def log(self, message):
        def _write():
            self.log_box.configure(state="normal")
            self.log_box.insert("end", message + "\n")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")
        self.after(0, _write)

    def set_buttons_enabled(self, enabled):
        state = "normal" if enabled else "disabled"
        self.run_btn.configure(state=state)
        self.preview_btn.configure(state=state)

    def persist_current_settings(self):
        self.settings.update({
            "last_event_title": self.title_text.get("1.0", "end").strip(),
            "last_input_dir": self.input_dir.get().strip(),
            "last_output_dir": self.output_dir.get().strip(),
            "resize_enabled": self.resize_enabled.get(),
            "max_width": self.get_max_width() or 1920,
            "last_profile_id": self.get_active_profile_id(),
        })
        core.save_settings(self.settings)

    # ------------------------------------------------------------------
    # Preview
    # ------------------------------------------------------------------
    def start_preview(self):
        pid = self.get_active_profile_id()
        if not pid:
            messagebox.showerror("No profile", "Please select a profile first.")
            return

        in_dir = self.input_dir.get().strip()
        if not in_dir or not os.path.isdir(in_dir):
            messagebox.showerror("Missing folder", "Please select a valid photos folder.")
            return

        event_lines = self.get_event_lines()
        max_width = self.get_max_width()

        self.set_buttons_enabled(False)
        self.log("Generating preview...")

        def worker():
            try:
                path = core.generate_preview(in_dir, event_lines, pid, max_width=max_width)
            except Exception as e:
                path = None
                self.log(f"Preview failed: {e}")

            def finish():
                self.set_buttons_enabled(True)
                if path:
                    self.log(f"Preview saved: {path}")
                    if not open_path(path):
                        messagebox.showinfo("Preview ready", f"Preview saved to:\n{path}")
                else:
                    self.log("No compatible photo found to preview.")
                    messagebox.showwarning(
                        "No photo found",
                        "Couldn't find a photo in that folder matching an orientation "
                        "this profile supports."
                    )
            self.after(0, finish)

        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------------
    # Main batch run
    # ------------------------------------------------------------------
    def start_run(self):
        pid = self.get_active_profile_id()
        if not pid:
            messagebox.showerror("No profile", "Please select a profile first.")
            return

        in_dir = self.input_dir.get().strip()
        out_dir = self.output_dir.get().strip()
        event_text = self.title_text.get("1.0", "end").strip()

        if not in_dir or not os.path.isdir(in_dir):
            messagebox.showerror("Missing folder", "Please select a valid photos folder.")
            return
        if not out_dir:
            out_dir = os.path.join(in_dir, "watermarked")
            self.output_dir.set(out_dir)
        if not event_text:
            messagebox.showerror("Missing event title", "Please type an event title.")
            return

        files = core.list_supported_files(in_dir)
        if not files:
            messagebox.showwarning("No photos found", "No supported image files found in that folder.")
            return

        conflicts = core.find_existing_conflicts(in_dir, out_dir)
        if conflicts:
            proceed = messagebox.askyesno(
                "Files already exist",
                f"{len(conflicts)} file(s) in the output folder already have the same "
                f"name and will be OVERWRITTEN:\n\n"
                + "\n".join(conflicts[:10])
                + ("\n..." if len(conflicts) > 10 else "")
                + "\n\nContinue?"
            )
            if not proceed:
                return

        event_lines = event_text.split("\n")
        max_width = self.get_max_width()

        self.persist_current_settings()
        self.set_buttons_enabled(False)
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")
        self.progress_bar.configure(maximum=len(files), value=0)
        self.progress_label_var.set(f"0 / {len(files)}")

        def worker():
            core.run_batch(
                in_dir, out_dir, event_lines, pid,
                log=self.log,
                done_callback=self.on_done,
                progress_callback=self.on_progress,
                max_width=max_width,
            )

        threading.Thread(target=worker, daemon=True).start()

    def on_progress(self, i, total, fname):
        def _update():
            self.progress_bar.configure(maximum=total, value=i)
            self.progress_label_var.set(f"{i} / {total} - {fname}")
        self.after(0, _update)

    def on_done(self, success):
        def _finish():
            self.set_buttons_enabled(True)
            if success:
                self.progress_label_var.set("Done!")
                open_now = messagebox.askyesno(
                    "Done", "Watermarking complete!\nOpen the output folder now?"
                )
                if open_now:
                    self.open_output_folder()
        self.after(0, _finish)

    # ------------------------------------------------------------------
    # Open output folder
    # ------------------------------------------------------------------
    def open_output_folder(self):
        out_dir = self.output_dir.get().strip()
        if not out_dir or not os.path.isdir(out_dir):
            messagebox.showinfo("Folder not found",
                                 "That output folder doesn't exist yet.\n"
                                 "Run \"Apply Watermark\" at least once first.")
            return
        if not open_path(out_dir):
            messagebox.showinfo("Output folder", out_dir)

    # ------------------------------------------------------------------
    def on_close(self):
        self.persist_current_settings()
        self.destroy()


if __name__ == "__main__":
    missing = core.missing_required_files()
    if missing:
        msg = "Missing required file(s):\n" + "\n".join(missing)
        try:
            messagebox.showerror("Missing files", msg)
        except Exception:
            print(msg)
        sys.exit(1)

    app = App()
    app.mainloop()

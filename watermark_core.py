"""
watermark_core.py

Core image-processing logic for the MNO Mogpog photo watermark tool.
No GUI code here on purpose, so this can be tested/reused independently.

PROFILE SYSTEM
--------------
A "profile" is one department/office's own set of overlay artwork:
    profiles/<profile_id>/overlays/header_landscape.png   (optional)
    profiles/<profile_id>/overlays/banner_landscape.png   (optional)
    profiles/<profile_id>/overlays/header_portrait.png    (optional)
    profiles/<profile_id>/overlays/banner_portrait.png    (optional)
    profiles/<profile_id>/zones.json   (where the event text goes, per orientation)

A profile can be landscape-only, portrait-only, or both - whatever the
department actually designed. profiles.json is the registry of all
profiles and which one was last used.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

from PIL import Image, ImageDraw, ImageFont

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
    HEIC_SUPPORTED = True
except ImportError:
    HEIC_SUPPORTED = False


def install_heic_support(log=print):
    """Installs pillow-heif into the current Python environment via pip,
    then re-registers the HEIF opener so HEIC support turns on immediately
    without needing to restart the app. Returns True on success.

    Meant for non-technical users clicking a button in the GUI - no
    terminal needed. Safe to call even if it's already installed."""
    global HEIC_SUPPORTED, pillow_heif

    log("Installing HEIC support (pillow-heif)...")
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--quiet", "pillow-heif"],
            capture_output=True, text=True, timeout=180,
        )
    except Exception as e:
        log(f"Install failed to run: {e}")
        return False

    if result.returncode != 0:
        log("Install failed:")
        log(result.stderr.strip() or result.stdout.strip() or "(no error output)")
        log("Make sure this computer is connected to the internet and try again.")
        return False

    try:
        import pillow_heif as _pillow_heif
        _pillow_heif.register_heif_opener()
        pillow_heif = _pillow_heif
        HEIC_SUPPORTED = True
        log("HEIC support installed successfully.")
        return True
    except ImportError as e:
        log(f"Installed, but failed to load: {e}")
        return False

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FONT_PATH = os.path.join(BASE_DIR, "fonts", "LiberationSerif-Bold.ttf")
SETTINGS_PATH = os.path.join(BASE_DIR, "settings.json")

PROFILES_DIR = os.path.join(BASE_DIR, "profiles")
PROFILES_REGISTRY_PATH = os.path.join(BASE_DIR, "profiles.json")

# legacy (pre-profile-system) single-overlay layout, used only for one-time
# migration so nobody loses their existing MNO setup when upgrading
LEGACY_OVERLAY_DIR = os.path.join(BASE_DIR, "overlays")
LEGACY_ZONES_PATH = os.path.join(BASE_DIR, "zones.json")

BUILTIN_PROFILE_ID = "municipal_nutrition_office"
BUILTIN_PROFILE_NAME = "Municipal Nutrition Office"

# The original MNO ribbon's measured safe zone - used as the fallback
# default ONLY for the built-in MNO profile (other/new profiles get a
# generic relative fallback computed from their own image size instead,
# since we have no idea where a brand new department's ribbon sits).
DEFAULT_RIBBON_SAFE_BOX = {
    "landscape": (1400, 1860, 2664, 2035),
    "portrait": (500, 3555, 1755, 3715),
}

# generic fallback safe-zone for brand new profiles with no saved zone yet,
# expressed as fractions of the banner image's own width/height
GENERIC_FALLBACK_RATIO = (0.20, 0.84, 0.80, 0.94)  # left, top, right, bottom

TEXT_COLOR = (255, 255, 255, 255)       # white
SHADOW_COLOR = (40, 70, 55, 160)        # soft dark green shadow
SHADOW_OFFSET = (3, 3)

SUPPORTED_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif"}

DEFAULT_SETTINGS = {
    "last_event_title": "52nd Nutrition Month Celebration\nCulminating Activity",
    "last_input_dir": "",
    "last_output_dir": "",
    "resize_enabled": False,
    "max_width": 1920,
    "last_profile_id": None,
}


# ----------------------------------------------------------------------
# App settings persistence (event title / folders / resize option)
# ----------------------------------------------------------------------
def load_settings():
    if os.path.isfile(SETTINGS_PATH):
        try:
            with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            merged = DEFAULT_SETTINGS.copy()
            merged.update(data)
            return merged
        except Exception:
            pass
    return DEFAULT_SETTINGS.copy()


def save_settings(settings):
    try:
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2)
    except Exception:
        pass


def missing_required_files():
    """Only the shared font is truly required up front - overlay files
    now live inside per-profile folders and are checked separately."""
    return [FONT_PATH] if not os.path.isfile(FONT_PATH) else []


# ----------------------------------------------------------------------
# Profile registry
# ----------------------------------------------------------------------
def slugify(name):
    s = re.sub(r"[^a-zA-Z0-9]+", "_", name.strip()).strip("_").lower()
    return s or "profile"


def _unique_profile_id(base_id, existing_ids):
    if base_id not in existing_ids:
        return base_id
    i = 2
    while f"{base_id}_{i}" in existing_ids:
        i += 1
    return f"{base_id}_{i}"


def load_profiles_registry():
    if os.path.isfile(PROFILES_REGISTRY_PATH):
        try:
            with open(PROFILES_REGISTRY_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            data.setdefault("profiles", {})
            data.setdefault("last_used", None)
            return data
        except Exception:
            pass
    return {"profiles": {}, "last_used": None}


def save_profiles_registry(reg):
    try:
        with open(PROFILES_REGISTRY_PATH, "w", encoding="utf-8") as f:
            json.dump(reg, f, indent=2)
    except Exception:
        pass


def _migrate_legacy_layout_if_needed():
    """One-time migration: wraps the old flat overlays/ + zones.json setup
    into a proper 'Municipal Nutrition Office' profile, so upgrading to
    the profile system doesn't lose anyone's existing calibrated setup."""
    reg = load_profiles_registry()
    if reg["profiles"]:
        return reg  # already has at least one profile, nothing to migrate

    if not os.path.isdir(LEGACY_OVERLAY_DIR):
        return reg  # fresh install, nothing to migrate

    profile_overlay_dir = _profile_overlay_dir(BUILTIN_PROFILE_ID)
    os.makedirs(profile_overlay_dir, exist_ok=True)

    orientations = []
    for orientation in ("landscape", "portrait"):
        h_src = os.path.join(LEGACY_OVERLAY_DIR, f"header_{orientation}.png")
        b_src = os.path.join(LEGACY_OVERLAY_DIR, f"banner_{orientation}.png")
        if os.path.isfile(h_src) and os.path.isfile(b_src):
            shutil.copyfile(h_src, _profile_overlay_file(BUILTIN_PROFILE_ID, "header", orientation))
            shutil.copyfile(b_src, _profile_overlay_file(BUILTIN_PROFILE_ID, "banner", orientation))
            orientations.append(orientation)

    if not orientations:
        return reg

    old_zones = {}
    if os.path.isfile(LEGACY_ZONES_PATH):
        try:
            with open(LEGACY_ZONES_PATH, "r", encoding="utf-8") as f:
                old_zones = json.load(f)
        except Exception:
            old_zones = {}

    new_zones = {}
    for orientation in orientations:
        new_zones[orientation] = list(old_zones.get(orientation, DEFAULT_RIBBON_SAFE_BOX[orientation]))
    os.makedirs(_profile_dir(BUILTIN_PROFILE_ID), exist_ok=True)
    with open(_profile_zones_path(BUILTIN_PROFILE_ID), "w", encoding="utf-8") as f:
        json.dump(new_zones, f, indent=2)

    reg["profiles"][BUILTIN_PROFILE_ID] = {"name": BUILTIN_PROFILE_NAME, "orientations": orientations}
    reg["last_used"] = BUILTIN_PROFILE_ID
    save_profiles_registry(reg)
    return reg


def list_profiles():
    """Returns [(profile_id, name, [orientations]), ...]"""
    reg = _migrate_legacy_layout_if_needed()
    return [(pid, info.get("name", pid), info.get("orientations", []))
            for pid, info in reg["profiles"].items()]


def get_last_used_profile_id():
    reg = _migrate_legacy_layout_if_needed()
    last_used = reg.get("last_used")
    if last_used and last_used in reg["profiles"]:
        return last_used
    remaining = list(reg["profiles"].keys())
    return remaining[0] if remaining else None


def set_last_used_profile(profile_id):
    reg = load_profiles_registry()
    reg["last_used"] = profile_id
    save_profiles_registry(reg)


def profile_name(profile_id):
    reg = load_profiles_registry()
    return reg["profiles"].get(profile_id, {}).get("name", profile_id)


def profile_orientations(profile_id):
    reg = load_profiles_registry()
    return reg["profiles"].get(profile_id, {}).get("orientations", [])


def create_profile(name, orientations):
    """orientations: list containing 'landscape' and/or 'portrait'.
    Returns the new profile_id. Does NOT set overlay images yet - call
    set_profile_overlay() for each orientation/part afterward."""
    reg = _migrate_legacy_layout_if_needed()
    base_id = slugify(name)
    profile_id = _unique_profile_id(base_id, set(reg["profiles"].keys()))
    os.makedirs(_profile_overlay_dir(profile_id), exist_ok=True)
    reg["profiles"][profile_id] = {"name": name, "orientations": list(orientations)}
    reg["last_used"] = profile_id
    save_profiles_registry(reg)
    return profile_id


def add_orientation_to_profile(profile_id, orientation):
    reg = load_profiles_registry()
    prof = reg["profiles"].setdefault(profile_id, {"name": profile_id, "orientations": []})
    if orientation not in prof["orientations"]:
        prof["orientations"].append(orientation)
    save_profiles_registry(reg)


def delete_profile(profile_id):
    reg = load_profiles_registry()
    if profile_id in reg["profiles"]:
        del reg["profiles"][profile_id]
    if reg.get("last_used") == profile_id:
        remaining = list(reg["profiles"].keys())
        reg["last_used"] = remaining[0] if remaining else None
    save_profiles_registry(reg)
    d = _profile_dir(profile_id)
    if os.path.isdir(d):
        shutil.rmtree(d, ignore_errors=True)


def has_any_usable_profile():
    for profile_id, _name, orientations in list_profiles():
        if any(profile_has_usable_orientation(profile_id, o) for o in orientations):
            return True
    return False


# ----------------------------------------------------------------------
# Per-profile paths
# ----------------------------------------------------------------------
def _profile_dir(profile_id):
    return os.path.join(PROFILES_DIR, profile_id)


def _profile_overlay_dir(profile_id):
    return os.path.join(_profile_dir(profile_id), "overlays")


def _profile_zones_path(profile_id):
    return os.path.join(_profile_dir(profile_id), "zones.json")


def _profile_overlay_file(profile_id, part, orientation):
    return os.path.join(_profile_overlay_dir(profile_id), f"{part}_{orientation}.png")


def profile_has_usable_orientation(profile_id, orientation):
    if orientation not in profile_orientations(profile_id):
        return False
    h = _profile_overlay_file(profile_id, "header", orientation)
    b = _profile_overlay_file(profile_id, "banner", orientation)
    return os.path.isfile(h) and os.path.isfile(b)


def profile_overlay_path(profile_id, part, orientation):
    """Public accessor for a profile's header/banner file path."""
    return _profile_overlay_file(profile_id, part, orientation)


def set_profile_overlay(profile_id, orientation, part, src_path):
    """Copies src_path into this profile's overlays folder. Resets the
    saved text zone if replacing a banner, since new artwork likely has
    the ribbon in a different spot."""
    os.makedirs(_profile_overlay_dir(profile_id), exist_ok=True)
    dest = _profile_overlay_file(profile_id, part, orientation)
    shutil.copyfile(src_path, dest)
    if part == "banner":
        profile_reset_zone(profile_id, orientation)
    return dest


# ----------------------------------------------------------------------
# Per-profile text zone persistence
# ----------------------------------------------------------------------
def profile_load_zones(profile_id):
    path = _profile_zones_path(profile_id)
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def profile_save_zone(profile_id, orientation, box):
    zones = profile_load_zones(profile_id)
    zones[orientation] = [int(v) for v in box]
    os.makedirs(_profile_dir(profile_id), exist_ok=True)
    try:
        with open(_profile_zones_path(profile_id), "w", encoding="utf-8") as f:
            json.dump(zones, f, indent=2)
        return True
    except Exception:
        return False


def profile_reset_zone(profile_id, orientation):
    zones = profile_load_zones(profile_id)
    if orientation in zones:
        del zones[orientation]
        try:
            with open(_profile_zones_path(profile_id), "w", encoding="utf-8") as f:
                json.dump(zones, f, indent=2)
        except Exception:
            pass


def profile_get_zone(profile_id, orientation, image_size=None):
    """Returns the effective safe box: a custom saved zone if one exists,
    otherwise a sensible default. image_size (banner's own w,h) is used
    to compute a generic relative fallback for brand new profiles that
    haven't had a zone drawn yet."""
    zones = profile_load_zones(profile_id)
    if orientation in zones:
        return tuple(zones[orientation])
    if profile_id == BUILTIN_PROFILE_ID and orientation in DEFAULT_RIBBON_SAFE_BOX:
        return DEFAULT_RIBBON_SAFE_BOX[orientation]
    if image_size:
        w, h = image_size
        l, t, r, b = GENERIC_FALLBACK_RATIO
        return (int(w * l), int(h * t), int(w * r), int(h * b))
    return None


def profile_default_zone(profile_id, orientation, image_size=None):
    """The zone 'Reset to Default' should revert to - the built-in MNO
    measurements for that profile, or the generic relative fallback for
    any other profile."""
    if profile_id == BUILTIN_PROFILE_ID and orientation in DEFAULT_RIBBON_SAFE_BOX:
        return DEFAULT_RIBBON_SAFE_BOX[orientation]
    if image_size:
        w, h = image_size
        l, t, r, b = GENERIC_FALLBACK_RATIO
        return (int(w * l), int(h * t), int(w * r), int(h * b))
    return None


# ----------------------------------------------------------------------
# File helpers
# ----------------------------------------------------------------------
def list_supported_files(input_dir):
    return sorted(
        f for f in os.listdir(input_dir)
        if os.path.splitext(f)[1].lower() in SUPPORTED_EXTS
    )


def compute_output_filename(fname):
    """HEIC/HEIF inputs are always saved out as .jpg; everything else
    keeps its original filename."""
    ext = os.path.splitext(fname)[1].lower()
    if ext in (".heic", ".heif"):
        return os.path.splitext(fname)[0] + ".jpg"
    return fname


def find_existing_conflicts(input_dir, output_dir):
    """Returns the list of output filenames that would be overwritten
    if a batch were run right now."""
    if not os.path.isdir(output_dir):
        return []
    files = list_supported_files(input_dir)
    conflicts = []
    for fname in files:
        out_name = compute_output_filename(fname)
        if os.path.isfile(os.path.join(output_dir, out_name)):
            conflicts.append(out_name)
    return conflicts


def get_orientation(img_size):
    w, h = img_size
    return "landscape" if w >= h else "portrait"


# ----------------------------------------------------------------------
# Core image logic
# ----------------------------------------------------------------------
def load_overlay(path):
    return Image.open(path).convert("RGBA")


def fit_lines_to_box(lines, box_w, box_h, font_path,
                      max_size=200, min_size=16, line_spacing=1.25):
    """Find the largest font size where every line fits box_w and the
    whole text block fits box_h. Returns (font, line_height)."""
    tmp_img = Image.new("RGBA", (10, 10))
    draw = ImageDraw.Draw(tmp_img)

    for size in range(max_size, min_size - 1, -2):
        font = ImageFont.truetype(font_path, size)
        line_height = int(size * line_spacing)
        total_h = line_height * len(lines)
        max_line_w = 0
        for line in lines:
            bbox = draw.textbbox((0, 0), line, font=font)
            max_line_w = max(max_line_w, bbox[2] - bbox[0])
        if max_line_w <= box_w and total_h <= box_h:
            return font, line_height

    font = ImageFont.truetype(font_path, min_size)
    return font, int(min_size * line_spacing)


def render_banner_with_text(banner_overlay, safe_box, event_lines, font_path):
    """Returns a NEW banner image (copy) with the event title text drawn
    centered inside the ribbon's safe box. Text is auto-sized so it can
    never overflow outside safe_box."""
    banner = banner_overlay.copy()
    left, top, right, bottom = safe_box
    box_w = right - left
    box_h = bottom - top

    lines = [ln.strip() for ln in event_lines if ln.strip()]
    if not lines:
        return banner

    font, line_height = fit_lines_to_box(lines, box_w, box_h, font_path)

    draw = ImageDraw.Draw(banner)
    total_h = line_height * len(lines)
    y = top + (box_h - total_h) // 2

    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font)
        line_w = bbox[2] - bbox[0]
        x = left + (box_w - line_w) // 2
        sx, sy = SHADOW_OFFSET
        draw.text((x + sx, y + sy), line, font=font, fill=SHADOW_COLOR)
        draw.text((x, y), line, font=font, fill=TEXT_COLOR)
        y += line_height

    return banner


def scaled_overlay(overlay, target_width):
    scale = target_width / overlay.width
    new_size = (target_width, max(1, round(overlay.height * scale)))
    return overlay.resize(new_size, Image.LANCZOS)


def apply_overlays(photo_path, overlay_sets, output_path, jpeg_quality=95,
                    max_width=None):
    base = Image.open(photo_path).convert("RGBA")
    w, h = base.size
    orientation = get_orientation((w, h))

    if orientation not in overlay_sets:
        raise ValueError(f"active profile has no {orientation} overlay")

    header_overlay, banner_overlay = overlay_sets[orientation]

    if header_overlay is not None:
        header = scaled_overlay(header_overlay, w)
        base.alpha_composite(header, (0, 0))

    if banner_overlay is not None:
        banner = scaled_overlay(banner_overlay, w)
        y = h - banner.height
        base.alpha_composite(banner, (0, y))

    if max_width and base.width > max_width:
        scale = max_width / base.width
        new_size = (max_width, max(1, round(base.height * scale)))
        base = base.resize(new_size, Image.LANCZOS)

    ext = os.path.splitext(output_path)[1].lower()
    if ext in (".jpg", ".jpeg", ".heic", ".heif"):
        if ext in (".heic", ".heif"):
            output_path = os.path.splitext(output_path)[0] + ".jpg"
        base.convert("RGB").save(output_path, quality=jpeg_quality)
    else:
        base.save(output_path)

    return output_path


def build_overlay_sets(event_lines, profile_id):
    """Loads header/banner overlays for whichever orientations this
    profile actually has, and bakes the event title into each banner's
    ribbon. Orientations the profile doesn't support simply aren't
    included in the returned dict."""
    sets = {}
    for orientation in profile_orientations(profile_id):
        if not profile_has_usable_orientation(profile_id, orientation):
            continue
        header = load_overlay(_profile_overlay_file(profile_id, "header", orientation))
        banner_raw = load_overlay(_profile_overlay_file(profile_id, "banner", orientation))
        safe_box = profile_get_zone(profile_id, orientation, image_size=banner_raw.size)
        banner = render_banner_with_text(banner_raw, safe_box, event_lines, FONT_PATH)
        sets[orientation] = (header, banner)
    return sets


def generate_preview(input_dir, event_lines, profile_id, max_width=None):
    """Watermarks the FIRST photo in input_dir whose orientation this
    profile actually supports, and saves it to a temp file. Returns the
    temp file path, or None if nothing usable was found."""
    files = list_supported_files(input_dir)
    heic_files = [f for f in files if os.path.splitext(f)[1].lower() in (".heic", ".heif")]
    if files and not HEIC_SUPPORTED:
        files = [f for f in files if f not in heic_files]
    if not files:
        return None

    overlay_sets = build_overlay_sets(event_lines, profile_id)
    if not overlay_sets:
        return None

    chosen = None
    for fname in files:
        try:
            with Image.open(os.path.join(input_dir, fname)) as im:
                orientation = get_orientation(im.size)
        except Exception:
            continue
        if orientation in overlay_sets:
            chosen = fname
            break
    if chosen is None:
        return None

    in_path = os.path.join(input_dir, chosen)
    out_name = compute_output_filename(chosen)
    tmp_dir = tempfile.gettempdir()
    out_path = os.path.join(tmp_dir, f"mno_preview_{out_name}")
    return apply_overlays(in_path, overlay_sets, out_path, max_width=max_width)


def run_batch(input_dir, output_dir, event_lines, profile_id, log=print,
              done_callback=None, progress_callback=None, max_width=None):
    try:
        overlay_sets = build_overlay_sets(event_lines, profile_id)
    except Exception as e:
        log(f"Error loading overlays: {e}")
        if done_callback:
            done_callback(False)
        return

    if not overlay_sets:
        log("The selected profile has no usable overlay images yet.")
        log("Open Text Zone Editor to add header/banner images for it.")
        if done_callback:
            done_callback(False)
        return

    os.makedirs(output_dir, exist_ok=True)
    files = list_supported_files(input_dir)

    heic_files = [f for f in files if os.path.splitext(f)[1].lower() in (".heic", ".heif")]
    if heic_files and not HEIC_SUPPORTED:
        log(f"Found {len(heic_files)} HEIC file(s) but HEIC support is not installed.")
        log("Run this once: pip install pillow-heif")
        log("Then restart the app and try again.")
        files = [f for f in files if f not in heic_files]
        if not files:
            if done_callback:
                done_callback(False)
            return

    if not files:
        log("No supported image files found in that folder.")
        if done_callback:
            done_callback(False)
        return

    supported_orientations = set(overlay_sets.keys())
    total = len(files)
    log(f"Found {total} photo(s). Processing...")
    ok, skipped, failed = 0, 0, 0
    for i, fname in enumerate(files, start=1):
        if progress_callback:
            progress_callback(i, total, fname)
        in_path = os.path.join(input_dir, fname)
        out_path = os.path.join(output_dir, fname)
        try:
            with Image.open(in_path) as im:
                orientation = get_orientation(im.size)
            if orientation not in supported_orientations:
                log(f"  skipped: {fname} (active profile has no {orientation} overlay)")
                skipped += 1
                continue
            apply_overlays(in_path, overlay_sets, out_path, max_width=max_width)
            log(f"  done: {fname}")
            ok += 1
        except Exception as e:
            log(f"  FAILED: {fname} ({e})")
            failed += 1

    log(f"Finished. {ok} watermarked, {skipped} skipped, {failed} failed.")
    log(f"Saved to: {output_dir}")
    if done_callback:
        done_callback(True)

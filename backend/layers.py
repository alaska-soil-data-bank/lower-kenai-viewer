import json
from pathlib import Path

import ee


LAYER_FILE = Path(__file__).parent / "layers.json"

with open(LAYER_FILE, "r", encoding="utf-8") as f:
    LAYERS = json.load(f)


def get_layer_config(layer_id: str):
    """Config for an enabled layer, or None."""
    cfg = LAYERS.get(layer_id)
    if cfg is None or not cfg.get("enabled", True):
        return None
    return cfg


def get_layer_image(cfg):
    """Image in public units (what /value reports)."""
    if cfg["type"] == "peat_3class":
        all_peat = get_layer_image(LAYERS[cfg["all_peat_binary_layer"]])
        deep_peat = get_layer_image(LAYERS[cfg["deep_peat_binary_layer"]])

        # Same rule as aksdb-viewer: 1 = all peat AND NOT deep, 2 = all peat
        # AND deep. 0 = not in the all-peat binary (transparent on the map),
        # which includes pixels flagged deep but not all-peat.
        return all_peat.add(all_peat.multiply(deep_peat.unmask(0))).rename("value")

    if cfg["type"] != "gee_image":
        raise ValueError(f"Unsupported layer type: {cfg['type']}")

    img = ee.Image(cfg["asset"]).select(cfg.get("band", 0)).rename("value")

    multiplier = cfg.get("value_multiplier", 1)
    if multiplier != 1:
        img = img.multiply(multiplier)

    return img


def get_display_image(cfg):
    """(image, vis params) for tiles.

    Class codes can be sparse (AKVEG runs 4-999), so categorical layers are
    remapped to 0..n-1 in `classes` order and drawn with one color per class.
    remap() masks every value not listed, so e.g. 0 = absent draws nothing.
    """
    img = get_layer_image(cfg)

    if cfg["legend_type"] != "categorical":
        return img, cfg["vis"]

    classes = cfg["classes"]
    index = list(range(len(classes)))
    img = img.remap([c["value"] for c in classes], index)
    palette = [c["color"] for c in classes]

    # A one-class layer needs max > min for Earth Engine to pick a color.
    if len(palette) == 1:
        palette = palette * 2

    return img, {"min": 0, "max": len(palette) - 1, "palette": palette}


def public_layer_metadata():
    return {
        layer_id: {
            "name": cfg["name"],
            "group": cfg["group"],
            "unit": cfg.get("unit", ""),
            "vis": cfg.get("vis"),
            "legend_type": cfg["legend_type"],
            "classes": cfg.get("classes", []),
            "absent_label": cfg.get("absent_label"),
            "default_visible": cfg.get("default_visible", False),
            "opacity": cfg.get("opacity", 0.8),
        }
        for layer_id, cfg in LAYERS.items()
        if cfg.get("enabled", True)
    }

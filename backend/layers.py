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


def _apply_coastal_fill(img, fill_cfg):
    """Fill open water out to fill_km off the coast and clip the source
    raster's values at clip_km offshore.

    Works on raw (pre-transform) values. `distance_asset` is a precomputed
    100 m raster (band `dist_m`: metres to the nearest coastline-polygon land;
    band `foreign_land`: 1 on Canada/Russia land) — computing that distance
    per tile is too heavy at low zooms. The coastline polygons themselves are
    painted at tile resolution so the shoreline edge stays crisp.

    Water is never painted over land: not over the coastline polygons, not
    over Canada/Russia, and not over islands missing from the coastline file.
    Those islands are found with ESA WorldCover (any class but water `80`),
    not with the source raster, because the source codes some open ocean as
    soil (`0`), so it can't tell ocean from an island by itself.

    Within clip_km the source's own non-soil codes (valid_min..valid_max,
    e.g. 101–105) win over the fill; beyond it they're dropped.
    """
    nodata = fill_cfg.get("nodata_sentinel", 255)
    code_min = fill_cfg.get("code_min", 101)
    code_max = fill_cfg.get("code_max", 105)
    fill_m = fill_cfg.get("fill_km", 20) * 1000
    clip_m = fill_cfg.get("clip_km", 10) * 1000

    raw = img.unmask(nodata)
    coast_land = ee.Image(0).paint(
        ee.FeatureCollection(fill_cfg["coastline_asset"]), 1
    )
    zones = ee.Image(fill_cfg["distance_asset"])
    dist = zones.select("dist_m")
    foreign = zones.select("foreign_land")

    worldcover = ee.ImageCollection("ESA/WorldCover/v200").first()
    other_land = worldcover.neq(80).unmask(0)

    is_land = coast_land.Or(foreign).Or(other_land)
    near = coast_land.Or(dist.lte(clip_m))
    is_code = raw.gte(code_min).And(raw.lte(code_max))

    fill = is_land.Not().And(dist.lte(fill_m))

    return (
        ee.Image(nodata)
        .where(fill, fill_cfg["fill_value"])
        .where(near.And(is_code), raw)
    )


def _apply_exclusion_mask(img, excl_cfg):
    """Mask pixels where the mask layer, exactly as displayed (coastal fill
    included), has one of the given codes. Same rule as aksdb-viewer: AKSDB
    predictions are hidden under water, snow/ice and urban."""
    mask_img = get_layer_image(LAYERS[excl_cfg["layer"]]).unmask(0)
    excluded = ee.Image(0)
    for code in excl_cfg["codes"]:
        excluded = excluded.Or(mask_img.eq(code))

    return img.updateMask(excluded.Not())


def _agreement_image(cfg):
    """Number of input layers that call each pixel peatland.

    An input votes when its public value is above `gt` or listed in `values`.
    No data (including AKSDB pixels under the exclusion mask) is no vote.
    """
    count = ee.Image(0)
    for item in cfg["inputs"]:
        img = get_layer_image(LAYERS[item["layer"]])
        if "gt" in item:
            vote = img.gt(item["gt"])
        else:
            vote = ee.Image(0)
            for value in item["values"]:
                vote = vote.Or(img.eq(value))
        count = count.add(vote.unmask(0))

    extent = get_layer_image(LAYERS[cfg["extent_layer"]])
    return count.updateMask(extent.mask()).rename("value")


def get_layer_image(cfg):
    """Image in public units (what /value reports)."""
    if cfg["type"] == "peat_3class":
        all_peat = get_layer_image(LAYERS[cfg["all_peat_binary_layer"]])
        deep_peat = get_layer_image(LAYERS[cfg["deep_peat_binary_layer"]])

        # Same rule as aksdb-viewer: 1 = all peat AND NOT deep, 2 = all peat
        # AND deep. 0 = not in the all-peat binary (transparent on the map),
        # which includes pixels flagged deep but not all-peat.
        return all_peat.add(all_peat.multiply(deep_peat.unmask(0))).rename("value")

    if cfg["type"] == "agreement":
        return _agreement_image(cfg)

    if cfg["type"] != "gee_image":
        raise ValueError(f"Unsupported layer type: {cfg['type']}")

    img = ee.Image(cfg["asset"]).select(cfg.get("band", 0)).rename("value")

    if "coastal_fill" in cfg:
        # Values that aren't mask codes become 0 (not masked).
        fill_cfg = cfg["coastal_fill"]
        img = _apply_coastal_fill(img, fill_cfg).rename("value")
        img = img.where(img.gt(fill_cfg["code_max"]), 0)

    multiplier = cfg.get("value_multiplier", 1)
    if multiplier != 1:
        img = img.multiply(multiplier)

    if "exclude_under_mask" in cfg:
        img = _apply_exclusion_mask(img, cfg["exclude_under_mask"])

    if "clip_asset" in cfg:
        img = img.clipToCollection(ee.FeatureCollection(cfg["clip_asset"]))

    return img


def _point_collection(cfg):
    """Study-area points that have a value.

    Geometry is rebuilt from the lon/lat columns: about 2,400 rows, including
    every Homer Drawdown point, have coordinates there but no geometry.
    """
    lon, lat = cfg["lon_field"], cfg["lat_field"]

    def locate(feature):
        coords = ee.List([feature.getNumber(lon), feature.getNumber(lat)])
        return feature.setGeometry(ee.Geometry.Point(coords))

    return (
        ee.FeatureCollection(cfg["asset"])
        .filter(ee.Filter.notNull([lon, lat, cfg["value_field"]]))
        .filter(ee.Filter.eq(cfg["study_area_field"], 1))
        .map(locate)
    )


def _styled_points(cfg):
    """Fixed-size dots, with present (>= threshold) drawn over absent."""
    points = _point_collection(cfg)
    colors = {c["value"]: c["color"] for c in cfg["classes"]}

    def dots(condition, value, outline):
        return points.filter(condition(cfg["value_field"], cfg["threshold"])).style(
            pointSize=cfg["point_size"], color=outline, fillColor=colors[value], width=1
        )

    return ee.ImageCollection(
        [dots(ee.Filter.lt, 0, "000000"), dots(ee.Filter.gte, 1, "ffffff")]
    ).mosaic()


def query_nearest_point(cfg, lon, lat, radius_m):
    """(value, text) of the point nearest a click, or (None, text) if none."""
    click = ee.Geometry.Point([lon, lat])
    nearest = (
        _point_collection(cfg)
        .filterBounds(click.buffer(radius_m))
        .map(lambda f: f.set("_distance", f.geometry().distance(click, 1)))
        .sort("_distance")
        .limit(1)
        .getInfo()["features"]
    )
    if not nearest:
        return None, "No point here"

    props = nearest[0]["properties"]
    value = props[cfg["value_field"]]
    status = "present" if value >= cfg["threshold"] else "absent"
    # Depths inferred from a Histosol classification are minimums.
    inferred = "taxonomy-inferred minimum" in (props.get(cfg["source_field"]) or "")
    return value, f"{'At least ' if inferred else ''}{value:g}{cfg['unit']} ({status})"


def get_display_image(cfg):
    """(image, vis params) for tiles.

    Class codes can be sparse (AKVEG runs 4-999), so categorical layers are
    remapped to 0..n-1 in `classes` order and drawn with one color per class.
    remap() masks every value not listed, so e.g. 0 = absent draws nothing.
    """
    if cfg["type"] == "points":
        return _styled_points(cfg), {}

    img = get_layer_image(cfg)

    if cfg["legend_type"] != "categorical":
        return img, cfg["vis"]

    classes = cfg["classes"]
    index = list(range(len(classes)))
    values = [c["value"] for c in classes]

    # Optional per-class `alpha`: a fractional mask draws partly transparent.
    if any("alpha" in c for c in classes):
        alphas = [c.get("alpha", 1) for c in classes]
        img = img.updateMask(img.remap(values, alphas))

    img = img.remap(values, index)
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
            "click_radius_px": cfg.get("click_radius_px"),
            "default_visible": cfg.get("default_visible", False),
            "opacity": cfg.get("opacity", 0.8),
        }
        for layer_id, cfg in LAYERS.items()
        if cfg.get("enabled", True)
    }

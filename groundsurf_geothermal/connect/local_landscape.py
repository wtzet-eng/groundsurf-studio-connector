"""Explicitly classified local raster pair: reuse the existing scientific raster engine."""
from pathlib import Path
from . import raster, package, handoff


def source(layer):
    if not layer.isValid() or layer.providerType() != "gdal":
        raise ValueError("Select an original local GeoTIFF layer.")
    path = Path(layer.source())
    if not path.is_absolute() or path.is_symlink() or path.suffix.lower() not in (".tif", ".tiff"):
        raise ValueError("Select a regular local GeoTIFF.")
    if not path.is_file() or path.stat().st_size > 64 * 1024**2:
        raise ValueError("Local raster exceeds 64 MiB or is missing.")
    ds = raster.open_tif(path)
    if not layer.crs().isValid():
        raise ValueError("Layer CRS is missing.")
    from qgis.core import QgsCoordinateReferenceSystem
    native = QgsCoordinateReferenceSystem.fromWkt(ds.GetSpatialRef().ExportToWkt())
    if native != layer.crs():
        raise ValueError("Layer CRS differs from the original raster. Resolve it first.")
    return path


def prepare_pair(dem, rgb, destination, role, datum, rights, cancel=lambda: False):
    """Use native terrain grid, align imagery only; preserve source files."""
    if role not in ("DTM", "DSM", "DEM") or not datum.strip() or not rights.strip():
        raise ValueError("Confirm terrain role, vertical reference and rights.")
    if Path(dem).resolve() == Path(rgb).resolve():
        raise ValueError("Select separate terrain and imagery files.")
    ds, image = raster.open_tif(dem), raster.open_tif(rgb)
    raster.metric(ds.GetSpatialRef().ExportToWkt())
    if ds.GetSpatialRef().IsCompound() or image.GetSpatialRef().IsCompound():
        raise ValueError("Compound CRS requires a separate vertical-reference review.")
    gt = ds.GetGeoTransform()
    if gt[2] or gt[4] or gt[1] <= 0 or gt[5] >= 0 or abs(gt[1] + gt[5]) > 1e-8:
        raise ValueError("Use a north-up square-cell terrain grid.")
    if ds.RasterXSize * ds.RasterYSize > 1000000:
        raise ValueError("Use a local terrain subset of at most one million cells.")
    if image.RasterXSize * image.RasterYSize > 16000000:
        raise ValueError("Use an imagery subset of at most 16 million cells.")
    band = ds.GetRasterBand(1)
    if band.GetUnitType().lower() not in ("m", "metre", "meter", "meters", "metres"):
        raise ValueError("Original terrain band must explicitly declare metre units.")
    if not ds.GetSpatialRef().IsSame(image.GetSpatialRef()):
        raise ValueError("Prepare imagery in the terrain horizontal CRS first.")
    # No vertical shift, use original horizontal terrain frame and native resolution.
    bounds = package.frame(ds)["extent"]
    crs = ds.GetSpatialRef().ExportToWkt()
    ds = image = None
    history = {
        "operation": "User-classified local raster pair",
        "terrain_sha256": package.digest(Path(dem), cancel),
        "imagery_sha256": package.digest(Path(rgb), cancel),
        "reference_note": "Vertical datum supplied by user; no vertical transformation.",
    }
    package.create_package(destination, [dem], [rgb], bounds, crs, gt[1],
                           role, datum, rights, history, cancel)
    return handoff.prepare(destination, False)


def choose(panel):
    from qgis.PyQt.QtWidgets import QInputDialog
    c = panel.c
    a = c.assistant_dock
    if a.job or a.running or a.waiting:
        return
    layers = []
    for layer in panel.project.mapLayers().values():
        try:
            path = source(layer)
            layers.append((layer.name() + " · " + layer.id(), path))
        except (ValueError, RuntimeError, OSError):
            continue
    if len(layers) < 2:
        raise ValueError("Add two original local GeoTIFF layers with valid CRS: elevation and RGB imagery.")
    labels = [r[0] for r in layers]
    dem, ok = QInputDialog.getItem(c.dock, "Prepare local landscape", "Choose numerical elevation layer",
                                   labels, 0, False)
    if not ok:
        return
    options = [r for r in layers if r[0] != dem]
    names = [r[0] for r in options]
    rgb, ok = QInputDialog.getItem(c.dock, "Prepare local landscape", "Choose RGB aerial imagery", names, 0, False)
    if not ok:
        return
    role, ok = QInputDialog.getItem(c.dock, "Terrain role", "Confirm actual elevation type",
                                    ["DEM", "DTM", "DSM"], 0, False)
    if not ok:
        return
    datum, ok = QInputDialog.getText(
        c.dock, "Vertical reference", "Original vertical datum (or unknown)", text="unknown"
    )
    if not ok:
        return
    rights, ok = QInputDialog.getText(c.dock, "Source attribution", "Original source and usage rights")
    if not ok:
        return
    if not a.ask("Prepare local landscape?",
                 "Use native terrain grid and align imagery. Original files stay unchanged. "
                 "Elevation units must be metres. The vertical datum is user-supplied, not inferred."):
        return
    dest = c.new_transfer_folder("Local-landscape") / "landscape"
    dem_path, rgb_path = dict(layers)[dem], dict(layers)[rgb]
    ident = panel.data.id

    def completed(raw):
        if panel.data.id != ident:
            a.say("Investigation changed. Prepared package remains in " + str(dest))
            return
        panel.capture(raw, "Local landscape · " + dem_path.stem[:100])
        a.say("Prepared local landscape. Save investigation or Open in Studio. " + str(dest))

    a.start_job("Prepare local scientific landscape",
                lambda cancel: prepare_pair(dem_path, rgb_path, dest, role, datum, rights, cancel), completed)

from __future__ import annotations

from pathlib import Path
from PySide6.QtGui import QFont, QFontDatabase, QPixmap

FONT_FAMILY: str = "Google Sans"

_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_FONTS_DIR = _PROJECT_ROOT / "assets" / "fonts"
_LOGOS_DIR = _PROJECT_ROOT / "assets" / "car_logos"

_FONTS_LOADED = False
_LOGO_CACHE: dict[str, QPixmap | None] = {}

_BRAND_KEYWORDS: list[tuple[tuple[str, ...], str]] = [
    (("ferrari",), "Ferrari.png"),
    (("mclaren",), "Mclaren.png"),
    (("lamborghini", "huracan", "huracán"), "Lamborghini.png"),
    (("porsche", "911", "718", "cayman", "963"), "Porsche.png"),
    (("bmw", "m4", "m8", "m2", "m hybrid"), "BMW.png"),
    (("mercedes", "amg"), "Mercedes.png"),
    (("audi", "r8", "rs3"), "Audi.png"),
    (("aston", "vantage", "valkyrie"), "Aston.png"),
    (("mazda", "mx-5", "mx5", "usf2000", "pm-18"), "Mazda.png"),
    (("dallara", "ir18", "ir-18", "p217", "f3", "il-15", "super formula", "sf23", "fia f4", "ir-04"), "Dallara.png"),
    (("ford", "mustang", "gt40", "fiesta", "f-150"), "Ford.png"),
    (("chevrolet", "chevy", "corvette", "camaro", "silverado", "monte carlo", "impala"), "Chevrolet.png"),
    (("cadillac", "v-series", "cts-v"), "Cadillac.png"),
    (("acura", "nsx", "arx"), "Acura.png"),
    (("honda", "civic", "hpd"), "Honda.png"),
    (("toyota", "gr86", "camry", "tundra", "supra"), "Toyota.png"),
    (("hyundai", "elantra", "veloster"), "Hyundai.png"),
    (("alpine",), "Alpine.png"),
    (("bentley",), "Bentley.png"),
    (("buick",), "Buick.png"),
    (("caterham",), "Caterham.png"),
    (("holden",), "Holden.png"),
    (("jaguar",), "Jaguar.png"),
    (("kia", "optima"), "Kia.png"),
    (("lexus",), "Lexus.png"),
    (("ligier", "js p320", "lmp3"), "Ligier.png"),
    (("lotus",), "Lotus.png"),
    (("maserati",), "Maserati.png"),
    (("nissan", "gtp zx-t", "altima"), "Nissan.png"),
    (("pontiac", "solstice"), "Pontiac.png"),
    (("radical", "sr8", "sr10"), "Radical.png"),
    (("ram",), "Ram.png"),
    (("renault", "clio", "fr2.0", "fr3.5"), "Renault.png"),
    (("skip barber", "skipbarber"), "SkipBarber.png"),
    (("subaru", "wrx"), "Subaru.png"),
    (("volkswagen", "vw", "jetta", "beetle"), "Volkswagen.png"),
]


def load_app_fonts() -> str:
    """Registra Google Sans (400/500/600/700) no QFontDatabase e retorna o nome da familia."""
    global _FONTS_LOADED, FONT_FAMILY
    if _FONTS_LOADED:
        return FONT_FAMILY
    loaded_families: list[str] = []
    if _FONTS_DIR.exists():
        for ttf in sorted(_FONTS_DIR.glob("*.ttf")):
            fid = QFontDatabase.addApplicationFont(str(ttf))
            if fid != -1:
                loaded_families.extend(QFontDatabase.applicationFontFamilies(fid))
    if "Google Sans" in loaded_families:
        FONT_FAMILY = "Google Sans"
    elif loaded_families:
        FONT_FAMILY = loaded_families[0]
    _FONTS_LOADED = True
    return FONT_FAMILY


def make_font(
    point_size: int | None = None,
    weight: QFont.Weight = QFont.Weight.Normal,
    pixel_size: int | None = None,
) -> QFont:
    """Fabrica de QFont padronizada com Google Sans nitida (inclusive em overlays transparentes no Windows)."""
    f = QFont(FONT_FAMILY)
    f.setWeight(weight)
    # PreferNoHinting + PreferAntialias evita o efeito "negrito serrilhado" do GDI em janelas WA_TranslucentBackground
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    if pixel_size is not None:
        f.setPixelSize(pixel_size)
    elif point_size is not None:
        f.setPointSize(point_size)
    return f


def resolve_car_logo_filename(car_name: str, car_class_name: str = "") -> str | None:
    hay = f"{car_name} {car_class_name}".lower()
    for keywords, filename in _BRAND_KEYWORDS:
        for kw in keywords:
            if kw in hay:
                return filename
    return None


def get_car_logo_pixmap(car_name: str, car_class_name: str = "") -> QPixmap | None:
    """Retorna a logo oficial PNG da montadora (com cache em memoria)."""
    filename = resolve_car_logo_filename(car_name, car_class_name)
    if not filename:
        return None
    if filename in _LOGO_CACHE:
        return _LOGO_CACHE[filename]
    path = _LOGOS_DIR / filename
    if not path.exists():
        _LOGO_CACHE[filename] = None
        return None
    pix = QPixmap(str(path))
    _LOGO_CACHE[filename] = pix if not pix.isNull() else None
    return _LOGO_CACHE[filename]

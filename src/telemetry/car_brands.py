from __future__ import annotations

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


def resolve_car_logo_filename(car_name: str, car_class_name: str = "") -> str | None:
    hay = f"{car_name} {car_class_name}".lower()
    for keywords, filename in _BRAND_KEYWORDS:
        for kw in keywords:
            if kw in hay:
                return filename
    return None

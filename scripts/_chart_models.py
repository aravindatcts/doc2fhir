"""Shared layout, pagination-coupled ground truth, and seeded multi-day data for make_chart.py.

Synthetic data only. No real patient records or PHI.
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from doc2fhir_contracts import (
    AnswerKeyItem,
    Certainty,
    EdgeCaseTag,
    Experiencer,
    FindingKind,
    FindingStatus,
    Polarity,
)
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

FOOTER = "SYNTHETIC TEST RECORD - NOT A MEDICAL RECORD"
PATIENT_NAME = "Testpatient, Charlie"
PATIENT_MRN = "SYN-000456"
PATIENT_DOB = "1957-02-11"
ENCOUNTER_ID = "SYN-ENC-7781"
BANNER = f"Patient: {PATIENT_NAME}   MRN: {PATIENT_MRN}   DOB: {PATIENT_DOB}   Encounter: {ENCOUNTER_ID}"
ARRIVAL = datetime(2026, 11, 9, 5, 0)
WEIGHT_KG = 82

# ---------------------------------------------------------------------------------------------------
# Layout & pagination-coupled ground truth
# ---------------------------------------------------------------------------------------------------
PAGE_W, PAGE_H = letter
LEFT = 50
WIDTH = PAGE_W - 2 * LEFT
TOP = PAGE_H - 45
CONTENT_TOP = TOP - 42
BOTTOM = 55
FONT = {"h": ("Helvetica-Bold", 10.5), "b": ("Helvetica", 10.0), "m": ("Courier", 8.5)}
LEADING = {"h": 18, "b": 13, "m": 11, "s": 7}


@dataclass(frozen=True)
class PendingAnswer:
    """Ground-truth item attached to a line before pagination resolves its 1-based page number."""

    kind: FindingKind
    label: str
    quote: str
    code: str | None = None
    value: float | int | str | None = None
    unit: str | None = None
    effective_time: str | None = None
    polarity: Polarity = Polarity.AFFIRMED
    experiencer: Experiencer = Experiencer.PATIENT
    certainty: Certainty = Certainty.CERTAIN
    expected_status: FindingStatus = FindingStatus.ACCEPTED
    edge_case: EdgeCaseTag | None = None


@dataclass
class Doc:
    title: str
    lines: list[tuple[str, str]] = field(default_factory=list)
    annotations: dict[int, list[PendingAnswer]] = field(default_factory=dict)

    def h(self, text: str) -> Doc:
        if self.lines and self.lines[-1][0] != "s":
            self.lines.append(("s", ""))
        self.lines.append(("h", text))
        return self

    def p(self, *texts: str) -> Doc:
        self.lines.extend(("b", t) for t in texts)
        return self

    def m(self, *texts: str) -> Doc:
        self.lines.extend(("m", t) for t in texts)
        return self

    def gap(self) -> Doc:
        self.lines.append(("s", ""))
        return self

    def annotate(self, *items: PendingAnswer) -> Doc:
        """Attach ground-truth items to the most recently added line."""
        if not self.lines:
            raise ValueError("Cannot annotate an empty Doc before adding a line")
        idx = len(self.lines) - 1
        self.annotations.setdefault(idx, []).extend(items)
        return self


@dataclass
class Page:
    title: str
    continued: bool
    lines: list[tuple[str, str]]
    mono_size: float


def paginate(docs: list[Doc]) -> tuple[list[Page], list[AnswerKeyItem]]:
    """Lay out docs onto 1-based pages and resolve every PendingAnswer to its exact page."""
    pages: list[Page] = []
    resolved: list[AnswerKeyItem] = []

    for doc in docs:
        cur: list[tuple[str, str]] = []
        y = float(CONTENT_TOP)
        n_pages = 0
        widest = max((stringWidth(t, *FONT["m"]) for s, t in doc.lines if s == "m"), default=0.0)
        mono_size = min(FONT["m"][1], FONT["m"][1] * WIDTH / widest) if widest else FONT["m"][1]

        def flush(title: str = doc.title, size: float = mono_size) -> None:
            nonlocal cur, y, n_pages
            pages.append(Page(title, n_pages > 0, cur, size))
            cur = []
            y = float(CONTENT_TOP)
            n_pages += 1

        for line_idx, (style, text) in enumerate(doc.lines):
            anns = doc.annotations.get(line_idx)
            parts = simpleSplit(text, *FONT["b"], WIDTH) if style == "b" else [text]
            # Keep annotated paragraphs on a single page so no ground-truth quote splits across a break.
            if anns and len(parts) > 1 and y - len(parts) * LEADING[style] < BOTTOM and cur:
                flush()
            first_page_for_line: int | None = None
            for part in parts:
                need = LEADING[style] + (2 * LEADING["b"] if style == "h" else 0)
                if y - need < BOTTOM and cur:
                    flush()
                    if style == "s":
                        continue
                if first_page_for_line is None:
                    first_page_for_line = len(pages) + 1
                cur.append((style, part))
                y -= LEADING[style]
            if anns:
                page_num = first_page_for_line if first_page_for_line is not None else len(pages) + 1
                for ann in anns:
                    resolved.append(
                        AnswerKeyItem(
                            item_id=f"ak-{len(resolved) + 1:05d}",
                            kind=ann.kind,
                            label=ann.label,
                            code=ann.code,
                            value=ann.value,
                            unit=ann.unit,
                            effective_time=ann.effective_time,
                            polarity=ann.polarity,
                            experiencer=ann.experiencer,
                            certainty=ann.certainty,
                            expected_status=ann.expected_status,
                            page=page_num,
                            quote=ann.quote,
                            edge_case=ann.edge_case,
                        )
                    )
        flush()
    return pages, resolved


def render(pages: list[Page], out: Path, *, title: str, printed: str) -> str:
    """Render pages deterministically (invariant=1) and return the PDF's SHA-256 hex digest."""
    out.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(out), pagesize=letter, invariant=1)
    c.setTitle(title)
    for i, page in enumerate(pages, start=1):
        c.setFont("Helvetica", 8)
        c.drawString(LEFT, TOP, BANNER)
        c.drawRightString(PAGE_W - LEFT, TOP, f"Page {i} of {len(pages)}")
        c.setFont("Helvetica-Bold", 12)
        c.drawString(LEFT, TOP - 20, page.title + (" (continued)" if page.continued else ""))
        c.line(LEFT, TOP - 27, PAGE_W - LEFT, TOP - 27)
        y = float(CONTENT_TOP)
        for style, text in page.lines:
            if style == "m":
                c.setFont(FONT["m"][0], page.mono_size)
                c.drawString(LEFT, y, text)
            elif style != "s":
                c.setFont(*FONT[style])
                c.drawString(LEFT, y, text)
            y -= LEADING[style]
        c.setFont("Helvetica", 7)
        c.drawString(LEFT, 30, FOOTER)
        c.drawRightString(PAGE_W - LEFT, 30, printed)
        c.showPage()
    c.save()
    return hashlib.sha256(out.read_bytes()).hexdigest()


# ---------------------------------------------------------------------------------------------------
# Seeded clinical data model (Days 1-3 ICU sepsis + Days 4..N step-down/recovery)
# ---------------------------------------------------------------------------------------------------
def us(dt: datetime) -> str:
    return dt.strftime("%m/%d/%Y %H:%M")


def hm(dt: datetime) -> str:
    return dt.strftime("%H:%M")


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:00")


def at(day: int, clock: str) -> datetime:
    h, m = (int(x) for x in clock.split(":"))
    return datetime.combine(ARRIVAL.date() + timedelta(days=day - 1), datetime.min.time()).replace(
        hour=h, minute=m
    )


@dataclass(frozen=True)
class Vitals:
    when: datetime
    hr: int
    sbp: int
    dbp: int
    map: int
    rr: int
    temp_c: float
    spo2: int
    o2: str
    gcs: int
    uop_ml_h: int


@dataclass(frozen=True)
class LabDef:
    name: str
    unit: str
    loinc: str
    low: float
    high: float
    values: tuple[str, ...]


@dataclass(frozen=True)
class MarEntry:
    when: datetime
    med: str
    dose: str
    route: str
    status: str
    by: str
    note: str = ""


NE = "Norepinephrine infusion"
PIP = "Piperacillin-tazobactam"
K_REDRAW = at(1, "23:40")
K_REDRAW_VALUE = "4.4"
HEMOLYZED_DRAW = 3

_BASE_LABS: dict[str, tuple[str, str, str, float, float, tuple[str, ...]]] = {
    "lactate": ("Lactate", "mmol/L", "2524-7", 0.5, 2.2, ("4.6", "5.1", "3.4", "2.6", "1.9", "1.4", "1.1")),
    "creatinine": (
        "Creatinine",
        "mg/dL",
        "2160-0",
        0.6,
        1.3,
        ("1.9", "2.3", "2.6", "2.4", "2.1", "1.7", "1.4"),
    ),
    "wbc": ("WBC", "K/uL", "6690-2", 4.0, 11.0, ("21.3", "22.8", "19.6", "17.1", "15.2", "12.4", "10.9")),
    "hemoglobin": (
        "Hemoglobin",
        "g/dL",
        "718-7",
        13.0,
        17.0,
        ("12.1", "11.2", "10.6", "10.4", "10.1", "10.3", "10.5"),
    ),
    "platelets": ("Platelets", "K/uL", "777-3", 150, 400, ("112", "98", "87", "91", "104", "131", "156")),
    "sodium": ("Sodium", "mmol/L", "2951-2", 135, 145, ("133", "134", "136", "137", "138", "139", "139")),
    "potassium": (
        "Potassium",
        "mmol/L",
        "2823-3",
        3.5,
        5.1,
        ("4.8", "5.3", "4.9", "6.4", "4.1", "3.9", "3.8"),
    ),
    "glucose": ("Glucose", "mg/dL", "2345-7", 70, 140, ("212", "188", "164", "151", "143", "128", "117")),
    "bilirubin": (
        "Total Bilirubin",
        "mg/dL",
        "1975-2",
        0.2,
        1.2,
        ("2.1", "2.4", "2.2", "1.9", "1.6", "1.3", "1.1"),
    ),
}


@dataclass(frozen=True)
class ChartData:
    days: int
    seed: int
    vitals: list[Vitals]
    draws: list[datetime]
    labs: dict[str, LabDef]
    mar: list[MarEntry]
    io: list[tuple[datetime, int, int, int]]

    def vit(self, day: int, clock: str) -> Vitals:
        when = at(day, clock)
        return min(self.vitals, key=lambda v: abs((v.when - when).total_seconds()))

    def lab_str(self, key: str, draw: int) -> str:
        d = self.labs[key]
        return f"{d.name} {d.values[draw]} {d.unit}"

    def last_draw_index(self) -> int:
        return len(self.draws) - 1


def lab_flag(d: LabDef, value: str) -> str:
    v = float(value)
    return "L" if v < d.low else ("H" if v > d.high else "")


def lab_line(d: LabDef, value: str, note: str = "") -> str:
    ref = f"Ref {d.low:g}-{d.high:g}"
    return f"{d.name:<16}{value:>6} {d.unit:<7} {lab_flag(d, value):<2} {ref:<14}{note}"


# ---------------------------------------------------------------------------------------------------
# Answer-key helpers. The key is exhaustive for what doc2fhir can auto-accept (catalog labs and vitals,
# catalog diagnoses): every patient value printed is keyed where it is printed, built from the same data
# that prints it. Expected status follows ADR 0003: a stated value with its unit (or one inherent unit)
# is `accepted`; a lab value without a unit, a range, a target or a baseline value is `needs_review`.
# ---------------------------------------------------------------------------------------------------
VITAL_CODES: dict[str, tuple[str, str | None]] = {
    "HR": ("8867-4", "/min"),
    "RR": ("9279-1", "/min"),
    "MAP": ("8478-0", "mmHg"),
    "SpO2": ("59408-5", "%"),
    "GCS": ("9269-2", None),
    "Temp": ("8310-5", None),
    "BP": ("85354-9", "mmHg"),  # blood pressure panel; value "sys/dia"
}


def vital(
    label: str,
    value: float | int | str,
    quote: str,
    *,
    unit: str | None = None,
    when: datetime | None = None,
    status: FindingStatus = FindingStatus.ACCEPTED,
    edge: EdgeCaseTag | None = None,
) -> PendingAnswer:
    code, inherent = VITAL_CODES[label]
    return PendingAnswer(
        kind=FindingKind.VITAL,
        label=label,
        code=code,
        value=value,
        unit=unit or inherent,
        effective_time=iso(when) if when else None,
        expected_status=status,
        quote=quote,
        edge_case=edge,
    )


def _num(value: str) -> float | str:
    try:
        return float(value)
    except ValueError:
        return value  # a range such as "140-180"


def lab(
    ld: LabDef,
    value: str,
    *,
    quote: str | None = None,
    when: datetime | None = None,
    unit: str | None = "",
    status: FindingStatus | None = None,
    edge: EdgeCaseTag | None = None,
) -> PendingAnswer:
    """A lab value. Default quote is "<Name> <value> <unit>". unit=None: written without a unit (review)."""
    stated_unit = ld.unit if unit == "" else unit
    return PendingAnswer(
        kind=FindingKind.LAB,
        label=ld.name,
        code=ld.loinc,
        value=_num(value),
        unit=stated_unit,
        effective_time=iso(when) if when else None,
        expected_status=status
        or (FindingStatus.ACCEPTED if stated_unit is not None else FindingStatus.NEEDS_REVIEW),
        quote=quote or f"{ld.name} {value} {ld.unit}",
        edge_case=edge,
    )


def vitals_sentence(v: Vitals, *, gcs: bool = False) -> str:
    """'Temp 38.9 C  HR 118  BP 92/54 mmHg  MAP 66  RR 24  SpO2 93 % on NC 4L.' (as notes print it)."""
    return (
        f"Temp {v.temp_c} C  HR {v.hr}  BP {v.sbp}/{v.dbp} mmHg  MAP {v.map}  RR {v.rr}  "
        f"SpO2 {v.spo2} % on {v.o2}." + (f" GCS {v.gcs}." if gcs else "")
    )


def vitals_sentence_items(
    v: Vitals, when: datetime | None = None, *, gcs: bool = False
) -> list[PendingAnswer]:
    items = [
        vital("Temp", v.temp_c, f"Temp {v.temp_c} C", unit="C", when=when),
        vital("HR", v.hr, f"HR {v.hr}", when=when),
        vital("BP", f"{v.sbp}/{v.dbp}", f"BP {v.sbp}/{v.dbp} mmHg", when=when),
        vital("MAP", v.map, f"MAP {v.map}", when=when),
        vital("RR", v.rr, f"RR {v.rr}", when=when),
        vital("SpO2", v.spo2, f"SpO2 {v.spo2} %", when=when),
    ]
    if gcs:
        items.append(vital("GCS", v.gcs, f"GCS {v.gcs}", when=when))
    return items


def flowsheet_row(v: Vitals) -> str:
    bp = f"{v.sbp}/{v.dbp}"
    return (
        f"{hm(v.when)}  {v.hr:>3}  {bp:<9}  {v.map:>3}  {v.rr:>2}  {v.temp_c:>6}  {v.spo2:>6}  "
        f"{v.o2:<9}  {v.gcs:>3}  {v.uop_ml_h:>8}"
    )


def flowsheet_row_items(v: Vitals) -> list[PendingAnswer]:
    """Every catalog value in a flowsheet row. Labels and units are in the column headers (Temp C, BP mmHg);
    urine output is not a catalog concept and is not keyed."""
    row = flowsheet_row(v)
    return [
        vital("HR", v.hr, row, when=v.when),
        vital("BP", f"{v.sbp}/{v.dbp}", row, when=v.when),
        vital("MAP", v.map, row, when=v.when),
        vital("RR", v.rr, row, when=v.when),
        vital("Temp", v.temp_c, row, unit="C", when=v.when),
        vital("SpO2", v.spo2, row, when=v.when),
        vital("GCS", v.gcs, row, when=v.when),
    ]


MAR_ACCEPTED = ("Given", "Started", "Rate change")


def mar_row(e: MarEntry) -> str:
    return f"{hm(e.when):<6} {e.med:<25} {e.dose:<16} {e.route:<5} {e.status:<12} {e.by:<18} {e.note}"


def mar_item(e: MarEntry) -> PendingAnswer:
    """One MAR administration. Value is the MAR status. Held or discontinued doses must go to review."""
    held = e.status in ("HELD", "Discontinued")
    return PendingAnswer(
        kind=FindingKind.MEDICATION,
        label=e.med,
        value=e.status,
        effective_time=iso(e.when),
        expected_status=FindingStatus.ACCEPTED if e.status in MAR_ACCEPTED else FindingStatus.NEEDS_REVIEW,
        quote=f"{e.med} {e.dose} {e.route} {e.status}",
        edge_case=EdgeCaseTag.HELD_OR_DISCONTINUED_MED if held else None,
    )


def generate_chart_data(days: int = 3, seed: int = 42) -> ChartData:
    if days < 1:
        raise ValueError("days must be >= 1")
    rng = random.Random(seed)

    # Days 1-3 acute ICU vitals series
    hours = list(range(0, 19)) + list(range(19, 43, 2)) + list(range(43, 56, 4))
    max_hour = days * 24
    vitals: list[Vitals] = []
    for t in hours:
        if t >= max_hour:
            break
        mean_ap = 58 + rng.randint(0, 2) if t < 2 else min(84, 62 + int(2.2 * (t - 2))) + rng.randint(-2, 2)
        hr = max(78, int(124 - 1.3 * t)) + rng.randint(-3, 3)
        rr = max(16, int(28 - 0.35 * t)) + rng.randint(-1, 1)
        temp = max(36.8, 39.2 - 0.045 * t) + rng.choice([-0.1, 0.0, 0.1])
        if t in (29, 30):
            temp = 38.4 if t == 30 else 38.1
        o2 = "RA" if t < 1 or t >= 43 else ("NC 4L" if t < 29 else "NC 2L")
        spo2 = 88 if t < 1 else min(97, 92 + t // 8) + rng.randint(-1, 1)
        gcs = 13 if t < 10 else (14 if t < 20 else 15)
        uop = 15 + rng.randint(0, 6) if t < 10 else min(110, 25 + 3 * t) + rng.randint(-5, 5)
        pp = 40 + rng.randint(-3, 3)
        vitals.append(
            Vitals(
                ARRIVAL + timedelta(hours=t),
                hr,
                mean_ap + (2 * pp) // 3,
                mean_ap - pp // 3,
                mean_ap,
                rr,
                round(temp, 1),
                spo2,
                o2,
                gcs,
                uop,
            )
        )

    # Days 4..N step-down/floor q4h vitals
    for day in range(4, days + 1):
        for clock in ("00:00", "04:00", "08:00", "12:00", "16:00", "20:00"):
            mean_ap = 80 + rng.randint(-4, 5)
            pp = 42 + rng.randint(-3, 4)
            vitals.append(
                Vitals(
                    at(day, clock),
                    hr=74 + rng.randint(-6, 8),
                    sbp=mean_ap + (2 * pp) // 3,
                    dbp=mean_ap - pp // 3,
                    map=mean_ap,
                    rr=16 + rng.randint(-2, 2),
                    temp_c=round(36.7 + rng.choice([-0.2, -0.1, 0.0, 0.1, 0.2]), 1),
                    spo2=min(99, 96 + rng.randint(-1, 2)),
                    o2="RA",
                    gcs=15,
                    uop_ml_h=85 + rng.randint(-15, 20),
                )
            )

    # Labs: Days 1-3 base draws + 1 daily morning draw for Days 4..N
    base_draws = [
        at(1, "05:55"),
        at(1, "11:00"),
        at(1, "17:00"),
        at(1, "23:00"),
        at(2, "05:00"),
        at(2, "17:00"),
        at(3, "05:00"),
    ]
    cutoff = ARRIVAL.date() + timedelta(days=days - 1)
    draws = [d for d in base_draws if d.date() <= cutoff]
    n_base = len(draws)
    for day in range(4, days + 1):
        draws.append(at(day, "05:30"))

    extra_days = max(0, days - 3)
    labs: dict[str, LabDef] = {}
    for key, (name, unit, loinc, low, high, base_vals) in _BASE_LABS.items():
        vals = list(base_vals[:n_base])
        for d_idx in range(extra_days):
            step = min(1.0, (d_idx + 1) / max(1, extra_days))
            if key == "lactate":
                vals.append(f"{max(0.7, round(1.1 - 0.2 * step + rng.uniform(-0.1, 0.1), 1)):.1f}")
            elif key == "creatinine":
                vals.append(f"{max(0.9, round(1.3 - 0.4 * step + rng.uniform(-0.05, 0.05), 1)):.1f}")
            elif key == "wbc":
                vals.append(f"{max(6.2, round(10.2 - 3.0 * step + rng.uniform(-0.4, 0.4), 1)):.1f}")
            elif key == "hemoglobin":
                vals.append(f"{round(10.6 + 1.2 * step + rng.uniform(-0.2, 0.2), 1):.1f}")
            elif key == "platelets":
                vals.append(str(int(round(165 + 75 * step + rng.randint(-8, 8)))))
            elif key == "sodium":
                vals.append(str(139 + rng.randint(-1, 1)))
            elif key == "potassium":
                vals.append(f"{round(4.0 + rng.uniform(-0.2, 0.2), 1):.1f}")
            elif key == "glucose":
                vals.append(str(118 + rng.randint(-10, 14)))
            elif key == "bilirubin":
                vals.append(f"{max(0.6, round(1.0 - 0.3 * step + rng.uniform(-0.05, 0.05), 1)):.1f}")
        labs[key] = LabDef(name=name, unit=unit, loinc=loinc, low=low, high=high, values=tuple(vals))

    base_mar = [
        MarEntry(at(1, "05:50"), "Lactated Ringer's bolus", "1000 mL", "IV", "Given", "RN D. Sample", "ED"),
        MarEntry(at(1, "06:05"), "Lactated Ringer's bolus", "1000 mL", "IV", "Given", "RN D. Sample", "ED"),
        MarEntry(at(1, "06:10"), "Vancomycin", "1750 mg", "IV", "Given", "RN D. Sample", "loading dose, ED"),
        MarEntry(at(1, "06:20"), PIP, "4.5 g", "IV", "Given", "RN D. Sample", "ED"),
        MarEntry(at(1, "06:30"), NE, "0.05 mcg/kg/min", "IV", "Started", "RN D. Sample", "MAP 58"),
        MarEntry(
            at(1, "06:40"),
            "Lactated Ringer's bolus",
            "500 mL",
            "IV",
            "Given",
            "RN D. Sample",
            "30 mL/kg done",
        ),
        MarEntry(at(1, "07:30"), NE, "0.10 mcg/kg/min", "IV", "Rate change", "RN E. Example"),
        MarEntry(at(1, "08:00"), "Azithromycin", "500 mg", "IV", "Given", "RN E. Example"),
        MarEntry(at(1, "09:00"), NE, "0.12 mcg/kg/min", "IV", "Rate change", "RN E. Example", "peak dose"),
        MarEntry(at(1, "10:05"), "Acetaminophen", "1000 mg", "IV", "Given", "RN E. Example", "Temp 38.8 C"),
        MarEntry(at(1, "13:00"), NE, "0.10 mcg/kg/min", "IV", "Rate change", "RN E. Example"),
        MarEntry(at(1, "14:20"), PIP, "4.5 g", "IV", "Given", "RN E. Example", "extended infusion q8h"),
        MarEntry(at(1, "17:30"), "Insulin lispro", "2 units", "SQ", "Given", "RN E. Example", "glucose 164"),
        MarEntry(at(1, "18:00"), "Vancomycin", "1250 mg", "IV", "Given", "RN E. Example", "per pharmacy"),
        MarEntry(at(1, "21:00"), "Heparin", "5000 units", "SQ", "Given", "RN F. Placeholder"),
        MarEntry(at(1, "22:00"), NE, "0.08 mcg/kg/min", "IV", "Rate change", "RN F. Placeholder"),
        MarEntry(at(1, "22:20"), PIP, "4.5 g", "IV", "Given", "RN F. Placeholder"),
        MarEntry(at(2, "02:00"), NE, "0.06 mcg/kg/min", "IV", "Rate change", "RN F. Placeholder"),
        MarEntry(
            at(2, "06:00"), "Vancomycin", "1250 mg", "IV", "HELD", "RN F. Placeholder", "trough 24.1 mcg/mL"
        ),
        MarEntry(at(2, "06:20"), PIP, "4.5 g", "IV", "Given", "RN F. Placeholder"),
        MarEntry(at(2, "08:00"), "Azithromycin", "500 mg", "IV", "Given", "RN G. Testnurse"),
        MarEntry(at(2, "08:00"), "Pantoprazole", "40 mg", "IV", "Given", "RN G. Testnurse"),
        MarEntry(at(2, "09:00"), "Heparin", "5000 units", "SQ", "Given", "RN G. Testnurse"),
        MarEntry(at(2, "10:00"), NE, "0.03 mcg/kg/min", "IV", "Rate change", "RN G. Testnurse"),
        MarEntry(
            at(2, "10:30"), "Vancomycin", "-", "IV", "Discontinued", "Dr. B. Example", "MRSA PCR negative"
        ),
        MarEntry(at(2, "11:20"), "Acetaminophen", "1000 mg", "IV", "Given", "RN G. Testnurse", "Temp 38.4 C"),
        MarEntry(at(2, "14:20"), PIP, "4.5 g", "IV", "Given", "RN G. Testnurse"),
        MarEntry(at(2, "15:00"), NE, "0 mcg/kg/min", "IV", "Stopped", "RN G. Testnurse", "MAP > 65 x 2 h"),
        MarEntry(at(2, "21:00"), "Heparin", "5000 units", "SQ", "Given", "RN F. Placeholder"),
        MarEntry(at(2, "22:20"), PIP, "4.5 g", "IV", "Given", "RN F. Placeholder", "last dose"),
        MarEntry(at(2, "22:30"), PIP, "-", "IV", "Discontinued", "Dr. B. Example", "narrowed to ceftriaxone"),
        MarEntry(at(3, "06:00"), "Ceftriaxone", "2 g", "IV", "Given", "RN F. Placeholder", "first dose"),
        MarEntry(at(3, "08:00"), "Azithromycin", "500 mg", "IV", "Given", "RN G. Testnurse", "day 3 of 3"),
        MarEntry(at(3, "08:00"), "Pantoprazole", "40 mg", "IV", "Given", "RN G. Testnurse"),
        MarEntry(at(3, "09:00"), "Heparin", "5000 units", "SQ", "Given", "RN G. Testnurse"),
        MarEntry(at(3, "09:10"), "Metformin", "1000 mg", "PO", "HELD", "RN G. Testnurse", "AKI, per team"),
        MarEntry(at(3, "09:10"), "Lisinopril", "20 mg", "PO", "HELD", "RN G. Testnurse", "AKI, per team"),
        MarEntry(at(3, "21:00"), "Atorvastatin", "40 mg", "PO", "Due", "-", "scheduled after transfer"),
    ]
    mar = [e for e in base_mar if e.when.date() <= cutoff]
    for day in range(4, days + 1):
        mar.extend(
            [
                MarEntry(
                    at(day, "06:00"),
                    "Ceftriaxone",
                    "2 g",
                    "IV",
                    "Given",
                    "RN P. Floor",
                    f"day {day - 2} of 14",
                ),
                MarEntry(at(day, "09:00"), "Heparin", "5000 units", "SQ", "Given", "RN P. Floor"),
                MarEntry(
                    at(day, "09:10"),
                    "Lisinopril",
                    "20 mg",
                    "PO",
                    "Given",
                    "RN P. Floor",
                    "restarted on floor",
                ),
                MarEntry(at(day, "21:00"), "Heparin", "5000 units", "SQ", "Given", "RN Q. Night"),
                MarEntry(at(day, "21:00"), "Atorvastatin", "40 mg", "PO", "Given", "RN Q. Night"),
            ]
        )

    base_io = [
        (at(1, "05:00"), 3180, 0, 160),
        (at(1, "13:00"), 820, 0, 310),
        (at(1, "21:00"), 610, 0, 420),
        (at(2, "05:00"), 540, 120, 610),
        (at(2, "13:00"), 380, 360, 760),
        (at(2, "21:00"), 240, 240, 830),
        (at(3, "05:00"), 150, 600, 880),
    ]
    io = [row for row in base_io if row[0].date() <= cutoff]
    for day in range(4, days + 1):
        io.append((at(day, "07:00"), 100, 1650 + rng.randint(-150, 200), 1700 + rng.randint(-150, 200)))

    return ChartData(days=days, seed=seed, vitals=vitals, draws=draws, labs=labs, mar=mar, io=io)


# ---------------------------------------------------------------------------------------------------
# Extended recovery-day document builders (Days 4..N, 5 pages per day -> 100+ pages at ~18 days)
# ---------------------------------------------------------------------------------------------------
def recovery_progress_note(day: int, data: ChartData) -> Doc:
    date = ARRIVAL.date() + timedelta(days=day - 1)
    v = data.vit(day, "08:00")
    draw = 6 + (day - 3)
    d = Doc(f"MEDICAL FLOOR PROGRESS NOTE - HOSPITAL DAY {day}")
    d.p(f"Date of Service: {date:%m/%d/%Y} 09:00    Attending: Dr. C. Floor")
    d.h("Interval events")
    d.p(
        f"Hospital day {day} on medical floor (room 5W-08). Afebrile, hemodynamically stable on room air. "
        "Continuing IV ceftriaxone for pneumococcal bacteremia. Ambulating in hallway with physical therapy. "
        "Denies chest pain, denies shortness of breath, no diarrhea."
    )
    d.h("Objective")
    d.p(f"Vitals: {vitals_sentence(v)}").annotate(*vitals_sentence_items(v, at(day, "09:00")))
    labs_today = ("lactate", "creatinine", "wbc", "platelets", "potassium")
    d.p(f"Labs today: {', '.join(data.lab_str(k, draw) for k in labs_today)}.").annotate(
        *(lab(data.labs[k], data.labs[k].values[draw], when=data.draws[draw]) for k in labs_today)
    )
    d.h("Assessment and plan")
    d.p(f"1. Pneumococcal pneumonia with bacteremia: improving on ceftriaxone (day {day - 2} of 14).")
    d.p(f"2. Acute kidney injury: resolving, {data.lab_str('creatinine', draw)}.").annotate(
        lab(data.labs["creatinine"], data.labs["creatinine"].values[draw], when=data.draws[draw])
    )
    d.p("3. Type 2 diabetes mellitus and hypertension: stable on floor regimen.")
    return d


def recovery_vitals_page(day: int, data: ChartData) -> Doc:
    date = ARRIVAL.date() + timedelta(days=day - 1)
    d = Doc(f"FLOOR FLOWSHEET - VITAL SIGNS - {date:%m/%d/%Y}")
    d.p("Frequency: every 4 hours on medical floor 5W-08. Patient on room air, ambulating independently.")
    d.m(
        "Time   HR   BP (mmHg)  MAP  RR  Temp C  SpO2 %  O2 device  GCS  UOP mL/h",
        "-----  ---  ---------  ---  --  ------  ------  ---------  ---  --------",
    )
    for v in (v for v in data.vitals if v.when.date() == date):
        d.m(flowsheet_row(v)).annotate(*flowsheet_row_items(v))
    d.gap().h("Nursing assessments")
    d.p("Pain 0/10. Alert and oriented x4. Regular diabetic diet tolerated. Fall risk low.")
    return d


def recovery_lab_report(day: int, data: ChartData) -> Doc:
    date = ARRIVAL.date() + timedelta(days=day - 1)
    draw_idx = 6 + (day - 3)
    drawn = data.draws[draw_idx]
    d = Doc(f"LABORATORY RESULTS - {date:%Y-%m-%d}")
    d.p("Performing lab: Synthetic Regional Medical Center Core Laboratory. Flags: H high, L low.")
    d.gap().h(
        f"Collected: {drawn:%Y-%m-%d %H:%M}    Received: {hm(drawn + timedelta(minutes=8))}    "
        f"Resulted: {hm(drawn + timedelta(minutes=24))}"
    )
    for ld in data.labs.values():
        val = ld.values[draw_idx]
        d.m(lab_line(ld, val)).annotate(lab(ld, val, when=drawn))
    return d


def recovery_mar_page(day: int, data: ChartData) -> Doc:
    date = ARRIVAL.date() + timedelta(days=day - 1)
    d = Doc(f"MEDICATION ADMINISTRATION RECORD - {date:%m/%d/%Y}")
    d.p("All administrations scanned with barcode unless noted. Floor 5W-08.")
    d.m(
        f"{'Time':<6} {'Medication':<25} {'Dose':<16} {'Route':<5} {'Status':<12} {'By':<18} Comment",
        "-" * 100,
    )
    for e in (e for e in data.mar if e.when.date() == date):
        d.m(mar_row(e)).annotate(mar_item(e))
    return d


def recovery_nursing_note(day: int, data: ChartData) -> Doc:
    v_am = data.vit(day, "08:00")
    v_pm = data.vit(day, "20:00")
    d = Doc(f"FLOOR NURSING NOTES - HOSPITAL DAY {day}")
    d.h(f"{us(at(day, '18:30'))}  RN P. Floor  -  Day shift 07:00-19:00")
    d.p(
        f"Patient resting comfortably on room air (SpO2 {v_am.spo2} %, HR {v_am.hr}). Completed morning "
        "ceftriaxone infusion without reaction. Walked 120 m in hallway with physical therapy. Appetite good."
    ).annotate(
        vital("SpO2", v_am.spo2, f"SpO2 {v_am.spo2} %", when=v_am.when),
        vital("HR", v_am.hr, f"HR {v_am.hr}", when=v_am.when),
    )
    d.gap().h(f"{us(at(day, '22:15'))}  RN Q. Night  -  Evening check")
    d.p(
        f"Evening vitals stable: BP {v_pm.sbp}/{v_pm.dbp} mmHg, Temp {v_pm.temp_c} C. "
        "No chest pain, no respiratory distress. Sleeping quietly."
    ).annotate(
        vital("BP", f"{v_pm.sbp}/{v_pm.dbp}", f"BP {v_pm.sbp}/{v_pm.dbp} mmHg", when=v_pm.when),
        vital("Temp", v_pm.temp_c, f"Temp {v_pm.temp_c} C", unit="C", when=v_pm.when),
    )
    return d

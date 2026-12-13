"""16-section Taiwanese GHS SDS HTML/PDF generator & bottle label generator."""

from __future__ import annotations

import base64
import html as html_lib
import io
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Optional

import qrcode
from jinja2 import Environment, FileSystemLoader, select_autoescape
from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPageLayout, QPageSize, QPainter, QTextDocument
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

from app.config import DATA_DIR
from app.schemas import LabelRequest, SDSPayload


def _ensure_qt_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


class SDSGenerator:
    """Renders 16-section SDS and bottle/prepared-reagent labels to HTML and PDF."""

    def __init__(self, data_dir: Optional[Path] = None) -> None:
        self.data_dir = data_dir or DATA_DIR
        self.templates_dir = self.data_dir / "templates"
        self.pictograms_dir = self.data_dir / "ghs_pictograms"
        self.env = Environment(
            loader=FileSystemLoader(str(self.templates_dir)),
            autoescape=select_autoescape(["html", "xml"]),
        )
        hp_en_path = self.data_dir / "ghs_hp_en.json"
        self._hp_en = (
            json.loads(hp_en_path.read_text(encoding="utf-8"))
            if hp_en_path.exists()
            else {"h_codes": {}, "p_codes": {}}
        )
        hp_zh_path = self.data_dir / "ghs_hp_zh_tw.json"
        self._hp_zh = (
            json.loads(hp_zh_path.read_text(encoding="utf-8"))
            if hp_zh_path.exists()
            else {"h_codes": {}, "p_codes": {}}
        )

    @staticmethod
    def _translate_code_list(
        codes: list[str],
        table: dict[str, str],
        sep: str = "：",
        joiner: str = "",
    ) -> list[str]:
        out: list[str] = []
        for code in codes:
            raw = code.strip()
            if not raw:
                continue
            desc = table.get(raw) or table.get(raw.upper())
            if not desc and "+" in raw:
                parts = [p.strip() for p in raw.split("+") if p.strip()]
                translated = [table.get(p) or table.get(p.upper()) for p in parts]
                if all(translated):
                    desc = joiner.join(t for t in translated if t)
            if not desc and len(raw) > 4 and raw[:4].upper() in table:
                desc = table[raw[:4].upper()]
            out.append(f"{raw}{sep}{desc}" if desc else raw)
        return out

    def _svg_data_uri(self, code: str) -> Optional[str]:
        """Load exact GHS PNG pictogram (or render SVG fallback) as PNG data URI."""
        png_path = self.pictograms_dir / f"{code}.png"
        if png_path.exists():
            b64 = base64.b64encode(png_path.read_bytes()).decode("ascii")
            return f"data:image/png;base64,{b64}"

        svg_path = self.pictograms_dir / f"{code}.svg"
        if not svg_path.exists():
            return None
        _ensure_qt_app()
        renderer = QSvgRenderer(str(svg_path))
        if not renderer.isValid():
            return None
        img = QImage(128, 128, QImage.Format.Format_ARGB32)
        img.fill(Qt.GlobalColor.transparent)
        painter = QPainter(img)
        renderer.render(painter)
        painter.end()

        qbuf = QBuffer()
        qbuf.open(QIODevice.OpenModeFlag.WriteOnly)
        img.save(qbuf, "PNG")
        b64 = base64.b64encode(bytes(qbuf.data())).decode("ascii")
        return f"data:image/png;base64,{b64}"

    def _qr_data_uri(self, text: str) -> str:
        qr = qrcode.QRCode(border=1, box_size=8)
        qr.add_data(text)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/png;base64,{b64}"

    def _prepare_english_sds(self, sds: SDSPayload) -> tuple[SDSPayload, str, list[str], list[str]]:
        """Prepare English signal word, H/P statements, and fallback English defaults."""
        sig_map = {"危險": "Danger", "警告": "Warning", None: "None", "": "None"}
        signal_en = sig_map.get(sds.signal_word, sds.signal_word or "None")
        h_tbl = self._hp_en.get("h_codes", {})
        p_tbl = self._hp_en.get("p_codes", {})
        h_en = self._translate_code_list(sds.h_codes, h_tbl, sep=": ", joiner=" ")
        p_en = self._translate_code_list(sds.p_codes, p_tbl, sep=": ", joiner=" ")

        defaults = SDSPayload(cas_number=sds.cas_number)
        en_defaults = {
            "recommended_use": "Laboratory teaching, analysis, and research.",
            "first_aid_ingestion": "1. Never give anything by mouth to an unconscious person.\n2. Rinse mouth with water. Do NOT induce vomiting.\n3. Seek medical attention immediately.",
            "first_aid_inhalation": "1. Remove victim to fresh air and keep at rest in a position comfortable for breathing.\n2. Seek medical attention if symptoms persist.",
            "first_aid_eye": "1. Rinse cautiously with water for at least 10-15 minutes.\n2. Remove contact lenses if present and easy to do.\n3. Seek medical attention immediately.",
            "first_aid_skin": "1. Take off contaminated clothing immediately.\n2. Wash skin with plenty of water for at least 5-15 minutes.\n3. Seek medical attention if irritation persists.",
            "first_aid_symptoms": "May cause irritation, redness, or systemic effects depending on exposure route.",
            "first_aid_rescuer_ppe": "Wear appropriate PPE (chemical-resistant gloves, goggles, protective clothing).",
            "first_aid_physician_note": "Treat symptomatically and supportively.",
            "fire_extinguishing_media": "Water spray, carbon dioxide, dry chemical powder, or alcohol-resistant foam.",
            "fire_special_hazards": "May emit toxic or irritating fumes when heated to decomposition.",
            "fire_procedures": "1. Fight fire from a safe distance and upwind.\n2. Cool exposed containers with water spray.",
            "fire_ppe": "Wear self-contained breathing apparatus (SCBA) and full chemical protective suit.",
            "release_personal": "1. Restrict access to area until cleanup is complete.\n2. Wear appropriate PPE.",
            "release_env": "1. Ventilate area and eliminate ignition sources.\n2. Prevent entry into sewers or waterways.",
            "release_cleanup": "Absorb with inert material and place in labeled waste container for disposal.",
            "handling_notes": "1. Handle in a chemical fume hood with proper training.\n2. Avoid contact with incompatible materials.",
            "storage_notes": "1. Store in a cool, dry, well-ventilated area away from heat and incompatible materials.\n2. Keep container tightly closed.",
            "eng_controls": "Use local exhaust ventilation or chemical fume hood; provide eyewash and safety shower.",
            "ppe_hands": "Chemical-resistant gloves (Nitrile, Butyl, or Viton).",
            "ppe_skin_body": "Lab coat or chemical protective suit.",
            "ppe_respiratory": "Use approved respirator if ventilation is inadequate.",
            "ppe_eyes": "Chemical safety goggles / face shield.",
            "hygiene_measures": "Wash hands thoroughly after handling. Do not eat, drink, or smoke in work area.",
            "stability": "Stable under normal ambient conditions.",
            "hazardous_reactions": "May react violently with incompatible materials (strong acids, bases, or oxidizers).",
            "conditions_to_avoid": "Heat, sparks, open flames, direct sunlight.",
            "materials_to_avoid": "Strong acids, strong bases, strong oxidizing agents.",
            "decomp_products": "Carbon oxides, nitrogen oxides, or corrosive gases.",
            "tox_routes": "Skin contact, inhalation, ingestion, eye contact.",
            "tox_symptoms": "Irritation or systemic toxicity depending on dose and route.",
            "disposal_methods": "Dispose of contents/container in accordance with local and institutional hazardous waste regulations.",
            "regulations": "Applicable occupational health, chemical labeling, and hazardous waste regulations.",
            "preparer_org": "GEMS Laboratory Chemical Safety System (GLCSS)",
            "preparer_name": "System Auto-Compiled",
        }
        updates: dict[str, Any] = {}
        for field_name, en_val in en_defaults.items():
            if getattr(sds, field_name) == getattr(defaults, field_name):
                updates[field_name] = en_val

        from app.core.chem_resolver import H_CLASSIFICATION_MAP_EN, ZH_TO_EN_CLASSIFICATION

        en_classes: list[str] = []
        for cls in sds.hazard_classifications:
            mapped = ZH_TO_EN_CLASSIFICATION.get(cls, cls)
            if mapped and mapped not in en_classes:
                en_classes.append(mapped)
        if not en_classes and sds.h_codes:
            for code in sds.h_codes:
                mapped = H_CLASSIFICATION_MAP_EN.get(code)
                if mapped and mapped not in en_classes:
                    en_classes.append(mapped)
        if en_classes:
            updates["hazard_classifications"] = en_classes

        en_sds = sds.model_copy(update=updates) if updates else sds
        return en_sds, signal_en, h_en, p_en

    def render_sds_html(
        self,
        sds: SDSPayload,
        language: Literal["zh-TW", "en"] = "zh-TW",
    ) -> str:
        """Render 16-section SDS HTML string in Traditional Chinese or English."""
        pictogram_uris = [
            uri for code in sds.ghs_pictograms if (uri := self._svg_data_uri(code)) is not None
        ]
        if language == "en":
            en_sds, signal_en, h_en, p_en = self._prepare_english_sds(sds)
            template = self.env.get_template("sds_16_sections_en.html")
            return template.render(
                sds=en_sds,
                pictogram_uris=pictogram_uris,
                signal_word_en=signal_en,
                h_statements_en=h_en,
                p_statements_en=p_en,
                generated_at_str=sds.generated_at.strftime("%Y-%m-%d %H:%M"),
            )

        zh_updates: dict[str, Any] = {}
        if sds.h_codes and (
            not sds.h_statements_zh
            or any("：" not in s and ":" not in s for s in sds.h_statements_zh)
        ):
            zh_updates["h_statements_zh"] = self._translate_code_list(
                sds.h_codes, self._hp_zh.get("h_codes", {}), sep="：", joiner="；"
            )
        if sds.p_codes and (
            not sds.p_statements_zh
            or any("：" not in s and ":" not in s for s in sds.p_statements_zh)
        ):
            zh_updates["p_statements_zh"] = self._translate_code_list(
                sds.p_codes, self._hp_zh.get("p_codes", {}), sep="：", joiner=""
            )
        zh_sds = sds.model_copy(update=zh_updates) if zh_updates else sds

        template = self.env.get_template("sds_16_sections.html")
        return template.render(
            sds=zh_sds,
            pictogram_uris=pictogram_uris,
            generated_at_str=sds.generated_at.strftime("%Y-%m-%d %H:%M"),
        )

    def export_sds_pdf(
        self,
        sds: SDSPayload,
        output_path: Path | str,
        language: Literal["zh-TW", "en"] = "zh-TW",
    ) -> Path:
        """Export 16-section SDS to PDF using Qt QTextDocument + QPrinter."""
        html = self.render_sds_html(sds, language=language)
        return self._html_to_pdf(html, Path(output_path), page_size=QPageSize.PageSizeId.A4)

    def render_label_html(self, label: LabelRequest) -> str:
        """Render bottle / prepared reagent label HTML string."""
        template = self.env.get_template("bottle_label.html")
        pictogram_uris = [
            uri for code in label.ghs_pictograms if (uri := self._svg_data_uri(code)) is not None
        ]
        cas_clean = label.cas_number.strip()
        qr_payload = (
            f"https://pubchem.ncbi.nlm.nih.gov/#query={cas_clean}"
            if cas_clean and not cas_clean.startswith("MIX-")
            else f"GLCSS:{label.barcode}"
        )
        qr_uri = self._qr_data_uri(qr_payload)
        return template.render(
            label=label,
            pictogram_uris=pictogram_uris,
            qr_uri=qr_uri,
        )

    def export_label_pdf(self, label: LabelRequest, output_path: Path | str) -> Path:
        """Export bottle / prepared reagent label to A6 PDF."""
        html = self.render_label_html(label)
        return self._html_to_pdf(html, Path(output_path), page_size=QPageSize.PageSizeId.A6)

    def export_cabinet_list_pdf(
        self,
        cabinet_title: str,
        items: list[dict[str, str]],
        output_path: Path | str,
        lab_name: str = "",
        language: Literal["zh-TW", "en"] = "zh-TW",
    ) -> Path:
        """Export a printable A4 PDF table of all chemicals in a cabinet/filter."""
        title = f"{cabinet_title} Chemical List"
        headers = ["#", "Name (ZH)", "Name (EN)", "CAS No.", "Signal Word", "Control Level", "GHS", "Location"]
        rows_html: list[str] = []
        for idx, row in enumerate(items, 1):
            cells = [
                str(idx),
                row.get("name_zh", ""),
                row.get("name_en", ""),
                row.get("cas", ""),
                row.get("signal", ""),
                row.get("control", ""),
                row.get("ghs", ""),
                row.get("location", ""),
            ]
            tds = "".join(f"<td>{html_lib.escape(c)}</td>" for c in cells)
            rows_html.append(f"<tr>{tds}</tr>")
        if not rows_html:
            rows_html.append(
                "<tr><td colspan='8' style='text-align:center;color:#64748b;'>No chemicals in this cabinet.</td></tr>"
            )

        ths = "".join(f"<th>{html_lib.escape(h)}</th>" for h in headers)
        date_str = datetime.now().strftime("%Y-%m-%d")
        html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<style>
  body {{ font-family: "Microsoft JhengHei", "Segoe UI", sans-serif; font-size: 9.5pt; color: #0f172a; margin: 14px; }}
  h1 {{ font-size: 14pt; color: #1e3a8a; border-bottom: 2px solid #1e3a8a; padding-bottom: 4px; margin-bottom: 8px; }}
  .meta {{ font-size: 9pt; color: #334155; margin-bottom: 10px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 8pt; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 4px 5px; text-align: left; vertical-align: top; }}
  th {{ background: #e2e8f0; font-weight: bold; }}
  td:nth-child(1), td:nth-child(4), td:nth-child(5), td:nth-child(6) {{ white-space: nowrap; }}
  tr:nth-child(even) td {{ background: #f8fafc; }}
</style></head>
<body>
  <h1>{html_lib.escape(title)}</h1>
  <div class="meta"><b>Print Date:</b> {date_str}</div>
  <table>
    <thead><tr>{ths}</tr></thead>
    <tbody>{"".join(rows_html)}</tbody>
  </table>
</body></html>"""
        return self._html_to_pdf(html, Path(output_path), page_size=QPageSize.PageSizeId.A4)

    def _html_to_pdf(
        self,
        html: str,
        output_path: Path,
        page_size: QPageSize.PageSizeId = QPageSize.PageSizeId.A4,
    ) -> Path:
        _ensure_qt_app()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(str(output_path))
        printer.setPageSize(QPageSize(page_size))
        printer.setPageOrientation(QPageLayout.Orientation.Portrait)

        doc = QTextDocument()
        doc.setHtml(html)
        doc.print_(printer)
        return output_path

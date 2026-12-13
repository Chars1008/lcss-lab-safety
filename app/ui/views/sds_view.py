"""SDS editor (16-section tabbed editor), PDF export, bottle label generator, and supplier PDF archive view."""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QThreadPool, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.config import AppSettings, EXPORTS_DIR, LABELS_DIR, SDS_FILES_DIR
from app.core.chem_resolver import ChemResolver
from app.core.llm_service import LocalLLMService
from app.core.pdf_parser import PDFParser
from app.core.sds_generator import SDSGenerator
from app.db.database import DatabaseManager
from app.db.repository import LCSSRepository
from app.schemas import ItemType, LabelRequest, SDSPayload
from app.ui.widgets.common import GHSPictogramStrip
from app.ui.workers import AsyncWorker


def _make_scroll_tab(form: QFormLayout) -> QScrollArea:
    container = QWidget()
    container.setLayout(form)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setWidget(container)
    return scroll


class SDSView(QWidget):
    """16-section Taiwanese GHS SDS editor/exporter, supplier PDF importer, and label printer."""

    def __init__(
        self,
        db: DatabaseManager,
        settings: AppSettings,
        resolver: ChemResolver,
        sds_gen: SDSGenerator,
        pdf_parser: PDFParser,
        llm_service: LocalLLMService,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self.settings = settings
        self.resolver = resolver
        self.sds_gen = sds_gen
        self.pdf_parser = pdf_parser
        self.llm_service = llm_service
        self.thread_pool = QThreadPool.globalInstance()
        self._current_chem_id: Optional[int] = None
        self._current_payload: Optional[SDSPayload] = None
        self._ui_lang: str = settings.ui_language

        layout = QVBoxLayout(self)
        top_row = QHBoxLayout()
        self.select_chem_lbl = QLabel("選擇化學品：")
        top_row.addWidget(self.select_chem_lbl)
        self.chem_combo = QComboBox()
        self.chem_combo.currentIndexChanged.connect(self._on_chem_changed)
        self.reload_btn = QPushButton("重新載入清單")
        self.reload_btn.clicked.connect(self.reload_chemicals)
        self.enrich_btn = QPushButton("線上補全物化/危害資料")
        self.enrich_btn.clicked.connect(self._on_enrich_online)
        top_row.addWidget(self.chem_combo, 1)
        top_row.addWidget(self.reload_btn)
        top_row.addWidget(self.enrich_btn)
        layout.addLayout(top_row)

        self.active_chem_banner = QLabel("目前編輯：尚未選擇化學品")
        self.active_chem_banner.setStyleSheet(
            "background: #eff6ff; border: 1px solid #93c5fd; padding: 6px 10px; border-radius: 4px; font-weight: bold; color: #1e3a8a;"
        )
        layout.addWidget(self.active_chem_banner)

        self.ghs_strip = GHSPictogramStrip()
        layout.addWidget(self.ghs_strip)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left panel: Saved SDS overview table + Archived Supplier PDFs
        self.saved_box = QGroupBox("已儲存 SDS 清單")
        saved_layout = QVBoxLayout(self.saved_box)
        self.saved_sds_table = QTableWidget(0, 4)
        self.saved_sds_table.setHorizontalHeaderLabels(["品名", "CAS No.", "狀態 / 來源", "原廠 PDF"])
        self.saved_sds_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.saved_sds_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.saved_sds_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.saved_sds_table.itemSelectionChanged.connect(self._on_saved_table_selected)
        saved_layout.addWidget(self.saved_sds_table, 3)

        self.archived_lbl = QLabel("已歸檔原廠 SDS PDF（雙擊開啟）：")
        saved_layout.addWidget(self.archived_lbl)
        self.archived_pdf_list = QListWidget()
        self.archived_pdf_list.setMaximumHeight(110)
        self.archived_pdf_list.itemDoubleClicked.connect(self._on_open_archived_pdf)
        saved_layout.addWidget(self.archived_pdf_list, 1)
        splitter.addWidget(self.saved_box)

        # Right panel: 5-tab 16-section SDS editor
        self.tabs = QTabWidget()

        # Tab 1: Sections 1-3 (Identification, Hazards, Composition)
        self.f1 = QFormLayout()
        self.epa_no_edit = QLineEdit()
        self.name_zh_edit = QLineEdit()
        self.name_en_edit = QLineEdit()
        self.other_names_edit = QLineEdit()
        self.supplier_edit = QLineEdit()
        self.recommended_use_edit = QLineEdit()
        self.signal_word_combo = QComboBox()
        self.signal_word_combo.addItem("危險 (Danger)", "危險")
        self.signal_word_combo.addItem("警告 (Warning)", "警告")
        self.signal_word_combo.addItem("無 (None)", "無")
        self.ghs_pictograms_edit = QLineEdit()
        self.ghs_pictograms_edit.setPlaceholderText("例如：GHS05, GHS07")
        self.hazard_classes_edit = QTextEdit()
        self.hazard_classes_edit.setMaximumHeight(68)
        self.h_codes_edit = QLineEdit()
        self.h_codes_edit.setPlaceholderText("例如：H314, H318")
        self.p_codes_edit = QLineEdit()
        self.p_codes_edit.setPlaceholderText("例如：P280, P305+P351+P338")
        self.other_hazards_edit = QLineEdit()
        self.synonyms_edit = QLineEdit()
        self.conc_pct_edit = QLineEdit()
        self.preparer_org_edit = QLineEdit()
        self.preparer_name_edit = QLineEdit()
        self.f1.addRow("列管編號：", self.epa_no_edit)
        self.f1.addRow("第 1 節 化學品中文名稱：", self.name_zh_edit)
        self.f1.addRow("第 1 節 化學品英文名稱：", self.name_en_edit)
        self.f1.addRow("第 1 節 其他名稱：", self.other_names_edit)
        self.f1.addRow("第 1 節 供應商名稱/地址：", self.supplier_edit)
        self.f1.addRow("第 1 節 建議用途：", self.recommended_use_edit)
        self.f1.addRow("第 2 節 警示語：", self.signal_word_combo)
        self.f1.addRow("第 2 節 GHS 危害圖示代碼：", self.ghs_pictograms_edit)
        self.f1.addRow("第 2 節 GHS 危害分類（每行一項）：", self.hazard_classes_edit)
        self.f1.addRow("第 2 節 危害防範代碼 (H-codes)：", self.h_codes_edit)
        self.f1.addRow("第 2 節 危害防範措施 (P-codes)：", self.p_codes_edit)
        self.f1.addRow("第 2 節 其他危害：", self.other_hazards_edit)
        self.f1.addRow("第 3 節 同義名稱：", self.synonyms_edit)
        self.f1.addRow("第 3 節 成分百分比：", self.conc_pct_edit)
        self.f1.addRow("第 16 節 製表者單位：", self.preparer_org_edit)
        self.f1.addRow("第 16 節 製表人姓名：", self.preparer_name_edit)
        self.tabs.addTab(_make_scroll_tab(self.f1), "1-3 辨識與製表")

        # Tab 2: Section 4-5 (First Aid & Fire Fighting)
        self.f2 = QFormLayout()
        self.fa_ingest_edit = QTextEdit()
        self.fa_inhale_edit = QTextEdit()
        self.fa_eye_edit = QTextEdit()
        self.fa_skin_edit = QTextEdit()
        self.fa_symptoms_edit = QTextEdit()
        self.fa_physician_edit = QTextEdit()
        self.fire_media_edit = QLineEdit()
        self.fire_hazards_edit = QTextEdit()
        self.fire_proc_edit = QTextEdit()
        for te in (
            self.fa_ingest_edit, self.fa_inhale_edit, self.fa_eye_edit, self.fa_skin_edit,
            self.fa_symptoms_edit, self.fa_physician_edit, self.fire_hazards_edit, self.fire_proc_edit,
        ):
            te.setMaximumHeight(58)
        self.f2.addRow("第 4 節 食入急救：", self.fa_ingest_edit)
        self.f2.addRow("第 4 節 吸入急救：", self.fa_inhale_edit)
        self.f2.addRow("第 4 節 眼睛接觸：", self.fa_eye_edit)
        self.f2.addRow("第 4 節 皮膚接觸：", self.fa_skin_edit)
        self.f2.addRow("第 4 節 最重要症狀：", self.fa_symptoms_edit)
        self.f2.addRow("第 4 節 對醫師提示：", self.fa_physician_edit)
        self.f2.addRow("第 5 節 適用滅火劑：", self.fire_media_edit)
        self.f2.addRow("第 5 節 特殊危害：", self.fire_hazards_edit)
        self.f2.addRow("第 5 節 滅火程序：", self.fire_proc_edit)
        self.tabs.addTab(_make_scroll_tab(self.f2), "4-5 急救與滅火")

        # Tab 3: Section 6-8 (Release, Handling/Storage, Exposure/PPE)
        self.f3 = QFormLayout()
        self.rel_cleanup_edit = QTextEdit()
        self.handling_edit = QTextEdit()
        self.storage_edit = QTextEdit()
        self.twa_edit = QLineEdit()
        self.stel_edit = QLineEdit()
        self.ppe_hands_edit = QLineEdit()
        self.ppe_resp_edit = QLineEdit()
        for te in (self.rel_cleanup_edit, self.handling_edit, self.storage_edit):
            te.setMaximumHeight(64)
        self.f3.addRow("第 6 節 清理方法：", self.rel_cleanup_edit)
        self.f3.addRow("第 7 節 安全處置：", self.handling_edit)
        self.f3.addRow("第 7 節 儲存方法：", self.storage_edit)
        self.f3.addRow("第 8 節 八小時 TWA：", self.twa_edit)
        self.f3.addRow("第 8 節 短時間 STEL：", self.stel_edit)
        self.f3.addRow("第 8 節 手部防護：", self.ppe_hands_edit)
        self.f3.addRow("第 8 節 呼吸防護：", self.ppe_resp_edit)
        self.tabs.addTab(_make_scroll_tab(self.f3), "6-8 洩漏/儲運/暴露")

        # Tab 4: Section 9-10 (Physical Properties & Stability/Reactivity)
        self.f4 = QFormLayout()
        self.phys_app_edit = QLineEdit()
        self.phys_odor_edit = QLineEdit()
        self.phys_mp_edit = QLineEdit()
        self.phys_bp_edit = QLineEdit()
        self.phys_ph_edit = QLineEdit()
        self.phys_density_edit = QLineEdit()
        self.phys_sol_edit = QLineEdit()
        self.materials_avoid_edit = QTextEdit()
        self.materials_avoid_edit.setMaximumHeight(58)
        self.f4.addRow("第 9 節 外觀狀態：", self.phys_app_edit)
        self.f4.addRow("第 9 節 氣味：", self.phys_odor_edit)
        self.f4.addRow("第 9 節 熔點：", self.phys_mp_edit)
        self.f4.addRow("第 9 節 沸點：", self.phys_bp_edit)
        self.f4.addRow("第 9 節 pH 值：", self.phys_ph_edit)
        self.f4.addRow("第 9 節 密度：", self.phys_density_edit)
        self.f4.addRow("第 9 節 溶解度：", self.phys_sol_edit)
        self.f4.addRow("第 10 節 應避免之物質：", self.materials_avoid_edit)
        self.tabs.addTab(_make_scroll_tab(self.f4), "9-10 物化與反應性")

        # Tab 5: Section 11-15 (Tox, Eco, Disposal, Transport, Regulations)
        self.f5 = QFormLayout()
        self.tox_ld50_edit = QLineEdit()
        self.tox_chronic_edit = QTextEdit()
        self.eco_tox_edit = QTextEdit()
        self.disposal_edit = QTextEdit()
        self.un_no_edit = QLineEdit()
        self.transport_cls_edit = QLineEdit()
        self.erg_edit = QLineEdit()
        for te in (self.tox_chronic_edit, self.eco_tox_edit, self.disposal_edit):
            te.setMaximumHeight(58)
        self.f5.addRow("第 11 節 LD50：", self.tox_ld50_edit)
        self.f5.addRow("第 11 節 慢毒性：", self.tox_chronic_edit)
        self.f5.addRow("第 12 節 生態毒性：", self.eco_tox_edit)
        self.f5.addRow("第 13 節 廢棄處置：", self.disposal_edit)
        self.f5.addRow("第 14 節 UN 編號：", self.un_no_edit)
        self.f5.addRow("第 14 節 運輸危害分類：", self.transport_cls_edit)
        self.f5.addRow("第 14 節 緊急應變原則：", self.erg_edit)
        self.tabs.addTab(_make_scroll_tab(self.f5), "11-15 毒理/生態/運送")

        # Tab 6: Live HTML Preview (with GHS pictograms, white background only for preview)
        self.preview_browser = QTextBrowser()
        self.preview_browser.setStyleSheet("QTextBrowser { background-color: #ffffff; color: #111827; }")
        self.tabs.addTab(self.preview_browser, "即時預覽 (含 GHS 圖示)")
        self.tabs.currentChanged.connect(self._on_preview_tab_selected)

        splitter.addWidget(self.tabs)
        splitter.setSizes([310, 680])
        layout.addWidget(splitter, 1)

        btn_row = QHBoxLayout()
        self.out_lang_lbl = QLabel("輸出語言：")
        btn_row.addWidget(self.out_lang_lbl)
        self.lang_combo = QComboBox()
        self.lang_combo.addItem("繁體中文 (zh-TW)", "zh-TW")
        self.lang_combo.addItem("English (en)", "en")
        idx_l = self.lang_combo.findData(self._ui_lang)
        if idx_l >= 0:
            self.lang_combo.setCurrentIndex(idx_l)
        self.lang_combo.currentIndexChanged.connect(self._on_export_lang_changed)

        self.save_btn = QPushButton("儲存 SDS 編輯")
        self.save_btn.clicked.connect(self._on_save_sds)
        self.export_sds_btn = QPushButton("匯出完整 16 大項 SDS PDF")
        self.export_sds_btn.setStyleSheet("background: #1e3a8a; color: #fff; font-weight: bold; padding: 6px;")
        self.export_sds_btn.clicked.connect(self._on_export_sds_pdf)
        self.export_lbl_btn = QPushButton("匯出瓶身 GHS 標籤 PDF")
        self.export_lbl_btn.clicked.connect(self._on_export_label_pdf)
        self.import_pdf_btn = QPushButton("歸檔並解析原廠 PDF")
        self.import_pdf_btn.clicked.connect(self._on_import_supplier_pdf)
        self.llm_btn = QPushButton("Ollama 中英翻譯")
        self.llm_btn.clicked.connect(self._on_llm_polish)
        self.consolidate_btn = QPushButton("Ollama 彙整多廠牌 SDS")
        self.consolidate_btn.setStyleSheet("background: #0f766e; color: #fff; font-weight: bold; padding: 6px;")
        self.consolidate_btn.clicked.connect(self._on_consolidate_vendor_sds)

        btn_row.addWidget(self.lang_combo)
        for b in (
            self.save_btn,
            self.export_sds_btn,
            self.export_lbl_btn,
            self.import_pdf_btn,
            self.llm_btn,
            self.consolidate_btn,
        ):
            btn_row.addWidget(b)
        layout.addLayout(btn_row)

        self.status_lbl = QLabel("提示：所有自動生成之 SDS 皆符合台灣 16 大項表格規範並標註「系統彙整內部參考版」。")
        self.status_lbl.setWordWrap(True)
        layout.addWidget(self.status_lbl)

        self.reload_chemicals()

    def reload_chemicals(self) -> None:
        prev_id = self.chem_combo.currentData()
        self.chem_combo.blockSignals(True)
        try:
            self.chem_combo.clear()
            with self.db.get_session() as session:
                repo = LCSSRepository(session)
                chems = repo.search_chemicals()
                self.saved_sds_table.setRowCount(len(chems))
                en = self._ui_lang == "en"
                for r, c in enumerate(chems):
                    disp_name = (c.name_en or c.name_zh) if en else (c.name_zh or c.name_en)
                    self.chem_combo.addItem(f"{disp_name} ({c.cas_number})", c.id)
                    docs = repo.list_sds_documents(c.id)
                    if en:
                        sds_status = "Saved" if c.sds_json else "Default Draft"
                        doc_str = f"{len(docs)} file(s)"
                    else:
                        sds_status = "已儲存" if c.sds_json else "預設草稿"
                        doc_str = f"{len(docs)} 份"
                    vals = [
                        disp_name,
                        c.cas_number,
                        f"{sds_status} ({c.data_source})",
                        doc_str,
                    ]
                    for col, v in enumerate(vals):
                        cell = QTableWidgetItem(v)
                        cell.setData(Qt.ItemDataRole.UserRole, c.id)
                        self.saved_sds_table.setItem(r, col, cell)
            if prev_id is not None:
                idx = self.chem_combo.findData(prev_id)
                if idx >= 0:
                    self.chem_combo.setCurrentIndex(idx)
        finally:
            self.chem_combo.blockSignals(False)
        self._on_chem_changed()

    def _on_saved_table_selected(self) -> None:
        row = self.saved_sds_table.currentRow()
        if row < 0:
            return
        cell = self.saved_sds_table.item(row, 0)
        chem_id = cell.data(Qt.ItemDataRole.UserRole) if cell else None
        if chem_id is not None:
            idx = self.chem_combo.findData(chem_id)
            if idx >= 0 and idx != self.chem_combo.currentIndex():
                self.chem_combo.setCurrentIndex(idx)

    def _refresh_archived_pdfs(self, chem_id: int) -> None:
        self.archived_pdf_list.clear()
        with self.db.get_session() as session:
            docs = LCSSRepository(session).list_sds_documents(chem_id)
        for d in docs:
            item = QListWidgetItem(f"{Path(d.file_path).name} ({d.uploaded_at.strftime('%Y-%m-%d')})")
            item.setData(Qt.ItemDataRole.UserRole, d.file_path)
            self.archived_pdf_list.addItem(item)

    def _on_open_archived_pdf(self, item: QListWidgetItem) -> None:
        fpath = item.data(Qt.ItemDataRole.UserRole)
        if fpath and Path(fpath).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(fpath).resolve())))

    def _on_chem_changed(self, _index: int = -1) -> None:
        chem_id = self.chem_combo.currentData()
        self._current_chem_id = chem_id
        if chem_id is None:
            self._current_payload = None
            self.active_chem_banner.setText(
                "Active Chemical: None selected (resolve & register in Chemical Registry first)"
                if self._ui_lang == "en"
                else "目前編輯：尚未選擇化學品（請先於「藥品庫存與入庫」解析並入庫）"
            )
            return
        with self.db.get_session() as session:
            chem = LCSSRepository(session).get_chemical_by_id(chem_id)
            if chem is None:
                return
            if chem.sds_json:
                payload = SDSPayload(**chem.sds_json).model_copy(
                    update={
                        "cas_number": chem.cas_number,
                        "name_zh": chem.name_zh,
                        "name_en": chem.name_en,
                        "formula": chem.formula or chem.sds_json.get("formula", ""),
                    }
                )
            else:
                payload = self.resolver._build_sds_payload(
                    cas=chem.cas_number,
                    name_zh=chem.name_zh,
                    name_en=chem.name_en,
                    formula=chem.formula,
                    mw=chem.molecular_weight,
                    smiles=chem.smiles,
                    inchikey=chem.inchikey,
                    pictograms=chem.ghs_pictograms,
                    signal_word=chem.signal_word,
                    h_codes=chem.h_codes,
                    p_codes=chem.p_codes,
                    data_source=chem.data_source,
                    reactive_groups=chem.reactive_groups,
                    language=self._ui_lang,
                )
        payload.emergency_phone = self.settings.emergency_phone
        self._populate_form(payload)
        self._refresh_archived_pdfs(chem_id)

    def _populate_form(self, payload: SDSPayload) -> None:
        self._current_payload = payload
        if self._ui_lang == "en":
            sig_map = {"危險": "Danger", "警告": "Warning", "無": "None"}
            sig_disp = sig_map.get(payload.signal_word or "無", payload.signal_word or "None")
            self.active_chem_banner.setText(
                f"Editing: {payload.name_en or payload.name_zh} ({payload.cas_number})"
                f" | Signal Word: {sig_disp}"
                f" | Source: {payload.data_source}"
            )
        else:
            self.active_chem_banner.setText(
                f"目前編輯：{payload.name_zh or payload.name_en} ({payload.cas_number})"
                f" ｜ 警示語：{payload.signal_word or '無'}"
                f" ｜ 來源：{payload.data_source}"
            )
        self.ghs_strip.set_pictograms(payload.ghs_pictograms)
        self._update_preview_html(payload)
        disp = self.sds_gen._prepare_english_sds(payload)[0] if self._ui_lang == "en" else payload
        self.epa_no_edit.setText(disp.epa_control_no)
        self.name_zh_edit.setText(payload.name_zh or "")
        self.name_en_edit.setText(payload.name_en or "")
        other_names_val = disp.other_names or ""
        if other_names_val in ("", "－", "-") and disp.synonyms not in ("", "－", "-"):
            other_names_val = disp.synonyms
        self.other_names_edit.setText(other_names_val)
        self.supplier_edit.setText(disp.supplier_info)
        self.recommended_use_edit.setText(disp.recommended_use)
        sig_idx = self.signal_word_combo.findData(payload.signal_word or "無")
        self.signal_word_combo.setCurrentIndex(sig_idx if sig_idx >= 0 else 2)
        self.ghs_pictograms_edit.setText(", ".join(payload.ghs_pictograms or []))
        disp_classes = list(disp.hazard_classifications or [])
        if not disp_classes and getattr(disp, "hazard_classification_zh", ""):
            if disp.hazard_classification_zh != "無":
                disp_classes = [disp.hazard_classification_zh]
        self.hazard_classes_edit.setPlainText(
            "\n".join(c for c in disp_classes if c and c != "無")
        )
        self.h_codes_edit.setText(", ".join(payload.h_codes or []))
        self.p_codes_edit.setText(", ".join(payload.p_codes or []))
        self.other_hazards_edit.setText(disp.other_hazards or "")
        self.synonyms_edit.setText(disp.synonyms)
        self.conc_pct_edit.setText(disp.concentration_pct)
        self.preparer_org_edit.setText(disp.preparer_org)
        self.preparer_name_edit.setText(disp.preparer_name)

        self.fa_ingest_edit.setPlainText(disp.first_aid_ingestion)
        self.fa_inhale_edit.setPlainText(disp.first_aid_inhalation)
        self.fa_eye_edit.setPlainText(disp.first_aid_eye)
        self.fa_skin_edit.setPlainText(disp.first_aid_skin)
        self.fa_symptoms_edit.setPlainText(disp.first_aid_symptoms)
        self.fa_physician_edit.setPlainText(disp.first_aid_physician_note)
        self.fire_media_edit.setText(disp.fire_extinguishing_media)
        self.fire_hazards_edit.setPlainText(disp.fire_special_hazards)
        self.fire_proc_edit.setPlainText(disp.fire_procedures)

        self.rel_cleanup_edit.setPlainText(disp.release_cleanup)
        self.handling_edit.setPlainText(disp.handling_notes)
        self.storage_edit.setPlainText(disp.storage_notes)
        self.twa_edit.setText(disp.twa)
        self.stel_edit.setText(disp.stel)
        self.ppe_hands_edit.setText(disp.ppe_hands)
        self.ppe_resp_edit.setText(disp.ppe_respiratory)

        self.phys_app_edit.setText(disp.phys_appearance)
        self.phys_odor_edit.setText(disp.phys_odor)
        self.phys_mp_edit.setText(disp.phys_melting_point)
        self.phys_bp_edit.setText(disp.phys_boiling_point)
        self.phys_ph_edit.setText(disp.phys_ph)
        self.phys_density_edit.setText(disp.phys_density)
        self.phys_sol_edit.setText(disp.phys_solubility)
        self.materials_avoid_edit.setPlainText(disp.materials_to_avoid)

        self.tox_ld50_edit.setText(disp.tox_ld50)
        self.tox_chronic_edit.setPlainText(disp.tox_chronic)
        self.eco_tox_edit.setPlainText(disp.eco_toxicity)
        self.disposal_edit.setPlainText(disp.disposal_methods)
        self.un_no_edit.setText(disp.un_number)
        self.transport_cls_edit.setText(disp.transport_hazard_class)
        self.erg_edit.setText(disp.erg_guide)

    def _collect_payload(self) -> Optional[SDSPayload]:
        if self._current_payload is None:
            return None
        signal_word = self.signal_word_combo.currentData() or "無"
        ghs_pictograms = list(
            dict.fromkeys(
                m.upper()
                for m in re.findall(r"GHS0[1-9]", self.ghs_pictograms_edit.text(), re.IGNORECASE)
            )
        )
        raw_classes = re.split(r"[\n;；]+", self.hazard_classes_edit.toPlainText())
        hazard_classifications = [c.strip() for c in raw_classes if c.strip() and c.strip() != "無"]
        hazard_classification_zh = "；".join(hazard_classifications) if hazard_classifications else "無"

        raw_h = re.split(r"[,;；\s]+", self.h_codes_edit.text().strip())
        h_codes = list(dict.fromkeys(c.strip().upper() for c in raw_h if c.strip()))
        h_statements_zh = self.resolver.translate_h_codes(h_codes) if h_codes else []

        raw_p = re.split(r"[,;；\s]+", self.p_codes_edit.text().strip())
        p_codes = list(dict.fromkeys(c.strip().upper() for c in raw_p if c.strip()))
        p_statements_zh = self.resolver.translate_p_codes(p_codes) if p_codes else []

        other_hazards = self.other_hazards_edit.text().strip() or "－"
        name_zh = self.name_zh_edit.text().strip()
        name_en = self.name_en_edit.text().strip()
        other_names_txt = self.other_names_edit.text().strip()
        synonyms_txt = self.synonyms_edit.text().strip()
        if other_names_txt in ("", "－", "-") and synonyms_txt not in ("", "－", "-"):
            other_names_txt = synonyms_txt
        elif synonyms_txt in ("", "－", "-") and other_names_txt not in ("", "－", "-"):
            synonyms_txt = other_names_txt
        return self._current_payload.model_copy(
            update={
                "epa_control_no": self.epa_no_edit.text().strip() or "－",
                "name_zh": name_zh,
                "name_en": name_en,
                "other_names": other_names_txt or "－",
                "supplier_info": self.supplier_edit.text().strip(),
                "recommended_use": self.recommended_use_edit.text().strip(),
                "signal_word": signal_word,
                "ghs_pictograms": ghs_pictograms,
                "hazard_classifications": hazard_classifications,
                "hazard_classification_zh": hazard_classification_zh,
                "h_codes": h_codes,
                "h_statements_zh": h_statements_zh,
                "p_codes": p_codes,
                "p_statements_zh": p_statements_zh,
                "other_hazards": other_hazards,
                "synonyms": synonyms_txt or "－",
                "concentration_pct": self.conc_pct_edit.text().strip() or "100%",
                "preparer_org": self.preparer_org_edit.text().strip(),
                "preparer_name": self.preparer_name_edit.text().strip(),
                "first_aid_ingestion": self.fa_ingest_edit.toPlainText().strip(),
                "first_aid_inhalation": self.fa_inhale_edit.toPlainText().strip(),
                "first_aid_eye": self.fa_eye_edit.toPlainText().strip(),
                "first_aid_skin": self.fa_skin_edit.toPlainText().strip(),
                "first_aid_symptoms": self.fa_symptoms_edit.toPlainText().strip(),
                "first_aid_physician_note": self.fa_physician_edit.toPlainText().strip(),
                "fire_extinguishing_media": self.fire_media_edit.text().strip(),
                "fire_special_hazards": self.fire_hazards_edit.toPlainText().strip(),
                "fire_procedures": self.fire_proc_edit.toPlainText().strip(),
                "release_cleanup": self.rel_cleanup_edit.toPlainText().strip(),
                "handling_notes": self.handling_edit.toPlainText().strip(),
                "storage_notes": self.storage_edit.toPlainText().strip(),
                "twa": self.twa_edit.text().strip() or "－",
                "stel": self.stel_edit.text().strip() or "－",
                "ppe_hands": self.ppe_hands_edit.text().strip(),
                "ppe_respiratory": self.ppe_resp_edit.text().strip(),
                "phys_appearance": self.phys_app_edit.text().strip() or "－",
                "phys_odor": self.phys_odor_edit.text().strip() or "－",
                "phys_melting_point": self.phys_mp_edit.text().strip() or "－",
                "phys_boiling_point": self.phys_bp_edit.text().strip() or "－",
                "phys_ph": self.phys_ph_edit.text().strip() or "－",
                "phys_density": self.phys_density_edit.text().strip() or "－",
                "phys_solubility": self.phys_sol_edit.text().strip() or "－",
                "materials_to_avoid": self.materials_avoid_edit.toPlainText().strip(),
                "tox_ld50": self.tox_ld50_edit.text().strip() or "－",
                "tox_chronic": self.tox_chronic_edit.toPlainText().strip() or "－",
                "eco_toxicity": self.eco_tox_edit.toPlainText().strip() or "－",
                "disposal_methods": self.disposal_edit.toPlainText().strip(),
                "un_number": self.un_no_edit.text().strip() or "－",
                "transport_hazard_class": self.transport_cls_edit.text().strip() or "－",
                "erg_guide": self.erg_edit.text().strip() or "－",
                "emergency_phone": self.settings.emergency_phone,
            }
        )

    def _on_export_lang_changed(self) -> None:
        if self._current_payload is not None:
            self._update_preview_html(self._current_payload)

    def _on_preview_tab_selected(self, idx: int) -> None:
        if idx == self.tabs.indexOf(self.preview_browser):
            payload = self._collect_payload()
            if payload is not None:
                self._update_preview_html(payload)

    def _update_preview_html(self, payload: SDSPayload) -> None:
        lang = self.lang_combo.currentData() if hasattr(self, "lang_combo") else "zh-TW"
        html = self.sds_gen.render_sds_html(payload, language=lang or "zh-TW")
        self.preview_browser.setHtml(html)

    def _persist_sds_payload(self, payload: SDSPayload) -> None:
        if self._current_chem_id is None:
            return
        with self.db.get_session() as session:
            repo = LCSSRepository(session)
            chem = repo.update_chemical_sds(self._current_chem_id, payload.model_dump(mode="json"))
            if chem is not None:
                chem.name_zh = payload.name_zh
                chem.name_en = payload.name_en
                chem.signal_word = payload.signal_word or "無"
                chem.ghs_pictograms = list(payload.ghs_pictograms or [])
                chem.h_codes = list(payload.h_codes or [])
                chem.p_codes = list(payload.p_codes or [])
                session.commit()

    def _on_save_sds(self) -> None:
        payload = self._collect_payload()
        if payload is None or self._current_chem_id is None:
            return
        self._current_payload = payload
        self.ghs_strip.set_pictograms(payload.ghs_pictograms)
        self._persist_sds_payload(payload)
        self._populate_form(payload)
        self.reload_chemicals()
        self.status_lbl.setText(
            "Saved 16-section SDS edits to local database."
            if self._ui_lang == "en"
            else "已儲存完整 16 節 SDS 修改至本地資料庫。"
        )

    def _on_export_sds_pdf(self) -> None:
        payload = self._collect_payload()
        if payload is None:
            return
        lang = self.lang_combo.currentData() or "zh-TW"
        exports_dir = Path(self.settings.exports_dir)
        exports_dir.mkdir(parents=True, exist_ok=True)
        default_path = exports_dir / f"SDS_{payload.cas_number}_{lang}.pdf"
        file_path, _ = QFileDialog.getSaveFileName(
            self, "匯出 SDS PDF", str(default_path), "PDF Files (*.pdf)"
        )
        if not file_path:
            return
        out = self.sds_gen.export_sds_pdf(payload, file_path, language=lang)
        self.status_lbl.setText(f"已匯出完整 16 大項 SDS PDF ({lang})：{out}")
        QMessageBox.information(self, "匯出成功", f"已儲存至：\n{out}")

    def _on_export_label_pdf(self) -> None:
        payload = self._collect_payload()
        if payload is None:
            return
        labels_dir = Path(self.settings.labels_dir)
        labels_dir.mkdir(parents=True, exist_ok=True)
        default_path = labels_dir / f"Label_{payload.cas_number}.pdf"
        file_path, _ = QFileDialog.getSaveFileName(
            self, "匯出瓶身標籤 PDF", str(default_path), "PDF Files (*.pdf)"
        )
        if not file_path:
            return
        req = LabelRequest(
            item_type=ItemType.COMMERCIAL,
            name_zh=payload.name_zh or payload.name_en,
            name_en=payload.name_en,
            cas_number=payload.cas_number,
            formula=payload.formula,
            molecular_weight=payload.molecular_weight,
            barcode=f"CAS-{payload.cas_number}",
            ghs_pictograms=payload.ghs_pictograms,
            signal_word=payload.signal_word,
            hazard_summary="; ".join(payload.h_codes[:4]),
        )
        out = self.sds_gen.export_label_pdf(req, file_path)
        self.status_lbl.setText(f"已匯出瓶身標籤 PDF：{out}")
        QMessageBox.information(self, "匯出成功", f"標籤已儲存至：\n{out}")

    def _on_import_supplier_pdf(self) -> None:
        if self._current_chem_id is None or self._current_payload is None:
            return
        src_path, _ = QFileDialog.getOpenFileName(self, "選擇原廠 SDS PDF", "", "PDF Files (*.pdf)")
        if not src_path:
            return
        sds_files_dir = Path(self.settings.sds_files_dir)
        sds_files_dir.mkdir(parents=True, exist_ok=True)
        dest = sds_files_dir / f"{self._current_payload.cas_number}_{Path(src_path).name}"
        shutil.copy2(src_path, dest)
        with self.db.get_session() as session:
            LCSSRepository(session).add_sds_document(self._current_chem_id, str(dest))
        text = self.pdf_parser.extract_text(dest, max_pages=6)
        self.status_lbl.setText(f"已歸檔原廠 PDF：{dest.name}（擷取 {len(text)} 字元）")

    def _on_llm_polish(self) -> None:
        payload = self._collect_payload()
        if payload is None:
            return
        if not self.llm_service.enabled:
            QMessageBox.information(self, "Ollama 未啟用", "請先於「系統設定」啟用 Local LLM（Ollama）。")
            return
        target_lang = self.lang_combo.currentData() or "zh-TW"
        self.status_lbl.setText(f"正在透過 Ollama ({self.llm_service.model}) 翻譯為 {target_lang}...")
        worker = AsyncWorker(self.llm_service.translate_sds_language, payload, target_lang)
        worker.signals.finished.connect(self._on_llm_done)
        worker.signals.error.connect(self._on_llm_error)
        self.thread_pool.start(worker)

    def _on_llm_done(self, updated: SDSPayload) -> None:
        self._populate_form(updated)
        if self._current_chem_id is not None:
            with self.db.get_session() as session:
                LCSSRepository(session).update_chemical_sds(
                    self._current_chem_id, updated.model_dump(mode="json")
                )
        if self.llm_service.last_error:
            self.status_lbl.setText(f"Ollama 翻譯部分失敗：{self.llm_service.last_error}")
            QMessageBox.warning(self, "Ollama 翻譯提醒", self.llm_service.last_error)
        else:
            self.status_lbl.setText("Ollama 雙語翻譯完成並已儲存（可立即匯出 PDF）。")

    def _on_llm_error(self, err: str) -> None:
        msg = err.splitlines()[0]
        self.status_lbl.setText(f"Ollama 翻譯發生錯誤：{msg}")
        QMessageBox.warning(self, "Ollama 翻譯失敗", msg)

    def _on_consolidate_vendor_sds(self) -> None:
        payload = self._collect_payload()
        if payload is None or self._current_chem_id is None:
            return
        if not self.llm_service.enabled:
            if self._ui_lang == "en":
                QMessageBox.information(self, "Ollama Disabled", "Please enable Local LLM (Ollama) in Settings first.")
            else:
                QMessageBox.information(self, "Ollama 未啟用", "請先於「系統設定」啟用 Local LLM（Ollama）。")
            return

        with self.db.get_session() as session:
            archived_docs = LCSSRepository(session).list_sds_documents(self._current_chem_id)

        pdf_paths: list[Path] = []
        existing_archived = [Path(d.file_path) for d in archived_docs if Path(d.file_path).exists()]
        use_archived = False
        if existing_archived:
            if self._ui_lang == "en":
                ans = QMessageBox.question(
                    self,
                    "Merge Vendor SDS PDFs",
                    f"Use {len(existing_archived)} archived supplier PDF(s) for consolidation?\n(Choose 'No' to select multiple PDF files)",
                )
            else:
                ans = QMessageBox.question(
                    self,
                    "彙整多廠牌 SDS",
                    f"目前已有 {len(existing_archived)} 份已歸檔原廠 PDF，是否直接彙整這些檔案？\n（選「否」可另行選取多份不同廠商 SDS PDF）",
                )
            if ans == QMessageBox.StandardButton.Yes:
                use_archived = True
                pdf_paths = existing_archived

        if not use_archived:
            title = "Select Multiple Vendor SDS PDFs" if self._ui_lang == "en" else "選取多間廠商的原廠 SDS PDF（可多選）"
            src_paths, _ = QFileDialog.getOpenFileNames(self, title, "", "PDF Files (*.pdf)")
            if not src_paths:
                return
            sds_files_dir = Path(self.settings.sds_files_dir)
            sds_files_dir.mkdir(parents=True, exist_ok=True)
            with self.db.get_session() as session:
                repo = LCSSRepository(session)
                for src in src_paths:
                    dest = sds_files_dir / f"{payload.cas_number}_{Path(src).name}"
                    if Path(src).resolve() != dest.resolve():
                        shutil.copy2(src, dest)
                    repo.add_sds_document(self._current_chem_id, str(dest))
                    pdf_paths.append(dest)
            self._refresh_archived_pdfs(self._current_chem_id)

        supplier_texts: list[tuple[str, str]] = []
        for p in pdf_paths:
            try:
                txt = self.pdf_parser.extract_text(p, max_pages=10)
                if txt:
                    supplier_texts.append((p.stem, txt))
            except Exception:
                continue

        if not supplier_texts:
            if self._ui_lang == "en":
                QMessageBox.warning(self, "No Text Extracted", "Could not extract text from the selected PDFs.")
            else:
                QMessageBox.warning(self, "無法擷取文字", "所選 PDF 無法擷取文字（可能為純掃描影像檔）。")
            return

        target_lang = self.lang_combo.currentData() or self._ui_lang
        self.consolidate_btn.setEnabled(False)
        self.status_lbl.setText(
            f"Consolidating {len(supplier_texts)} vendor SDS PDFs via Ollama ({self.llm_service.model})..."
            if self._ui_lang == "en"
            else f"正在透過 Ollama ({self.llm_service.model}) 彙整 {len(supplier_texts)} 份廠商 SDS PDF..."
        )
        worker = AsyncWorker(
            self.llm_service.consolidate_supplier_sds,
            payload,
            supplier_texts,
            target_lang,
        )
        worker.signals.finished.connect(self._on_consolidate_done)
        worker.signals.error.connect(self._on_consolidate_error)
        self.thread_pool.start(worker)

    def _on_consolidate_done(self, updated: SDSPayload) -> None:
        self.consolidate_btn.setEnabled(True)
        self._populate_form(updated)
        self._persist_sds_payload(updated)
        self.reload_chemicals()
        if self.llm_service.last_error:
            self.status_lbl.setText(f"Ollama 彙整失敗：{self.llm_service.last_error}")
            QMessageBox.warning(self, "Ollama", self.llm_service.last_error)
        else:
            self.status_lbl.setText(
                f"Consolidated vendor SDS saved ({updated.data_source})."
                if self._ui_lang == "en"
                else f"已完成多廠牌 SDS 彙整並儲存（{updated.data_source}）。"
            )

    def _on_consolidate_error(self, err: str) -> None:
        self.consolidate_btn.setEnabled(True)
        msg = err.splitlines()[0]
        self.status_lbl.setText(f"Ollama 彙整錯誤：{msg}")
        QMessageBox.warning(self, "Ollama", msg)

    def _on_enrich_online(self) -> None:
        if self._current_payload is None or self._current_chem_id is None:
            return
        cas = self._current_payload.cas_number
        self.status_lbl.setText(f"正在背景查詢 PubChem / 台灣 GHS 補全 {cas} 物化與危害資料...")
        worker = AsyncWorker(self.resolver.resolve_online, cas, None, self._ui_lang)
        worker.signals.finished.connect(self._on_enrich_done)
        self.thread_pool.start(worker)

    def _on_enrich_done(self, resolved) -> None:
        if resolved is None or resolved.sds_payload is None or self._current_chem_id is None:
            self.status_lbl.setText("線上查詢未取得額外資料，請檢查網路連線或手動編輯。")
            return
        with self.db.get_session() as session:
            LCSSRepository(session).upsert_chemical(resolved)
        resolved.sds_payload.emergency_phone = self.settings.emergency_phone
        self._populate_form(resolved.sds_payload)
        self.status_lbl.setText(f"已完成 {resolved.cas_number} 線上物化與危害資料補全並儲存！")

    def set_language(self, lang: str) -> None:
        self._ui_lang = "en" if lang == "en" else "zh-TW"
        en = self._ui_lang == "en"
        idx_l = self.lang_combo.findData(self._ui_lang)
        if idx_l >= 0:
            self.lang_combo.blockSignals(True)
            self.lang_combo.setCurrentIndex(idx_l)
            self.lang_combo.blockSignals(False)

        def _set_form_label(form: QFormLayout, field_widget: QWidget, text: str) -> None:
            lbl = form.labelForField(field_widget)
            if isinstance(lbl, QLabel):
                lbl.setText(text)

        if en:
            self.select_chem_lbl.setText("Chemical:")
            self.reload_btn.setText("Reload")
            self.enrich_btn.setText("Enrich Online")
            self.saved_box.setTitle("Saved SDS List")
            self.saved_sds_table.setHorizontalHeaderLabels(["Chemical", "CAS No.", "Status / Source", "Supplier PDF"])
            self.archived_lbl.setText("Archived Supplier SDS PDFs (double-click to open):")

            self.tabs.setTabText(0, "1-3 ID & Preparer")
            self.tabs.setTabText(1, "4-5 First Aid & Fire")
            self.tabs.setTabText(2, "6-8 Release & PPE")
            self.tabs.setTabText(3, "9-10 Phys & Reactivity")
            self.tabs.setTabText(4, "11-15 Tox / Eco / Transport")
            self.tabs.setTabText(5, "Live Preview (with GHS)")

            _set_form_label(self.f1, self.epa_no_edit, "EPA Control No.:")
            _set_form_label(self.f1, self.name_zh_edit, "Sec 1 Chemical Name (ZH):")
            _set_form_label(self.f1, self.name_en_edit, "Sec 1 Chemical Name (EN):")
            _set_form_label(self.f1, self.other_names_edit, "Sec 1 Other Names:")
            _set_form_label(self.f1, self.supplier_edit, "Sec 1 Supplier Name/Address:")
            _set_form_label(self.f1, self.recommended_use_edit, "Sec 1 Recommended Use:")
            _set_form_label(self.f1, self.signal_word_combo, "Sec 2 Signal Word:")
            _set_form_label(self.f1, self.ghs_pictograms_edit, "Sec 2 GHS Pictograms:")
            _set_form_label(self.f1, self.hazard_classes_edit, "Sec 2 GHS Classification (1/line):")
            _set_form_label(self.f1, self.h_codes_edit, "Sec 2 H-codes:")
            _set_form_label(self.f1, self.p_codes_edit, "Sec 2 P-codes:")
            _set_form_label(self.f1, self.other_hazards_edit, "Sec 2 Other Hazards:")
            self.signal_word_combo.setItemText(0, "Danger")
            self.signal_word_combo.setItemText(1, "Warning")
            self.signal_word_combo.setItemText(2, "None")
            self.ghs_pictograms_edit.setPlaceholderText("e.g. GHS05, GHS07")
            self.h_codes_edit.setPlaceholderText("e.g. H314, H318")
            self.p_codes_edit.setPlaceholderText("e.g. P280, P305+P351+P338")
            _set_form_label(self.f1, self.synonyms_edit, "Sec 3 Synonyms:")
            _set_form_label(self.f1, self.conc_pct_edit, "Sec 3 Concentration %:")
            _set_form_label(self.f1, self.preparer_org_edit, "Sec 16 Preparer Org:")
            _set_form_label(self.f1, self.preparer_name_edit, "Sec 16 Preparer Name:")

            _set_form_label(self.f2, self.fa_ingest_edit, "Sec 4 Ingestion:")
            _set_form_label(self.f2, self.fa_inhale_edit, "Sec 4 Inhalation:")
            _set_form_label(self.f2, self.fa_eye_edit, "Sec 4 Eye Contact:")
            _set_form_label(self.f2, self.fa_skin_edit, "Sec 4 Skin Contact:")
            _set_form_label(self.f2, self.fa_symptoms_edit, "Sec 4 Key Symptoms:")
            _set_form_label(self.f2, self.fa_physician_edit, "Sec 4 Notes to Physician:")
            _set_form_label(self.f2, self.fire_media_edit, "Sec 5 Extinguishing Media:")
            _set_form_label(self.f2, self.fire_hazards_edit, "Sec 5 Specific Hazards:")
            _set_form_label(self.f2, self.fire_proc_edit, "Sec 5 Fire-Fighting Proc:")

            _set_form_label(self.f3, self.rel_cleanup_edit, "Sec 6 Cleanup Methods:")
            _set_form_label(self.f3, self.handling_edit, "Sec 7 Safe Handling:")
            _set_form_label(self.f3, self.storage_edit, "Sec 7 Storage:")
            _set_form_label(self.f3, self.twa_edit, "Sec 8 8-hr TWA:")
            _set_form_label(self.f3, self.stel_edit, "Sec 8 Short-Term STEL:")
            _set_form_label(self.f3, self.ppe_hands_edit, "Sec 8 Hand Protection:")
            _set_form_label(self.f3, self.ppe_resp_edit, "Sec 8 Respiratory Protection:")

            _set_form_label(self.f4, self.phys_app_edit, "Sec 9 Appearance:")
            _set_form_label(self.f4, self.phys_odor_edit, "Sec 9 Odor:")
            _set_form_label(self.f4, self.phys_mp_edit, "Sec 9 Melting Point:")
            _set_form_label(self.f4, self.phys_bp_edit, "Sec 9 Boiling Point:")
            _set_form_label(self.f4, self.phys_ph_edit, "Sec 9 pH:")
            _set_form_label(self.f4, self.phys_density_edit, "Sec 9 Density:")
            _set_form_label(self.f4, self.phys_sol_edit, "Sec 9 Solubility:")
            _set_form_label(self.f4, self.materials_avoid_edit, "Sec 10 Incompatible Materials:")

            _set_form_label(self.f5, self.tox_ld50_edit, "Sec 11 LD50:")
            _set_form_label(self.f5, self.tox_chronic_edit, "Sec 11 Chronic Toxicity:")
            _set_form_label(self.f5, self.eco_tox_edit, "Sec 12 Ecotoxicity:")
            _set_form_label(self.f5, self.disposal_edit, "Sec 13 Disposal:")
            _set_form_label(self.f5, self.un_no_edit, "Sec 14 UN Number:")
            _set_form_label(self.f5, self.transport_cls_edit, "Sec 14 Transport Hazard Class:")
            _set_form_label(self.f5, self.erg_edit, "Sec 14 ERG Guide:")

            self.out_lang_lbl.setText("Export Lang:")
            self.save_btn.setText("Save SDS Edits")
            self.export_sds_btn.setText("Export 16-Section SDS PDF")
            self.export_lbl_btn.setText("Export GHS Label PDF")
            self.import_pdf_btn.setText("Archive & Parse Supplier PDF")
            self.llm_btn.setText("Ollama Translate")
            self.consolidate_btn.setText("Ollama Merge Vendor SDS")
            if "所有自動生成之 SDS" in self.status_lbl.text():
                self.status_lbl.setText("Note: Auto-generated SDS follows 16-section GHS format and is marked as an internal compiled reference.")
        else:
            self.select_chem_lbl.setText("選擇化學品：")
            self.reload_btn.setText("重新載入清單")
            self.enrich_btn.setText("線上補全物化/危害資料")
            self.saved_box.setTitle("已儲存 SDS 清單")
            self.saved_sds_table.setHorizontalHeaderLabels(["品名", "CAS No.", "狀態 / 來源", "原廠 PDF"])
            self.archived_lbl.setText("已歸檔原廠 SDS PDF（雙擊開啟）：")

            self.tabs.setTabText(0, "1-3 辨識與製表")
            self.tabs.setTabText(1, "4-5 急救與滅火")
            self.tabs.setTabText(2, "6-8 洩漏/儲運/暴露")
            self.tabs.setTabText(3, "9-10 物化與反應性")
            self.tabs.setTabText(4, "11-15 毒理/生態/運送")
            self.tabs.setTabText(5, "即時預覽 (含 GHS 圖示)")

            _set_form_label(self.f1, self.epa_no_edit, "列管編號：")
            _set_form_label(self.f1, self.name_zh_edit, "第 1 節 化學品中文名稱：")
            _set_form_label(self.f1, self.name_en_edit, "第 1 節 化學品英文名稱：")
            _set_form_label(self.f1, self.other_names_edit, "第 1 節 其他名稱：")
            _set_form_label(self.f1, self.supplier_edit, "第 1 節 供應商名稱/地址：")
            _set_form_label(self.f1, self.recommended_use_edit, "第 1 節 建議用途：")
            _set_form_label(self.f1, self.signal_word_combo, "第 2 節 警示語：")
            _set_form_label(self.f1, self.ghs_pictograms_edit, "第 2 節 GHS 危害圖示代碼：")
            _set_form_label(self.f1, self.hazard_classes_edit, "第 2 節 GHS 危害分類（每行一項）：")
            _set_form_label(self.f1, self.h_codes_edit, "第 2 節 危害防範代碼 (H-codes)：")
            _set_form_label(self.f1, self.p_codes_edit, "第 2 節 危害防範措施 (P-codes)：")
            _set_form_label(self.f1, self.other_hazards_edit, "第 2 節 其他危害：")
            self.signal_word_combo.setItemText(0, "危險 (Danger)")
            self.signal_word_combo.setItemText(1, "警告 (Warning)")
            self.signal_word_combo.setItemText(2, "無 (None)")
            self.ghs_pictograms_edit.setPlaceholderText("例如：GHS05, GHS07")
            self.h_codes_edit.setPlaceholderText("例如：H314, H318")
            self.p_codes_edit.setPlaceholderText("例如：P280, P305+P351+P338")
            _set_form_label(self.f1, self.synonyms_edit, "第 3 節 同義名稱：")
            _set_form_label(self.f1, self.conc_pct_edit, "第 3 節 成分百分比：")
            _set_form_label(self.f1, self.preparer_org_edit, "第 16 節 製表者單位：")
            _set_form_label(self.f1, self.preparer_name_edit, "第 16 節 製表人姓名：")

            _set_form_label(self.f2, self.fa_ingest_edit, "第 4 節 食入急救：")
            _set_form_label(self.f2, self.fa_inhale_edit, "第 4 節 吸入急救：")
            _set_form_label(self.f2, self.fa_eye_edit, "第 4 節 眼睛接觸：")
            _set_form_label(self.f2, self.fa_skin_edit, "第 4 節 皮膚接觸：")
            _set_form_label(self.f2, self.fa_symptoms_edit, "第 4 節 最重要症狀：")
            _set_form_label(self.f2, self.fa_physician_edit, "第 4 節 對醫師提示：")
            _set_form_label(self.f2, self.fire_media_edit, "第 5 節 適用滅火劑：")
            _set_form_label(self.f2, self.fire_hazards_edit, "第 5 節 特殊危害：")
            _set_form_label(self.f2, self.fire_proc_edit, "第 5 節 滅火程序：")

            _set_form_label(self.f3, self.rel_cleanup_edit, "第 6 節 清理方法：")
            _set_form_label(self.f3, self.handling_edit, "第 7 節 安全處置：")
            _set_form_label(self.f3, self.storage_edit, "第 7 節 儲存方法：")
            _set_form_label(self.f3, self.twa_edit, "第 8 節 八小時 TWA：")
            _set_form_label(self.f3, self.stel_edit, "第 8 節 短時間 STEL：")
            _set_form_label(self.f3, self.ppe_hands_edit, "第 8 節 手部防護：")
            _set_form_label(self.f3, self.ppe_resp_edit, "第 8 節 呼吸防護：")

            _set_form_label(self.f4, self.phys_app_edit, "第 9 節 外觀狀態：")
            _set_form_label(self.f4, self.phys_odor_edit, "第 9 節 氣味：")
            _set_form_label(self.f4, self.phys_mp_edit, "第 9 節 熔點：")
            _set_form_label(self.f4, self.phys_bp_edit, "第 9 節 沸點：")
            _set_form_label(self.f4, self.phys_ph_edit, "第 9 節 pH 值：")
            _set_form_label(self.f4, self.phys_density_edit, "第 9 節 密度：")
            _set_form_label(self.f4, self.phys_sol_edit, "第 9 節 溶解度：")
            _set_form_label(self.f4, self.materials_avoid_edit, "第 10 節 應避免之物質：")

            _set_form_label(self.f5, self.tox_ld50_edit, "第 11 節 LD50：")
            _set_form_label(self.f5, self.tox_chronic_edit, "第 11 節 慢毒性：")
            _set_form_label(self.f5, self.eco_tox_edit, "第 12 節 生態毒性：")
            _set_form_label(self.f5, self.disposal_edit, "第 13 節 廢棄處置：")
            _set_form_label(self.f5, self.un_no_edit, "第 14 節 UN 編號：")
            _set_form_label(self.f5, self.transport_cls_edit, "第 14 節 運輸危害分類：")
            _set_form_label(self.f5, self.erg_edit, "第 14 節 緊急應變原則：")

            self.out_lang_lbl.setText("輸出語言：")
            self.save_btn.setText("儲存 SDS 編輯")
            self.export_sds_btn.setText("匯出完整 16 大項 SDS PDF")
            self.export_lbl_btn.setText("匯出瓶身 GHS 標籤 PDF")
            self.import_pdf_btn.setText("歸檔並解析原廠 PDF")
            self.llm_btn.setText("Ollama 中英翻譯")
            self.consolidate_btn.setText("Ollama 彙整多廠牌 SDS")
            if "Auto-generated SDS" in self.status_lbl.text():
                self.status_lbl.setText("提示：所有自動生成之 SDS 皆符合台灣 16 大項表格規範並標註「系統彙整內部參考版」。")

        self.reload_chemicals()

"""Chemical safety registry & cabinet placement check view with manual editing and multi-column filters."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re
from typing import Callable, Optional

from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.config import AppSettings
from app.core.chem_resolver import ChemResolver, validate_cas_checksum
from app.core.compatibility import CompatibilityEngine
from app.core.sds_generator import SDSGenerator
from app.db.database import DatabaseManager
from app.db.repository import LCSSRepository
from app.schemas import CompatibilityLevel, ControlLevel, GroupSource, ItemStatus, ResolvedChemical
from app.ui.widgets.common import CompatibilityWarningDialog, GHSPictogramStrip, MoleculePreviewWidget
from app.ui.widgets.db_browser_dialog import DatabaseBrowserDialog
from app.ui.workers import AsyncWorker

GHS_CODES = [f"GHS0{i}" for i in range(1, 10)]


class InventoryView(QWidget):
    """Chemical master resolution / manual editing + cabinet placement compatibility safety check."""

    def __init__(
        self,
        db: DatabaseManager,
        resolver: ChemResolver,
        compat_engine: CompatibilityEngine,
        sds_gen: Optional[SDSGenerator] = None,
        settings: Optional[AppSettings] = None,
        on_data_changed: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self.resolver = resolver
        self.compat_engine = compat_engine
        self.sds_gen = sds_gen or SDSGenerator()
        self.settings = settings or AppSettings()
        self.on_data_changed = on_data_changed
        self.thread_pool = QThreadPool.globalInstance()
        self._current_resolved: Optional[ResolvedChemical] = None
        self._selected_item_id: Optional[int] = None
        self._ui_lang: str = self.settings.ui_language

        main_layout = QHBoxLayout(self)

        # Left: Registered chemicals & cabinet placement with multi-column filters
        left_panel = QVBoxLayout()
        filter_row = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("搜尋品名 / CAS...")
        self.search_input.textChanged.connect(self.refresh_table)

        self.filter_loc_combo = QComboBox()
        self.filter_loc_combo.currentIndexChanged.connect(self.refresh_table)

        self.filter_signal_combo = QComboBox()
        self.filter_signal_combo.addItem("全部警示語", "ALL")
        self.filter_signal_combo.addItem("危險", "危險")
        self.filter_signal_combo.addItem("警告", "警告")
        self.filter_signal_combo.addItem("無", "無")
        self.filter_signal_combo.currentIndexChanged.connect(self.refresh_table)

        self.filter_ctrl_combo = QComboBox()
        self.filter_ctrl_combo.addItem("全部管制等級", "ALL")
        for cl in ControlLevel:
            self.filter_ctrl_combo.addItem(cl.value, cl.value)
        self.filter_ctrl_combo.currentIndexChanged.connect(self.refresh_table)

        filter_row.addWidget(self.search_input, 2)
        filter_row.addWidget(self.filter_loc_combo, 2)
        filter_row.addWidget(self.filter_signal_combo, 1)
        filter_row.addWidget(self.filter_ctrl_combo, 1)
        left_panel.addLayout(filter_row)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["中文品名", "英文品名", "CAS No.", "警示語", "管制等級", "配置櫃位"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSortingEnabled(True)
        self.table.itemSelectionChanged.connect(self._on_table_row_selected)
        left_panel.addWidget(self.table)

        action_row = QHBoxLayout()
        self.remove_btn = QPushButton("從櫃位移除選取紀錄")
        self.remove_btn.clicked.connect(self._on_remove_placement)
        self.clear_form_btn = QPushButton("清空右側表單 (手動新增)")
        self.clear_form_btn.clicked.connect(self._clear_form)
        self.export_pdf_btn = QPushButton("匯出櫃位藥品清單 PDF")
        self.export_pdf_btn.setStyleSheet("background: #0f766e; color: #fff; font-weight: bold;")
        self.export_pdf_btn.clicked.connect(self._on_export_cabinet_pdf)
        self.db_browser_btn = QPushButton("資料庫瀏覽與編輯")
        self.db_browser_btn.clicked.connect(self._on_open_db_browser)
        action_row.addWidget(self.remove_btn)
        action_row.addWidget(self.clear_form_btn)
        action_row.addWidget(self.export_pdf_btn)
        action_row.addWidget(self.db_browser_btn)
        action_row.addStretch(1)
        left_panel.addLayout(action_row)
        main_layout.addLayout(left_panel, 3)

        # Right: Chemical resolution + editable manual fields + cabinet safety placement check
        self.right_box = QGroupBox("藥品解析／手動編輯與櫃位安全檢查")
        right_scroll = QScrollArea()
        right_scroll.setWidgetResizable(True)
        right_inner = QWidget()
        right_layout = QVBoxLayout(right_inner)

        cas_lookup_row = QHBoxLayout()
        self.name_lookup_input = QLineEdit()
        self.name_lookup_input.setPlaceholderText("輸入中/英文品名查詢 CAS No.（例：鹽酸、Ethanol）")
        self.name_lookup_input.returnPressed.connect(self._on_lookup_cas)
        self.name_lookup_btn = QPushButton("查詢 CAS")
        self.name_lookup_btn.clicked.connect(self._on_lookup_cas)
        cas_lookup_row.addWidget(self.name_lookup_input)
        cas_lookup_row.addWidget(self.name_lookup_btn)
        right_layout.addLayout(cas_lookup_row)

        self.cas_candidates_combo = QComboBox()
        self.cas_candidates_combo.setVisible(False)
        self.cas_candidates_combo.currentIndexChanged.connect(self._on_cas_candidate_selected)
        right_layout.addWidget(self.cas_candidates_combo)

        cas_row = QHBoxLayout()
        self.cas_input = QLineEdit()
        self.cas_input.setPlaceholderText("輸入 CAS（例：7647-01-0）或英文品名")
        self.resolve_btn = QPushButton("線上／離線解析")
        self.resolve_btn.clicked.connect(self._on_resolve)
        cas_row.addWidget(self.cas_input)
        cas_row.addWidget(self.resolve_btn)
        right_layout.addLayout(cas_row)

        self.resolved_lbl = QLabel("可直接手動輸入下方欄位，或輸入 CAS/品名自動解析帶入。")
        self.resolved_lbl.setWordWrap(True)
        right_layout.addWidget(self.resolved_lbl)

        self.edit_form = QFormLayout()
        self.edit_cas = QLineEdit()
        self.edit_name_zh = QLineEdit()
        self.edit_name_en = QLineEdit()
        self.edit_formula = QLineEdit()
        self.edit_smiles = QLineEdit()
        self.edit_smiles.editingFinished.connect(self._on_smiles_edited)
        self.edit_signal = QComboBox()
        self.edit_signal.addItem("無", "無")
        self.edit_signal.addItem("危險", "危險")
        self.edit_signal.addItem("警告", "警告")
        self.edit_control = QComboBox()
        for cl in ControlLevel:
            self.edit_control.addItem(cl.value, cl.value)
        self.location_combo = QComboBox()

        self.edit_form.addRow("CAS No.*：", self.edit_cas)
        self.edit_form.addRow("中文品名：", self.edit_name_zh)
        self.edit_form.addRow("英文品名：", self.edit_name_en)
        self.edit_form.addRow("分子式：", self.edit_formula)
        self.edit_form.addRow("SMILES：", self.edit_smiles)
        self.edit_form.addRow("警示語：", self.edit_signal)
        self.edit_form.addRow("管制等級：", self.edit_control)
        self.edit_form.addRow("目標存放櫃位：", self.location_combo)
        right_layout.addLayout(self.edit_form)

        self.ghs_check_lbl = QLabel("GHS 危害圖示勾選：")
        right_layout.addWidget(self.ghs_check_lbl)
        ghs_grid = QHBoxLayout()
        self.ghs_checks: dict[str, QCheckBox] = {}
        for code in GHS_CODES:
            chk = QCheckBox(code.replace("GHS", ""))
            chk.setToolTip(code)
            chk.toggled.connect(self._on_ghs_checks_changed)
            self.ghs_checks[code] = chk
            ghs_grid.addWidget(chk)
        right_layout.addLayout(ghs_grid)

        self.ghs_strip = GHSPictogramStrip()
        right_layout.addWidget(self.ghs_strip)

        self.mol_preview = MoleculePreviewWidget()
        right_layout.addWidget(self.mol_preview)

        btn_row = QHBoxLayout()
        self.save_master_btn = QPushButton("僅儲存藥品修改")
        self.save_master_btn.clicked.connect(self._on_save_chemical_only)
        self.checkin_btn = QPushButton("檢查相容性並登錄櫃位")
        self.checkin_btn.setStyleSheet("background: #1e3a8a; color: #fff; font-weight: bold; padding: 8px;")
        self.checkin_btn.clicked.connect(self._on_register_placement)
        btn_row.addWidget(self.save_master_btn)
        btn_row.addWidget(self.checkin_btn)
        right_layout.addLayout(btn_row)
        right_layout.addStretch(1)

        right_scroll.setWidget(right_inner)
        outer_right = QVBoxLayout(self.right_box)
        outer_right.addWidget(right_scroll)
        main_layout.addWidget(self.right_box, 2)

        self.reload_locations()
        self.refresh_table()

    def reload_locations(self) -> None:
        prev_target = self.location_combo.currentData()
        prev_filter = self.filter_loc_combo.currentData()

        self.location_combo.clear()
        self.filter_loc_combo.blockSignals(True)
        self.filter_loc_combo.clear()
        en = self._ui_lang == "en"
        self.filter_loc_combo.addItem("All Cabinets" if en else "全部櫃位", "ALL")
        self.filter_loc_combo.addItem("Unassigned" if en else "未指定櫃位", "UNASSIGNED")

        with self.db.get_session() as session:
            for loc in LCSSRepository(session).list_locations():
                label = f"{loc.display_name} [{loc.cabinet_type}]"
                self.location_combo.addItem(label, loc.id)
                self.filter_loc_combo.addItem(loc.display_name, loc.id)

        if prev_target is not None:
            idx = self.location_combo.findData(prev_target)
            if idx >= 0:
                self.location_combo.setCurrentIndex(idx)
        if prev_filter is not None:
            idx = self.filter_loc_combo.findData(prev_filter)
            if idx >= 0:
                self.filter_loc_combo.setCurrentIndex(idx)
        self.filter_loc_combo.blockSignals(False)

    def _filtered_inventory_items(self) -> list:
        query = self.search_input.text().strip()
        loc_filter = self.filter_loc_combo.currentData()
        sig_filter = self.filter_signal_combo.currentData()
        ctrl_filter = self.filter_ctrl_combo.currentData()

        with self.db.get_session() as session:
            items = LCSSRepository(session).list_inventory_items(
                search=query, status=ItemStatus.IN_STOCK.value
            )

        filtered = []
        for it in items:
            if loc_filter == "UNASSIGNED" and it.location_id is not None:
                continue
            if isinstance(loc_filter, int) and it.location_id != loc_filter:
                continue
            sig_val = (it.chemical.signal_word or "無") if it.chemical else "無"
            if sig_filter and sig_filter != "ALL" and sig_val != sig_filter:
                continue
            ctrl_val = it.chemical.control_level if it.chemical else "NORMAL"
            if ctrl_filter and ctrl_filter != "ALL" and ctrl_val != ctrl_filter:
                continue
            filtered.append(it)
        return filtered

    def refresh_table(self) -> None:
        filtered = self._filtered_inventory_items()

        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(filtered))
        en = self._ui_lang == "en"
        sig_map = {"危險": "Danger", "警告": "Warning", "無": "None"}
        for r, it in enumerate(filtered):
            name_zh = it.chemical.name_zh if it.chemical else ""
            name_en = it.chemical.name_en if it.chemical else ""
            cas = it.chemical.cas_number if it.chemical else ""
            raw_signal = (it.chemical.signal_word or "無") if it.chemical else "無"
            signal = sig_map.get(raw_signal, raw_signal) if en else raw_signal
            ctrl = it.chemical.control_level if it.chemical else "NORMAL"
            loc = it.location.display_name if it.location else ("Unassigned" if en else "未指定櫃位")
            for c, v in enumerate([name_zh, name_en, cas, signal, ctrl, loc]):
                cell = QTableWidgetItem(v)
                cell.setData(Qt.ItemDataRole.UserRole, it.id)
                cell.setData(Qt.ItemDataRole.UserRole + 1, it.chemical_id)
                self.table.setItem(r, c, cell)
        self.table.setSortingEnabled(True)

    def _clear_form(self) -> None:
        self._current_resolved = None
        self._selected_item_id = None
        self.table.clearSelection()
        self.edit_cas.clear()
        self.edit_name_zh.clear()
        self.edit_name_en.clear()
        self.edit_formula.clear()
        self.edit_smiles.clear()
        self.edit_signal.setCurrentIndex(0)
        self.edit_control.setCurrentText(ControlLevel.NORMAL.value)
        for chk in self.ghs_checks.values():
            chk.blockSignals(True)
            chk.setChecked(False)
            chk.blockSignals(False)
        self.ghs_strip.set_pictograms([])
        self.mol_preview.set_smiles("")
        self.resolved_lbl.setText(
            "Manual Add Mode: Enter CAS and chemical details."
            if self._ui_lang == "en"
            else "手動新增模式：請填寫 CAS 與藥品資訊。"
        )

    def _on_table_row_selected(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            return
        cell = self.table.item(row, 0)
        if not cell:
            return
        item_id = cell.data(Qt.ItemDataRole.UserRole)
        chem_id = cell.data(Qt.ItemDataRole.UserRole + 1)
        if not chem_id:
            return
        self._selected_item_id = item_id
        with self.db.get_session() as session:
            repo = LCSSRepository(session)
            chem = repo.get_chemical_by_id(chem_id)
            if chem is None:
                return
            item_obj = repo.get_item_by_id(item_id) if item_id is not None else None
            if item_obj is not None and item_obj.location_id is not None:
                idx_loc = self.location_combo.findData(item_obj.location_id)
                if idx_loc >= 0:
                    self.location_combo.setCurrentIndex(idx_loc)
            resolved = ResolvedChemical(
                cas_number=chem.cas_number,
                name_zh=chem.name_zh,
                name_en=chem.name_en,
                formula=chem.formula,
                molecular_weight=chem.molecular_weight,
                smiles=chem.smiles,
                inchikey=chem.inchikey,
                ghs_pictograms=chem.ghs_pictograms,
                signal_word=chem.signal_word,
                h_codes=chem.h_codes,
                p_codes=chem.p_codes,
                reactive_groups=chem.reactive_groups,
                group_source=GroupSource(chem.group_source),
                control_level=ControlLevel(chem.control_level),
                data_source=chem.data_source,
            )
        self._populate_editor(resolved)

    def _populate_editor(self, result: ResolvedChemical) -> None:
        self._current_resolved = result
        self.edit_cas.setText(result.cas_number)
        self.edit_name_zh.setText(result.name_zh)
        self.edit_name_en.setText(result.name_en)
        self.edit_formula.setText(result.formula)
        self.edit_smiles.setText(result.smiles)
        idx_sig = self.edit_signal.findData(result.signal_word or "無")
        if idx_sig >= 0:
            self.edit_signal.setCurrentIndex(idx_sig)
        idx_ctrl = self.edit_control.findData(result.control_level.value)
        if idx_ctrl >= 0:
            self.edit_control.setCurrentIndex(idx_ctrl)
        for code, chk in self.ghs_checks.items():
            chk.blockSignals(True)
            chk.setChecked(code in result.ghs_pictograms)
            chk.blockSignals(False)
        self.ghs_strip.set_pictograms(result.ghs_pictograms)
        self.mol_preview.set_smiles(result.smiles)
        self.resolved_lbl.setText(
            f"已載入：<b>{result.name_zh or result.name_en}</b> ({result.cas_number}) ｜ 來源：{result.data_source}"
        )

    def _on_smiles_edited(self) -> None:
        self.mol_preview.set_smiles(self.edit_smiles.text())

    def _on_ghs_checks_changed(self) -> None:
        selected = [code for code, chk in self.ghs_checks.items() if chk.isChecked()]
        self.ghs_strip.set_pictograms(selected)

    def _collect_edited_chemical(self) -> Optional[ResolvedChemical]:
        cas = self.edit_cas.text().strip()
        if not cas:
            QMessageBox.warning(self, "欄位缺漏", "請輸入 CAS No.。")
            return None
        name_zh = self.edit_name_zh.text().strip()
        name_en = self.edit_name_en.text().strip()
        if not name_zh and not name_en:
            QMessageBox.warning(self, "欄位缺漏", "請至少輸入中文或英文品名。")
            return None
        signal = self.edit_signal.currentData() or "無"
        picts = [code for code, chk in self.ghs_checks.items() if chk.isChecked()]
        ctrl = ControlLevel(self.edit_control.currentData() or ControlLevel.NORMAL.value)
        smiles = self.edit_smiles.text().strip()

        base = self._current_resolved
        groups, grp_src, _ = self.compat_engine.classify_reactive_groups(
            cas, smiles, base.reactive_groups if base else None
        )
        return ResolvedChemical(
            cas_number=cas,
            name_zh=name_zh,
            name_en=name_en,
            formula=self.edit_formula.text().strip(),
            molecular_weight=base.molecular_weight if base else None,
            smiles=smiles,
            inchikey=base.inchikey if base else "",
            ghs_pictograms=picts,
            signal_word=None if signal == "無" else signal,
            h_codes=base.h_codes if base else [],
            p_codes=base.p_codes if base else [],
            reactive_groups=groups,
            group_source=grp_src,
            control_level=ctrl,
            sds_payload=base.sds_payload if base else None,
            data_source=base.data_source if base else "MANUAL_INPUT",
        )

    def _on_lookup_cas(self) -> None:
        q = self.name_lookup_input.text().strip()
        if not q:
            return
        self.name_lookup_btn.setEnabled(False)
        self.resolved_lbl.setText(f"正在依品名「{q}」查詢 CAS No....")
        worker = AsyncWorker(self.resolver.lookup_cas_by_name, q)
        worker.signals.finished.connect(self._on_lookup_cas_done)
        worker.signals.error.connect(self._on_lookup_cas_error)
        self.thread_pool.start(worker)

    def _on_lookup_cas_done(self, matches: list[dict[str, str]]) -> None:
        self.name_lookup_btn.setEnabled(True)
        self.cas_candidates_combo.blockSignals(True)
        self.cas_candidates_combo.clear()
        if not matches:
            self.cas_candidates_combo.setVisible(False)
            self.cas_candidates_combo.blockSignals(False)
            self.resolved_lbl.setText("查無對應之 CAS No.，請嘗試英文學名或直接手動輸入。")
            return
        for m in matches:
            name_disp = m["name_zh"] or m["name_en"]
            self.cas_candidates_combo.addItem(
                f"{m['cas_number']} — {name_disp} [{m['source']}]", m["cas_number"]
            )
        self.cas_candidates_combo.setVisible(len(matches) > 1)
        self.cas_candidates_combo.blockSignals(False)
        first_cas = matches[0]["cas_number"]
        self.cas_input.setText(first_cas)
        self.edit_cas.setText(first_cas)
        self.resolved_lbl.setText(f"找到 {len(matches)} 筆符合品名，已帶入 CAS：{first_cas}（可按「線上／離線解析」載入完整資料）")

    def _on_lookup_cas_error(self, err: str) -> None:
        self.name_lookup_btn.setEnabled(True)
        self.resolved_lbl.setText(f"查詢 CAS 失敗：{err.splitlines()[0]}")

    def _on_cas_candidate_selected(self) -> None:
        cas = self.cas_candidates_combo.currentData()
        if cas:
            self.cas_input.setText(cas)
            self.edit_cas.setText(cas)

    def _on_resolve(self) -> None:
        q = self.cas_input.text().strip()
        if not q:
            return
        self.resolve_btn.setEnabled(False)
        self.resolved_lbl.setText("正在背景查詢藥品安全資料...")

        def _task() -> Optional[ResolvedChemical]:
            with self.db.get_session() as session:
                repo = LCSSRepository(session)
                if validate_cas_checksum(q):
                    cached = repo.get_chemical_by_cas(q)
                    if cached:
                        return ResolvedChemical(
                            cas_number=cached.cas_number,
                            name_zh=cached.name_zh,
                            name_en=cached.name_en,
                            formula=cached.formula,
                            molecular_weight=cached.molecular_weight,
                            smiles=cached.smiles,
                            ghs_pictograms=cached.ghs_pictograms,
                            signal_word=cached.signal_word,
                            h_codes=cached.h_codes,
                            p_codes=cached.p_codes,
                            reactive_groups=cached.reactive_groups,
                            control_level=ControlLevel(cached.control_level),
                            data_source="LOCAL_SQLITE_CACHE",
                        )
            return self.resolver.resolve_online(q, language=self._ui_lang)

        worker = AsyncWorker(_task)
        worker.signals.finished.connect(self._on_resolved_done)
        worker.signals.error.connect(self._on_resolved_error)
        self.thread_pool.start(worker)

    def _on_resolved_done(self, result: Optional[ResolvedChemical]) -> None:
        self.resolve_btn.setEnabled(True)
        if result is None:
            self.resolved_lbl.setText("查無此藥品資料，您可直接在下方手動輸入建檔。")
            return
        self._populate_editor(result)

    def _on_resolved_error(self, err: str) -> None:
        self.resolve_btn.setEnabled(True)
        self.resolved_lbl.setText(f"解析發生錯誤：{err.splitlines()[0]}")

    def _on_save_chemical_only(self) -> None:
        edited = self._collect_edited_chemical()
        if edited is None:
            return
        with self.db.get_session() as session:
            LCSSRepository(session).upsert_chemical(edited, overwrite_empty=True)
        self.refresh_table()
        if self._ui_lang == "en":
            QMessageBox.information(self, "Saved", f"Saved changes for {edited.name_en or edited.name_zh} ({edited.cas_number}).")
        else:
            QMessageBox.information(self, "儲存成功", f"已儲存 {edited.name_zh or edited.name_en} ({edited.cas_number})。")

    def _on_register_placement(self) -> None:
        edited = self._collect_edited_chemical()
        if edited is None:
            return
        loc_id = self.location_combo.currentData()
        override_reason = ""

        with self.db.get_session() as session:
            repo = LCSSRepository(session)
            chem = repo.upsert_chemical(edited, overwrite_empty=True)

            if loc_id is not None:
                loc = repo.get_location(loc_id)
                is_staging = bool(loc and loc.cabinet_name == "未分類")
                if not is_staging:
                    existing_items = repo.get_items_in_location(loc_id)
                    new_dict = {
                        "cas_number": chem.cas_number,
                        "name_zh": chem.name_zh,
                        "name_en": chem.name_en,
                        "smiles": chem.smiles,
                        "reactive_groups": chem.reactive_groups,
                        "ghs_pictograms": chem.ghs_pictograms,
                        "h_codes": chem.h_codes,
                        "sds_json": chem.sds_json,
                    }
                    issues = []
                    for ex in existing_items:
                        if ex.chemical and ex.chemical_id != chem.id:
                            ex_dict = {
                                "cas_number": ex.chemical.cas_number,
                                "name_zh": ex.chemical.name_zh,
                                "name_en": ex.chemical.name_en,
                                "smiles": ex.chemical.smiles,
                                "reactive_groups": ex.chemical.reactive_groups,
                                "ghs_pictograms": ex.chemical.ghs_pictograms,
                                "h_codes": ex.chemical.h_codes,
                                "sds_json": ex.chemical.sds_json,
                            }
                            issue = self.compat_engine.check_pair(new_dict, ex_dict)
                            if issue.level in (CompatibilityLevel.INCOMPATIBLE, CompatibilityLevel.CAUTION):
                                issues.append(issue)

                    cab_warn = ""
                    if loc:
                        groups, _, _ = self.compat_engine.classify_reactive_groups(
                            chem.cas_number, chem.smiles, chem.reactive_groups
                        )
                        cab_res = self.compat_engine.check_cabinet_suitability(
                            chem.ghs_pictograms, groups, loc.cabinet_type
                        )
                        if not cab_res.compatible:
                            cab_warn = cab_res.message_zh

                    if issues or cab_warn:
                        dlg = CompatibilityWarningDialog(issues, cabinet_warning=cab_warn, parent=self)
                        if dlg.exec() != CompatibilityWarningDialog.DialogCode.Accepted:
                            return
                        override_reason = dlg.override_reason

            updated_existing = False
            if self._selected_item_id is not None:
                sel_item = repo.get_item_by_id(self._selected_item_id)
                if sel_item is not None and sel_item.chemical_id == chem.id:
                    repo.update_item_location(
                        item_id=self._selected_item_id,
                        location_id=loc_id,
                        override_reason=override_reason,
                    )
                    updated_existing = True
            if not updated_existing:
                item = repo.check_in_item(
                    chemical_id=chem.id,
                    location_id=loc_id,
                    capacity=1.0,
                    unit="項",
                    override_warning_reason=override_reason,
                )
                self._selected_item_id = item.id

        self.refresh_table()
        if self._ui_lang == "en":
            QMessageBox.information(self, "Registered", "Compatibility check passed and placement saved.")
        else:
            QMessageBox.information(self, "登錄成功", "已完成相容性安全檢查並登錄藥品櫃位。")

    def _on_export_cabinet_pdf(self) -> None:
        filtered = self._filtered_inventory_items()
        en = self._ui_lang == "en"
        loc_filter = self.filter_loc_combo.currentData()
        if isinstance(loc_filter, int):
            with self.db.get_session() as session:
                loc_obj = LCSSRepository(session).get_location(loc_filter)
            cab_title = loc_obj.cabinet_name if loc_obj else self.filter_loc_combo.currentText()
        elif loc_filter == "UNASSIGNED":
            cab_title = "Unassigned"
        else:
            cab_title = "All Cabinets"

        sig_map = {"危險": "Danger", "警告": "Warning", "無": "None"}
        rows: list[dict[str, str]] = []
        for it in filtered:
            raw_sig = (it.chemical.signal_word or "無") if it.chemical else "無"
            rows.append(
                {
                    "name_zh": it.chemical.name_zh if it.chemical else "",
                    "name_en": it.chemical.name_en if it.chemical else "",
                    "cas": it.chemical.cas_number if it.chemical else "",
                    "signal": sig_map.get(raw_sig, raw_sig),
                    "control": it.chemical.control_level if it.chemical else "NORMAL",
                    "ghs": ", ".join(it.chemical.ghs_pictograms) if (it.chemical and it.chemical.ghs_pictograms) else "-",
                    "location": it.location.display_name if it.location else "Unassigned",
                }
            )

        exports_dir = Path(self.settings.exports_dir)
        exports_dir.mkdir(parents=True, exist_ok=True)
        safe_cab = re.sub(r'[\\/:*?"<>|\s]+', "_", cab_title).strip("_") or "cabinet"
        default_name = f"Cabinet_List_{safe_cab}_{datetime.now().strftime('%Y%m%d')}.pdf"
        dlg_title = "Export Cabinet Chemical List PDF" if en else "匯出櫃位藥品清單 PDF"
        file_path, _ = QFileDialog.getSaveFileName(
            self, dlg_title, str(exports_dir / default_name), "PDF Files (*.pdf)"
        )
        if not file_path:
            return
        out = self.sds_gen.export_cabinet_list_pdf(
            cabinet_title=cab_title,
            items=rows,
            output_path=file_path,
            lab_name=self.settings.lab_name,
            language="en" if en else "zh-TW",
        )
        if en:
            QMessageBox.information(self, "Exported", f"Cabinet chemical list PDF saved to:\n{out}")
        else:
            QMessageBox.information(self, "匯出成功", f"已匯出櫃位藥品清單 PDF 至：\n{out}")

    def _on_open_db_browser(self) -> None:
        def _changed() -> None:
            self.refresh_table()
            if self.on_data_changed:
                self.on_data_changed()

        dlg = DatabaseBrowserDialog(
            self.db,
            self.compat_engine,
            ui_language=self._ui_lang,
            on_data_changed=_changed,
            parent=self,
        )
        dlg.exec()

    def _on_remove_placement(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            return
        cell = self.table.item(row, 0)
        item_id = cell.data(Qt.ItemDataRole.UserRole) if cell else None
        if item_id is None:
            return
        with self.db.get_session() as session:
            LCSSRepository(session).dispose_item(item_id)
        self.refresh_table()

    def set_language(self, lang: str) -> None:
        self._ui_lang = "en" if lang == "en" else "zh-TW"
        en = self._ui_lang == "en"

        def _set_form_label(form: QFormLayout, field_widget: QWidget, text: str) -> None:
            lbl = form.labelForField(field_widget)
            if isinstance(lbl, QLabel):
                lbl.setText(text)

        if en:
            self.search_input.setPlaceholderText("Search name / CAS...")
            self.filter_signal_combo.setItemText(0, "All Signal Words")
            self.filter_signal_combo.setItemText(1, "Danger")
            self.filter_signal_combo.setItemText(2, "Warning")
            self.filter_signal_combo.setItemText(3, "None")
            self.filter_ctrl_combo.setItemText(0, "All Control Levels")
            self.table.setHorizontalHeaderLabels(
                ["Name (ZH)", "Name (EN)", "CAS No.", "Signal Word", "Control Level", "Cabinet"]
            )
            self.remove_btn.setText("Remove Placement")
            self.clear_form_btn.setText("Clear Form (Manual Add)")
            self.export_pdf_btn.setText("Export Cabinet List PDF")
            self.db_browser_btn.setText("Database Browser")
            self.right_box.setTitle("Chemical Resolver / Manual Edit & Safety Check")
            self.name_lookup_input.setPlaceholderText("Lookup CAS No. by Chinese/English name...")
            self.name_lookup_btn.setText("Lookup CAS")
            self.cas_input.setPlaceholderText("Enter CAS (e.g. 7647-01-0) or English name")
            self.resolve_btn.setText("Resolve")
            if "可直接手動輸入" in self.resolved_lbl.text() or "手動新增模式" in self.resolved_lbl.text():
                self.resolved_lbl.setText("Fill in fields below manually, or resolve by CAS/name.")
            _set_form_label(self.edit_form, self.edit_cas, "CAS No.*:")
            _set_form_label(self.edit_form, self.edit_name_zh, "Name (ZH):")
            _set_form_label(self.edit_form, self.edit_name_en, "Name (EN):")
            _set_form_label(self.edit_form, self.edit_formula, "Formula:")
            _set_form_label(self.edit_form, self.edit_smiles, "SMILES:")
            _set_form_label(self.edit_form, self.edit_signal, "Signal Word:")
            _set_form_label(self.edit_form, self.edit_control, "Control Level:")
            _set_form_label(self.edit_form, self.location_combo, "Target Cabinet:")
            self.edit_signal.setItemText(0, "None")
            self.edit_signal.setItemText(1, "Danger")
            self.edit_signal.setItemText(2, "Warning")
            self.ghs_check_lbl.setText("GHS Pictograms:")
            self.save_master_btn.setText("Save Chemical Only")
            self.checkin_btn.setText("Check Compatibility & Register")
        else:
            self.search_input.setPlaceholderText("搜尋品名 / CAS...")
            self.filter_signal_combo.setItemText(0, "全部警示語")
            self.filter_signal_combo.setItemText(1, "危險")
            self.filter_signal_combo.setItemText(2, "警告")
            self.filter_signal_combo.setItemText(3, "無")
            self.filter_ctrl_combo.setItemText(0, "全部管制等級")
            self.table.setHorizontalHeaderLabels(
                ["中文品名", "英文品名", "CAS No.", "警示語", "管制等級", "配置櫃位"]
            )
            self.remove_btn.setText("從櫃位移除選取紀錄")
            self.clear_form_btn.setText("清空右側表單 (手動新增)")
            self.export_pdf_btn.setText("匯出櫃位藥品清單 PDF")
            self.db_browser_btn.setText("資料庫瀏覽與編輯")
            self.right_box.setTitle("藥品解析／手動編輯與櫃位安全檢查")
            self.name_lookup_input.setPlaceholderText("輸入中/英文品名查詢 CAS No.（例：鹽酸、Ethanol）")
            self.name_lookup_btn.setText("查詢 CAS")
            self.cas_input.setPlaceholderText("輸入 CAS（例：7647-01-0）或英文品名")
            self.resolve_btn.setText("線上／離線解析")
            if "Fill in fields" in self.resolved_lbl.text():
                self.resolved_lbl.setText("可直接手動輸入下方欄位，或輸入 CAS/品名自動解析帶入。")
            _set_form_label(self.edit_form, self.edit_cas, "CAS No.*：")
            _set_form_label(self.edit_form, self.edit_name_zh, "中文品名：")
            _set_form_label(self.edit_form, self.edit_name_en, "英文品名：")
            _set_form_label(self.edit_form, self.edit_formula, "分子式：")
            _set_form_label(self.edit_form, self.edit_smiles, "SMILES：")
            _set_form_label(self.edit_form, self.edit_signal, "警示語：")
            _set_form_label(self.edit_form, self.edit_control, "管制等級：")
            _set_form_label(self.edit_form, self.location_combo, "目標存放櫃位：")
            self.edit_signal.setItemText(0, "無")
            self.edit_signal.setItemText(1, "危險")
            self.edit_signal.setItemText(2, "警告")
            self.ghs_check_lbl.setText("GHS 危害圖示勾選：")
            self.save_master_btn.setText("僅儲存藥品修改")
            self.checkin_btn.setText("檢查相容性並登錄櫃位")

        self.reload_locations()
        self.refresh_table()

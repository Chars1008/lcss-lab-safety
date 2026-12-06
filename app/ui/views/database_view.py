"""Chemical Database browser and editor view for Chemical master records and Inventory items."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re
from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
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
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.config import AppSettings
from app.core.compatibility import CompatibilityEngine
from app.core.sds_generator import SDSGenerator
from app.db.database import DatabaseManager
from app.db.repository import LCSSRepository
from app.schemas import CabinetType, ControlLevel, ItemStatus


class DatabaseView(QWidget):
    """Embedded sidebar view to browse, edit, and permanently delete Chemical & Inventory records."""

    def __init__(
        self,
        db: DatabaseManager,
        compat_engine: CompatibilityEngine,
        ui_language: str = "zh-TW",
        sds_gen: Optional[SDSGenerator] = None,
        settings: Optional[AppSettings] = None,
        on_data_changed: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self.compat_engine = compat_engine
        self._ui_lang = "en" if ui_language == "en" else "zh-TW"
        self.sds_gen = sds_gen or SDSGenerator()
        self.settings = settings or AppSettings()
        self.on_data_changed = on_data_changed
        self._selected_chem_id: Optional[int] = None
        self._selected_loc_id: Optional[int] = None

        root = QVBoxLayout(self)
        self.title_lbl = QLabel("化學品資料庫")
        self.title_lbl.setStyleSheet("font-size: 13pt; font-weight: bold;")
        root.addWidget(self.title_lbl)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        # ------------------------------------------------------------------
        # Tab 1: Chemical Master Records
        # ------------------------------------------------------------------
        chem_tab = QWidget()
        chem_layout = QVBoxLayout(chem_tab)

        chem_filter_row = QHBoxLayout()
        self.chem_search = QLineEdit()
        self.chem_search.textChanged.connect(self.reload_chemicals)
        self.orphan_only_chk = QCheckBox()
        self.orphan_only_chk.toggled.connect(self.reload_chemicals)
        chem_filter_row.addWidget(self.chem_search, 1)
        chem_filter_row.addWidget(self.orphan_only_chk)
        chem_layout.addLayout(chem_filter_row)

        self.chem_table = QTableWidget(0, 10)
        self.chem_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.chem_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.chem_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.chem_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.chem_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.chem_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.chem_table.itemSelectionChanged.connect(self._on_chem_selected)
        chem_layout.addWidget(self.chem_table, 2)

        self.edit_box = QGroupBox()
        self.edit_form = QFormLayout(self.edit_box)
        self.edit_cas = QLineEdit()
        self.edit_name_zh = QLineEdit()
        self.edit_name_en = QLineEdit()
        self.edit_formula = QLineEdit()
        self.edit_smiles = QLineEdit()
        self.edit_signal = QComboBox()
        self.edit_signal.addItem("無", None)
        self.edit_signal.addItem("危險", "危險")
        self.edit_signal.addItem("警告", "警告")
        self.edit_control = QComboBox()
        for cl in ControlLevel:
            self.edit_control.addItem(cl.value, cl.value)

        self.lbl_formula = QLabel("分子式：")
        self.lbl_signal = QLabel("警示語：")
        self.lbl_control = QLabel("管制：")
        row_a = QHBoxLayout()
        row_a.addWidget(self.edit_cas, 1)
        row_a.addWidget(self.lbl_formula)
        row_a.addWidget(self.edit_formula, 1)
        row_a.addWidget(self.lbl_signal)
        row_a.addWidget(self.edit_signal)
        row_a.addWidget(self.lbl_control)
        row_a.addWidget(self.edit_control)

        self.edit_form.addRow("CAS No.*:", row_a)
        self.edit_form.addRow("中文品名：", self.edit_name_zh)
        self.edit_form.addRow("英文品名：", self.edit_name_en)
        self.edit_form.addRow("SMILES：", self.edit_smiles)
        chem_layout.addWidget(self.edit_box)

        chem_btn_row = QHBoxLayout()
        self.save_chem_btn = QPushButton()
        self.save_chem_btn.setStyleSheet("background: #1e3a8a; color: #fff; font-weight: bold; padding: 6px 12px;")
        self.save_chem_btn.clicked.connect(self._on_save_chemical)

        self.del_chem_btn = QPushButton()
        self.del_chem_btn.setStyleSheet("background: #b91c1c; color: #fff; font-weight: bold; padding: 6px 12px;")
        self.del_chem_btn.clicked.connect(self._on_delete_chemicals)

        self.purge_orphan_btn = QPushButton()
        self.purge_orphan_btn.clicked.connect(self._on_purge_orphans)

        chem_btn_row.addWidget(self.save_chem_btn)
        chem_btn_row.addWidget(self.del_chem_btn)
        chem_btn_row.addWidget(self.purge_orphan_btn)
        chem_btn_row.addStretch(1)
        chem_layout.addLayout(chem_btn_row)

        self.tabs.addTab(chem_tab, "化學品主檔 (Chemicals)")

        # ------------------------------------------------------------------
        # Tab 2: Inventory Items (including DISPOSED history)
        # ------------------------------------------------------------------
        item_tab = QWidget()
        item_layout = QVBoxLayout(item_tab)

        item_filter_row = QHBoxLayout()
        self.item_search = QLineEdit()
        self.item_search.textChanged.connect(self.reload_items)
        self.item_status_combo = QComboBox()
        self.item_status_combo.addItem("全部狀態", None)
        self.item_status_combo.addItem(ItemStatus.IN_STOCK.value, ItemStatus.IN_STOCK.value)
        self.item_status_combo.addItem(ItemStatus.DISPOSED.value, ItemStatus.DISPOSED.value)
        self.item_status_combo.currentIndexChanged.connect(self.reload_items)
        item_filter_row.addWidget(self.item_search, 1)
        item_filter_row.addWidget(self.item_status_combo)
        item_layout.addLayout(item_filter_row)

        self.item_table = QTableWidget(0, 7)
        self.item_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.item_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.item_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.item_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.item_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.item_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        item_layout.addWidget(self.item_table, 1)

        item_btn_row = QHBoxLayout()
        self.del_item_btn = QPushButton()
        self.del_item_btn.setStyleSheet("background: #b91c1c; color: #fff; font-weight: bold; padding: 6px 12px;")
        self.del_item_btn.clicked.connect(self._on_delete_items)
        item_btn_row.addWidget(self.del_item_btn)
        item_btn_row.addStretch(1)
        item_layout.addLayout(item_btn_row)

        self.tabs.addTab(item_tab, "庫存與歷史紀錄 (Items)")

        # ------------------------------------------------------------------
        # Tab 3: Storage Locations (Cabinets / Shelves)
        # ------------------------------------------------------------------
        loc_tab = QWidget()
        loc_layout = QVBoxLayout(loc_tab)

        self.loc_table = QTableWidget(0, 6)
        self.loc_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.loc_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.loc_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.loc_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.loc_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.loc_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.loc_table.itemSelectionChanged.connect(self._on_loc_selected)
        loc_layout.addWidget(self.loc_table, 2)

        self.loc_box = QGroupBox()
        self.loc_form = QFormLayout(self.loc_box)
        self.loc_lab_edit = QLineEdit()
        self.loc_cab_edit = QLineEdit()
        self.loc_shelf_edit = QLineEdit("第 1 層")
        self.loc_type_combo = QComboBox()
        for ct in CabinetType:
            self.loc_type_combo.addItem(ct.value, ct.value)
        self.loc_form.addRow("實驗室：", self.loc_lab_edit)
        self.loc_form.addRow("藥品櫃名稱：", self.loc_cab_edit)
        self.loc_form.addRow("層架名稱：", self.loc_shelf_edit)
        self.loc_form.addRow("櫃體屬性：", self.loc_type_combo)
        loc_layout.addWidget(self.loc_box)

        loc_btn_row = QHBoxLayout()
        self.add_loc_btn = QPushButton()
        self.add_loc_btn.setStyleSheet("background: #1e3a8a; color: #fff; font-weight: bold; padding: 6px 12px;")
        self.add_loc_btn.clicked.connect(self._on_add_location)
        self.upd_loc_btn = QPushButton()
        self.upd_loc_btn.clicked.connect(self._on_update_location)
        self.del_loc_btn = QPushButton()
        self.del_loc_btn.setStyleSheet("background: #b91c1c; color: #fff; font-weight: bold; padding: 6px 12px;")
        self.del_loc_btn.clicked.connect(self._on_delete_location)
        self.export_cabs_pdf_btn = QPushButton()
        self.export_cabs_pdf_btn.setStyleSheet("background: #0f766e; color: #fff; font-weight: bold; padding: 6px 12px;")
        self.export_cabs_pdf_btn.clicked.connect(self._on_export_cabinets_pdf)
        loc_btn_row.addWidget(self.add_loc_btn)
        loc_btn_row.addWidget(self.upd_loc_btn)
        loc_btn_row.addWidget(self.del_loc_btn)
        loc_btn_row.addWidget(self.export_cabs_pdf_btn)
        loc_btn_row.addStretch(1)
        loc_layout.addLayout(loc_btn_row)

        self.tabs.addTab(loc_tab, "櫃位管理 (Cabinets)")

        self.set_language(self._ui_lang)

    def set_language(self, lang: str) -> None:
        self._ui_lang = "en" if lang == "en" else "zh-TW"
        en = self._ui_lang == "en"

        def _set_form_label(form: QFormLayout, field_widget: QWidget, text: str) -> None:
            lbl = form.labelForField(field_widget)
            if isinstance(lbl, QLabel):
                lbl.setText(text)

        if en:
            self.title_lbl.setText("Chemical Database")
            self.tabs.setTabText(0, "Chemical Master DB")
            self.tabs.setTabText(1, "Inventory & History")
            self.tabs.setTabText(2, "Cabinets & Shelves")
            self.chem_search.setPlaceholderText("Search CAS / Name...")
            self.orphan_only_chk.setText("Only show chemicals with 0 in-stock items")
            self.chem_table.setHorizontalHeaderLabels(
                ["ID", "Name (ZH)", "Name (EN)", "CAS No.", "Formula", "Signal", "Control", "Groups", "In-Stock", "Source"]
            )
            self.edit_box.setTitle("Edit Selected Chemical")
            self.lbl_formula.setText("Formula:")
            self.lbl_signal.setText("Signal:")
            self.lbl_control.setText("Control:")
            self.edit_signal.setItemText(0, "None")
            self.edit_signal.setItemText(1, "Danger")
            self.edit_signal.setItemText(2, "Warning")
            _set_form_label(self.edit_form, self.edit_name_zh, "Name (ZH):")
            _set_form_label(self.edit_form, self.edit_name_en, "Name (EN):")
            self.save_chem_btn.setText("Save Chemical Changes")
            self.del_chem_btn.setText("Delete Selected Chemical(s)")
            self.purge_orphan_btn.setText("Purge All 0-Stock Chemicals")
            self.item_search.setPlaceholderText("Search CAS / Name / Barcode...")
            self.item_status_combo.setItemText(0, "All Status")
            self.item_table.setHorizontalHeaderLabels(
                ["ID", "Chemical", "CAS No.", "Cabinet", "Status", "Barcode", "Updated At"]
            )
            self.del_item_btn.setText("Delete Selected Record(s)")
            self.loc_table.setHorizontalHeaderLabels(["ID", "Lab", "Cabinet Name", "Shelf", "Type", "In-Stock"])
            self.loc_box.setTitle("Add / Edit Cabinet Location")
            _set_form_label(self.loc_form, self.loc_lab_edit, "Lab:")
            _set_form_label(self.loc_form, self.loc_cab_edit, "Cabinet Name:")
            _set_form_label(self.loc_form, self.loc_shelf_edit, "Shelf:")
            _set_form_label(self.loc_form, self.loc_type_combo, "Cabinet Type:")
            self.add_loc_btn.setText("Add Cabinet")
            self.upd_loc_btn.setText("Save Selected Cabinet")
            self.del_loc_btn.setText("Delete Selected Cabinet")
            self.export_cabs_pdf_btn.setText("Export Selected Cabinets PDF")
        else:
            self.title_lbl.setText("化學品資料庫")
            self.tabs.setTabText(0, "化學品主檔 (Chemicals)")
            self.tabs.setTabText(1, "庫存與歷史紀錄 (Items)")
            self.tabs.setTabText(2, "櫃位管理 (Cabinets)")
            self.chem_search.setPlaceholderText("搜尋 CAS / 中英文品名...")
            self.orphan_only_chk.setText("僅顯示無在架庫存之化學品（已移除櫃位）")
            self.chem_table.setHorizontalHeaderLabels(
                ["ID", "中文品名", "英文品名", "CAS No.", "分子式", "警示語", "管制等級", "反應基團", "在架數", "來源"]
            )
            self.edit_box.setTitle("編輯選取之化學品主檔")
            self.lbl_formula.setText("分子式：")
            self.lbl_signal.setText("警示語：")
            self.lbl_control.setText("管制：")
            self.edit_signal.setItemText(0, "無")
            self.edit_signal.setItemText(1, "危險")
            self.edit_signal.setItemText(2, "警告")
            _set_form_label(self.edit_form, self.edit_name_zh, "中文品名：")
            _set_form_label(self.edit_form, self.edit_name_en, "英文品名：")
            self.save_chem_btn.setText("儲存化學品修改")
            self.del_chem_btn.setText("永久刪除選取化學品")
            self.purge_orphan_btn.setText("一鍵清除所有無庫存化學品")
            self.item_search.setPlaceholderText("搜尋 CAS / 品名 / 條碼...")
            self.item_status_combo.setItemText(0, "全部狀態")
            self.item_table.setHorizontalHeaderLabels(
                ["ID", "化學品", "CAS No.", "櫃位", "狀態", "條碼", "更新時間"]
            )
            self.del_item_btn.setText("永久刪除選取庫存紀錄")
            self.loc_table.setHorizontalHeaderLabels(["ID", "實驗室", "藥品櫃名稱", "層架", "櫃體屬性", "在架數量"])
            self.loc_box.setTitle("新增／編輯藥品櫃位")
            _set_form_label(self.loc_form, self.loc_lab_edit, "實驗室：")
            _set_form_label(self.loc_form, self.loc_cab_edit, "藥品櫃名稱：")
            _set_form_label(self.loc_form, self.loc_shelf_edit, "層架名稱：")
            _set_form_label(self.loc_form, self.loc_type_combo, "櫃體屬性：")
            self.add_loc_btn.setText("新增櫃位")
            self.upd_loc_btn.setText("儲存修改選取櫃位")
            self.del_loc_btn.setText("刪除選取櫃位")
            self.export_cabs_pdf_btn.setText("匯出選取櫃位藥品清單 PDF")

        self.reload_chemicals()
        self.reload_items()
        self.reload_locations()

    def _notify_changed(self) -> None:
        if self.on_data_changed:
            self.on_data_changed()

    def reload_chemicals(self) -> None:
        query = self.chem_search.text().strip()
        orphan_only = self.orphan_only_chk.isChecked()
        en = self._ui_lang == "en"
        sig_map = {"危險": "Danger", "警告": "Warning", "無": "None"}

        with self.db.get_session() as session:
            repo = LCSSRepository(session)
            chems = repo.search_chemicals(query)
            in_stock_items = repo.list_inventory_items(status=ItemStatus.IN_STOCK.value)
            stock_counts: dict[int, int] = {}
            for it in in_stock_items:
                stock_counts[it.chemical_id] = stock_counts.get(it.chemical_id, 0) + 1

        rows = []
        for c in chems:
            cnt = stock_counts.get(c.id, 0)
            if orphan_only and cnt > 0:
                continue
            rows.append((c, cnt))

        self.chem_table.setRowCount(len(rows))
        for r, (c, cnt) in enumerate(rows):
            raw_sig = c.signal_word or "無"
            sig_disp = sig_map.get(raw_sig, raw_sig) if en else raw_sig
            vals = [
                str(c.id),
                c.name_zh,
                c.name_en,
                c.cas_number,
                c.formula,
                sig_disp,
                c.control_level,
                ", ".join(c.reactive_groups or []),
                str(cnt),
                c.data_source,
            ]
            for col, v in enumerate(vals):
                cell = QTableWidgetItem(v)
                cell.setData(Qt.ItemDataRole.UserRole, c.id)
                self.chem_table.setItem(r, col, cell)

    def reload_items(self) -> None:
        query = self.item_search.text().strip()
        status = self.item_status_combo.currentData()
        en = self._ui_lang == "en"
        with self.db.get_session() as session:
            items = LCSSRepository(session).list_inventory_items(search=query, status=status)

        self.item_table.setRowCount(len(items))
        for r, it in enumerate(items):
            chem_name = ""
            cas = ""
            if it.chemical:
                chem_name = (it.chemical.name_en or it.chemical.name_zh) if en else (it.chemical.name_zh or it.chemical.name_en)
                cas = it.chemical.cas_number
            loc_str = it.location.display_name if it.location else ("Unassigned" if en else "未指定櫃位")
            vals = [
                str(it.id),
                chem_name,
                cas,
                loc_str,
                it.status,
                it.barcode,
                it.updated_at.strftime("%Y-%m-%d %H:%M") if it.updated_at else "",
            ]
            for col, v in enumerate(vals):
                cell = QTableWidgetItem(v)
                cell.setData(Qt.ItemDataRole.UserRole, it.id)
                self.item_table.setItem(r, col, cell)

    def _on_chem_selected(self) -> None:
        row = self.chem_table.currentRow()
        if row < 0:
            self._selected_chem_id = None
            return
        cell = self.chem_table.item(row, 0)
        chem_id = cell.data(Qt.ItemDataRole.UserRole) if cell else None
        if chem_id is None:
            return
        self._selected_chem_id = chem_id
        with self.db.get_session() as session:
            chem = LCSSRepository(session).get_chemical_by_id(chem_id)
            if chem is None:
                return
            self.edit_cas.setText(chem.cas_number)
            self.edit_name_zh.setText(chem.name_zh)
            self.edit_name_en.setText(chem.name_en)
            self.edit_formula.setText(chem.formula)
            self.edit_smiles.setText(chem.smiles)
            idx_s = self.edit_signal.findData(chem.signal_word)
            self.edit_signal.setCurrentIndex(idx_s if idx_s >= 0 else 0)
            idx_c = self.edit_control.findData(chem.control_level)
            if idx_c >= 0:
                self.edit_control.setCurrentIndex(idx_c)

    def _on_save_chemical(self) -> None:
        en = self._ui_lang == "en"
        if self._selected_chem_id is None:
            return
        cas = self.edit_cas.text().strip()
        if not cas:
            QMessageBox.warning(self, "Missing CAS" if en else "欄位缺漏", "CAS No. cannot be empty." if en else "CAS No. 不可為空。")
            return
        smiles = self.edit_smiles.text().strip()
        groups, grp_src, _ = self.compat_engine.classify_reactive_groups(cas, smiles, None)
        with self.db.get_session() as session:
            LCSSRepository(session).update_chemical_fields(
                chemical_id=self._selected_chem_id,
                cas_number=cas,
                name_zh=self.edit_name_zh.text(),
                name_en=self.edit_name_en.text(),
                formula=self.edit_formula.text(),
                smiles=smiles,
                signal_word=self.edit_signal.currentData(),
                control_level=self.edit_control.currentData() or ControlLevel.NORMAL.value,
                reactive_groups=groups,
                group_source=grp_src.value,
            )
        self.reload_chemicals()
        self.reload_items()
        self._notify_changed()
        QMessageBox.information(self, "Saved" if en else "儲存成功", "Chemical record updated." if en else "已更新化學品主檔資料。")

    def _on_delete_chemicals(self) -> None:
        en = self._ui_lang == "en"
        selected_rows = sorted({idx.row() for idx in self.chem_table.selectionModel().selectedRows()})
        if not selected_rows:
            return
        ids = []
        for r in selected_rows:
            cell = self.chem_table.item(r, 0)
            cid = cell.data(Qt.ItemDataRole.UserRole) if cell else None
            if cid is not None:
                ids.append(cid)
        if not ids:
            return
        msg = (
            f"Permanently delete {len(ids)} chemical(s) and all their linked inventory/SDS records?"
            if en
            else f"確定永久刪除所選 {len(ids)} 筆化學品主檔（含關聯庫存與 SDS 紀錄）？此操作無法復原。"
        )
        if QMessageBox.question(self, "Confirm Delete" if en else "確認刪除", msg) != QMessageBox.StandardButton.Yes:
            return
        with self.db.get_session() as session:
            repo = LCSSRepository(session)
            for cid in ids:
                repo.delete_chemical(cid)
        self._selected_chem_id = None
        self.reload_chemicals()
        self.reload_items()
        self._notify_changed()

    def _on_purge_orphans(self) -> None:
        en = self._ui_lang == "en"
        with self.db.get_session() as session:
            repo = LCSSRepository(session)
            chems = repo.search_chemicals()
            in_stock = repo.list_inventory_items(status=ItemStatus.IN_STOCK.value)
            active_ids = {it.chemical_id for it in in_stock}
            orphan_ids = [c.id for c in chems if c.id not in active_ids]
        if not orphan_ids:
            QMessageBox.information(
                self,
                "No Orphaned Chemicals" if en else "無可清除資料",
                "All chemicals currently have in-stock items." if en else "目前沒有已移除櫃位的孤立化學品。",
            )
            return
        msg = (
            f"Permanently delete all {len(orphan_ids)} chemical(s) with 0 in-stock items?"
            if en
            else f"確定永久清除全部 {len(orphan_ids)} 筆無在架庫存的化學品主檔？"
        )
        if QMessageBox.question(self, "Confirm Purge" if en else "確認清除", msg) != QMessageBox.StandardButton.Yes:
            return
        with self.db.get_session() as session:
            repo = LCSSRepository(session)
            for cid in orphan_ids:
                repo.delete_chemical(cid)
        self._selected_chem_id = None
        self.reload_chemicals()
        self.reload_items()
        self._notify_changed()

    def _on_delete_items(self) -> None:
        en = self._ui_lang == "en"
        selected_rows = sorted({idx.row() for idx in self.item_table.selectionModel().selectedRows()})
        if not selected_rows:
            return
        ids = []
        for r in selected_rows:
            cell = self.item_table.item(r, 0)
            iid = cell.data(Qt.ItemDataRole.UserRole) if cell else None
            if iid is not None:
                ids.append(iid)
        if not ids:
            return
        msg = (
            f"Permanently delete {len(ids)} inventory record(s)?"
            if en
            else f"確定永久刪除所選 {len(ids)} 筆庫存紀錄？"
        )
        if QMessageBox.question(self, "Confirm Delete" if en else "確認刪除", msg) != QMessageBox.StandardButton.Yes:
            return
        with self.db.get_session() as session:
            repo = LCSSRepository(session)
            for iid in ids:
                repo.delete_inventory_item(iid)
        self.reload_chemicals()
        self.reload_items()
        self._notify_changed()

    def reload_locations(self) -> None:
        self._selected_loc_id = None
        with self.db.get_session() as session:
            repo = LCSSRepository(session)
            locs = repo.list_locations()
            in_stock = repo.list_inventory_items(status=ItemStatus.IN_STOCK.value)
            loc_counts: dict[int, int] = {}
            for it in in_stock:
                if it.location_id is not None:
                    loc_counts[it.location_id] = loc_counts.get(it.location_id, 0) + 1

        self.loc_table.setRowCount(len(locs))
        for r, loc in enumerate(locs):
            vals = [
                str(loc.id),
                loc.lab_name,
                loc.cabinet_name,
                loc.shelf_name,
                loc.cabinet_type,
                str(loc_counts.get(loc.id, 0)),
            ]
            for col, v in enumerate(vals):
                cell = QTableWidgetItem(v)
                cell.setData(Qt.ItemDataRole.UserRole, loc.id)
                self.loc_table.setItem(r, col, cell)

    def _on_loc_selected(self) -> None:
        row = self.loc_table.currentRow()
        if row < 0:
            self._selected_loc_id = None
            return
        cell = self.loc_table.item(row, 0)
        self._selected_loc_id = cell.data(Qt.ItemDataRole.UserRole) if cell else None
        self.loc_lab_edit.setText(self.loc_table.item(row, 1).text())
        self.loc_cab_edit.setText(self.loc_table.item(row, 2).text())
        self.loc_shelf_edit.setText(self.loc_table.item(row, 3).text())
        idx = self.loc_type_combo.findData(self.loc_table.item(row, 4).text())
        if idx >= 0:
            self.loc_type_combo.setCurrentIndex(idx)

    def _on_add_location(self) -> None:
        en = self._ui_lang == "en"
        cab = self.loc_cab_edit.text().strip()
        if not cab:
            QMessageBox.warning(self, "Missing Name" if en else "欄位缺漏", "Cabinet name cannot be empty." if en else "請輸入藥品櫃名稱。")
            return
        with self.db.get_session() as session:
            LCSSRepository(session).create_location(
                lab_name=self.loc_lab_edit.text().strip() or "GEMS Laboratory",
                cabinet_name=cab,
                shelf_name=self.loc_shelf_edit.text().strip() or "第 1 層",
                cabinet_type=self.loc_type_combo.currentData(),
            )
        self.loc_cab_edit.clear()
        self.reload_locations()
        self._notify_changed()

    def _on_update_location(self) -> None:
        en = self._ui_lang == "en"
        if self._selected_loc_id is None:
            QMessageBox.warning(self, "Notice" if en else "提醒", "Select a cabinet row first." if en else "請先選取欲修改的櫃位。")
            return
        cab = self.loc_cab_edit.text().strip()
        if not cab:
            QMessageBox.warning(self, "Missing Name" if en else "欄位缺漏", "Cabinet name cannot be empty." if en else "藥品櫃名稱不可為空。")
            return
        with self.db.get_session() as session:
            LCSSRepository(session).update_location(
                location_id=self._selected_loc_id,
                lab_name=self.loc_lab_edit.text().strip() or "GEMS Laboratory",
                cabinet_name=cab,
                shelf_name=self.loc_shelf_edit.text().strip() or "第 1 層",
                cabinet_type=self.loc_type_combo.currentData(),
            )
        self.reload_locations()
        self._notify_changed()

    def _on_delete_location(self) -> None:
        en = self._ui_lang == "en"
        if self._selected_loc_id is None:
            QMessageBox.warning(self, "Notice" if en else "提醒", "Select a cabinet row first." if en else "請先選取欲刪除的櫃位。")
            return
        msg = (
            "Delete selected cabinet? Linked items will become unassigned."
            if en
            else "確定刪除此櫃位？（原關聯藥品將變為未指定櫃位）"
        )
        if QMessageBox.question(self, "Confirm Delete" if en else "確認刪除", msg) != QMessageBox.StandardButton.Yes:
            return
        with self.db.get_session() as session:
            LCSSRepository(session).delete_location(self._selected_loc_id)
        self.loc_cab_edit.clear()
        self.reload_locations()
        self.reload_items()
        self._notify_changed()

    def _on_export_cabinets_pdf(self) -> None:
        en = self._ui_lang == "en"
        selected_rows = sorted({idx.row() for idx in self.loc_table.selectionModel().selectedRows()})
        if not selected_rows:
            QMessageBox.warning(
                self,
                "Notice" if en else "提醒",
                "Please select at least one cabinet row (hold Ctrl/Shift to multi-select)."
                if en
                else "請先選取至少一個櫃位（可按住 Ctrl 或 Shift 多選）。",
            )
            return

        loc_ids: list[int] = []
        cab_names: list[str] = []
        for r in selected_rows:
            cell = self.loc_table.item(r, 0)
            lid = cell.data(Qt.ItemDataRole.UserRole) if cell else None
            if lid is not None:
                loc_ids.append(lid)
                cab_cell = self.loc_table.item(r, 2)
                if cab_cell and cab_cell.text():
                    cab_names.append(cab_cell.text())

        loc_id_set = set(loc_ids)
        sig_map = {"危險": "Danger", "警告": "Warning", "無": "None"}
        rows: list[dict[str, str]] = []
        with self.db.get_session() as session:
            items = LCSSRepository(session).list_inventory_items(status=ItemStatus.IN_STOCK.value)
        for it in items:
            if it.location_id not in loc_id_set:
                continue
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

        cab_title = ", ".join(dict.fromkeys(cab_names)) or "Selected Cabinets"
        exports_dir = Path(self.settings.exports_dir)
        exports_dir.mkdir(parents=True, exist_ok=True)
        safe_cab = re.sub(r'[\\/:*?"<>|\s,]+', "_", cab_title).strip("_")[:48] or "cabinets"
        default_name = f"Cabinet_List_{safe_cab}_{datetime.now().strftime('%Y%m%d')}.pdf"
        dlg_title = "Export Selected Cabinets PDF" if en else "匯出選取櫃位藥品清單 PDF"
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
        QMessageBox.information(
            self,
            "Exported" if en else "匯出成功",
            f"Cabinet chemical list PDF saved to:\n{out}" if en else f"已匯出櫃位藥品清單 PDF 至：\n{out}",
        )

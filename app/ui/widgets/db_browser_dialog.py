"""Database browser and editor dialog for Chemical master records and Inventory items."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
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

from app.core.compatibility import CompatibilityEngine
from app.db.database import DatabaseManager
from app.db.repository import LCSSRepository
from app.schemas import ControlLevel, ItemStatus


class DatabaseBrowserDialog(QDialog):
    """Browse, edit, and permanently delete Chemical master records and InventoryItem rows."""

    def __init__(
        self,
        db: DatabaseManager,
        compat_engine: CompatibilityEngine,
        ui_language: str = "zh-TW",
        on_data_changed: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self.compat_engine = compat_engine
        self.ui_language = "en" if ui_language == "en" else "zh-TW"
        self.on_data_changed = on_data_changed
        self._selected_chem_id: Optional[int] = None

        en = self.ui_language == "en"
        self.setWindowTitle("Database Browser & Editor" if en else "資料庫瀏覽與編輯")
        self.resize(1020, 680)

        root = QVBoxLayout(self)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs)

        # ------------------------------------------------------------------
        # Tab 1: Chemical Master Records
        # ------------------------------------------------------------------
        chem_tab = QWidget()
        chem_layout = QVBoxLayout(chem_tab)

        chem_filter_row = QHBoxLayout()
        self.chem_search = QLineEdit()
        self.chem_search.setPlaceholderText("Search CAS / Name..." if en else "搜尋 CAS / 中英文品名...")
        self.chem_search.textChanged.connect(self.reload_chemicals)
        self.orphan_only_chk = QCheckBox(
            "Only show chemicals with 0 in-stock items" if en else "僅顯示無在架庫存之化學品（已移除櫃位）"
        )
        self.orphan_only_chk.toggled.connect(self.reload_chemicals)
        chem_filter_row.addWidget(self.chem_search, 1)
        chem_filter_row.addWidget(self.orphan_only_chk)
        chem_layout.addLayout(chem_filter_row)

        self.chem_table = QTableWidget(0, 10)
        self.chem_table.setHorizontalHeaderLabels(
            ["ID", "Name (ZH)", "Name (EN)", "CAS No.", "Formula", "Signal", "Control", "Groups", "In-Stock", "Source"]
            if en
            else ["ID", "中文品名", "英文品名", "CAS No.", "分子式", "警示語", "管制等級", "反應基團", "在架數", "來源"]
        )
        self.chem_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.chem_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.chem_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.chem_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.chem_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.chem_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.chem_table.itemSelectionChanged.connect(self._on_chem_selected)
        chem_layout.addWidget(self.chem_table, 2)

        edit_box = QGroupBox("Edit Selected Chemical" if en else "編輯選取之化學品主檔")
        edit_form = QFormLayout(edit_box)
        self.edit_cas = QLineEdit()
        self.edit_name_zh = QLineEdit()
        self.edit_name_en = QLineEdit()
        self.edit_formula = QLineEdit()
        self.edit_smiles = QLineEdit()
        self.edit_signal = QComboBox()
        self.edit_signal.addItem("None" if en else "無", None)
        self.edit_signal.addItem("Danger" if en else "危險", "危險")
        self.edit_signal.addItem("Warning" if en else "警告", "警告")
        self.edit_control = QComboBox()
        for cl in ControlLevel:
            self.edit_control.addItem(cl.value, cl.value)

        row_a = QHBoxLayout()
        row_a.addWidget(self.edit_cas, 1)
        row_a.addWidget(QLabel("Formula:" if en else "分子式："))
        row_a.addWidget(self.edit_formula, 1)
        row_a.addWidget(QLabel("Signal:" if en else "警示語："))
        row_a.addWidget(self.edit_signal)
        row_a.addWidget(QLabel("Control:" if en else "管制："))
        row_a.addWidget(self.edit_control)

        edit_form.addRow("CAS No.*:", row_a)
        edit_form.addRow("Name (ZH):" if en else "中文品名：", self.edit_name_zh)
        edit_form.addRow("Name (EN):" if en else "英文品名：", self.edit_name_en)
        edit_form.addRow("SMILES:", self.edit_smiles)
        chem_layout.addWidget(edit_box)

        chem_btn_row = QHBoxLayout()
        self.save_chem_btn = QPushButton("Save Chemical Changes" if en else "儲存化學品修改")
        self.save_chem_btn.setStyleSheet("background: #1e3a8a; color: #fff; font-weight: bold; padding: 6px 12px;")
        self.save_chem_btn.clicked.connect(self._on_save_chemical)

        self.del_chem_btn = QPushButton("Delete Selected Chemical(s)" if en else "永久刪除選取化學品")
        self.del_chem_btn.setStyleSheet("background: #b91c1c; color: #fff; font-weight: bold; padding: 6px 12px;")
        self.del_chem_btn.clicked.connect(self._on_delete_chemicals)

        self.purge_orphan_btn = QPushButton(
            "Purge All 0-Stock Chemicals" if en else "一鍵清除所有無庫存化學品"
        )
        self.purge_orphan_btn.clicked.connect(self._on_purge_orphans)

        chem_btn_row.addWidget(self.save_chem_btn)
        chem_btn_row.addWidget(self.del_chem_btn)
        chem_btn_row.addWidget(self.purge_orphan_btn)
        chem_btn_row.addStretch(1)
        chem_layout.addLayout(chem_btn_row)

        self.tabs.addTab(chem_tab, "Chemical Master DB" if en else "化學品主檔 (Chemicals)")

        # ------------------------------------------------------------------
        # Tab 2: Inventory Items (including DISPOSED history)
        # ------------------------------------------------------------------
        item_tab = QWidget()
        item_layout = QVBoxLayout(item_tab)

        item_filter_row = QHBoxLayout()
        self.item_search = QLineEdit()
        self.item_search.setPlaceholderText("Search CAS / Name / Barcode..." if en else "搜尋 CAS / 品名 / 條碼...")
        self.item_search.textChanged.connect(self.reload_items)
        self.item_status_combo = QComboBox()
        self.item_status_combo.addItem("All Status" if en else "全部狀態", None)
        self.item_status_combo.addItem(ItemStatus.IN_STOCK.value, ItemStatus.IN_STOCK.value)
        self.item_status_combo.addItem(ItemStatus.DISPOSED.value, ItemStatus.DISPOSED.value)
        self.item_status_combo.currentIndexChanged.connect(self.reload_items)
        item_filter_row.addWidget(self.item_search, 1)
        item_filter_row.addWidget(self.item_status_combo)
        item_layout.addLayout(item_filter_row)

        self.item_table = QTableWidget(0, 7)
        self.item_table.setHorizontalHeaderLabels(
            ["ID", "Chemical", "CAS No.", "Cabinet", "Status", "Barcode", "Updated At"]
            if en
            else ["ID", "化學品", "CAS No.", "櫃位", "狀態", "條碼", "更新時間"]
        )
        self.item_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.item_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.item_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.item_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.item_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.item_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        item_layout.addWidget(self.item_table, 1)

        item_btn_row = QHBoxLayout()
        self.del_item_btn = QPushButton("Delete Selected Record(s)" if en else "永久刪除選取庫存紀錄")
        self.del_item_btn.setStyleSheet("background: #b91c1c; color: #fff; font-weight: bold; padding: 6px 12px;")
        self.del_item_btn.clicked.connect(self._on_delete_items)
        item_btn_row.addWidget(self.del_item_btn)
        item_btn_row.addStretch(1)
        item_layout.addLayout(item_btn_row)

        self.tabs.addTab(item_tab, "Inventory & History" if en else "庫存與歷史紀錄 (Items)")

        # Bottom Close button
        bottom_row = QHBoxLayout()
        bottom_row.addStretch(1)
        close_btn = QPushButton("Close" if en else "關閉")
        close_btn.clicked.connect(self.accept)
        bottom_row.addWidget(close_btn)
        root.addLayout(bottom_row)

        self.reload_chemicals()
        self.reload_items()

    def _notify_changed(self) -> None:
        if self.on_data_changed:
            self.on_data_changed()

    def reload_chemicals(self) -> None:
        query = self.chem_search.text().strip()
        orphan_only = self.orphan_only_chk.isChecked()
        en = self.ui_language == "en"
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
        en = self.ui_language == "en"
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
        en = self.ui_language == "en"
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
        en = self.ui_language == "en"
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
        en = self.ui_language == "en"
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
        en = self.ui_language == "en"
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

"""Settings view: lab info, cabinet/shelf CRUD, export/import, and optional Ollama settings."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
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

from app.config import AppSettings, EXPORTS_DIR
from app.core.backup import export_bundle_json, export_inventory_csv, import_bundle_json
from app.core.llm_service import LocalLLMService
from app.core.updater import GitHubUpdater
from app.db.database import DatabaseManager
from app.db.repository import LCSSRepository
from app.schemas import CabinetType
from app.ui.workers import AsyncWorker

DEFAULT_OLLAMA_MODELS = ["gemma4:e2b", "gemma4:e4b", "qwen2.5:7b", "gemma2:9b", "llama3.1:8b"]


class SettingsView(QWidget):
    """Lab settings, cabinet/shelf CRUD, backup/restore, and Ollama configuration."""

    def __init__(
        self,
        db: DatabaseManager,
        settings: AppSettings,
        llm_service: LocalLLMService,
        on_locations_changed: Optional[Callable[[], None]] = None,
        on_data_imported: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self.settings = settings
        self.llm_service = llm_service
        self.on_locations_changed = on_locations_changed
        self.on_data_imported = on_data_imported
        self.thread_pool = QThreadPool.globalInstance()
        self._selected_loc_id: Optional[int] = None
        self._ui_lang: str = settings.ui_language
        self._browse_btns: list[QPushButton] = []

        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)

        # 1. Lab Info
        self.lab_box = QGroupBox("實驗室基本資訊與緊急聯絡網（自動帶入 SDS 第 1 節）")
        self.lab_form = QFormLayout(self.lab_box)
        self.lab_name_edit = QLineEdit(settings.lab_name)
        self.manager_edit = QLineEdit(settings.lab_manager)
        self.phone_edit = QLineEdit(settings.emergency_phone)
        self.lab_form.addRow("實驗室名稱：", self.lab_name_edit)
        self.lab_form.addRow("負責人：", self.manager_edit)
        self.lab_form.addRow("緊急聯絡電話：", self.phone_edit)
        self.save_lab_btn = QPushButton("儲存基本設定")
        self.save_lab_btn.clicked.connect(self._save_settings)
        self.lab_form.addRow(self.save_lab_btn)
        layout.addWidget(self.lab_box)

        # 1b. Storage Paths
        self.pref_box = QGroupBox("檔案位置設定")
        self.pref_form = QFormLayout(self.pref_box)

        self.db_path_edit = QLineEdit(settings.db_path)
        self.exports_dir_edit = QLineEdit(settings.exports_dir)
        self.labels_dir_edit = QLineEdit(settings.labels_dir)
        self.sds_dir_edit = QLineEdit(settings.sds_files_dir)

        self.pref_form.addRow("資料庫檔案路徑 (.db)：", self._make_path_row(self.db_path_edit, is_file=True))
        self.pref_form.addRow("SDS／名單匯出資料夾：", self._make_path_row(self.exports_dir_edit, is_file=False))
        self.pref_form.addRow("瓶身標籤匯出資料夾：", self._make_path_row(self.labels_dir_edit, is_file=False))
        self.pref_form.addRow("原廠 PDF 歸檔資料夾：", self._make_path_row(self.sds_dir_edit, is_file=False))

        self.save_pref_btn = QPushButton("儲存檔案位置設定")
        self.save_pref_btn.clicked.connect(self._save_settings)
        self.pref_form.addRow(self.save_pref_btn)
        layout.addWidget(self.pref_box)

        # 2. Cabinet / Shelf CRUD Management
        self.loc_box = QGroupBox("藥品櫃位／層架管理（新增、編輯與刪除現有位置）")
        loc_vbox = QVBoxLayout(self.loc_box)

        self.loc_table = QTableWidget(0, 4)
        self.loc_table.setHorizontalHeaderLabels(["實驗室", "藥品櫃名稱", "層架", "櫃體屬性"])
        self.loc_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.loc_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.loc_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.loc_table.setMinimumHeight(140)
        self.loc_table.itemSelectionChanged.connect(self._on_loc_selected)
        loc_vbox.addWidget(self.loc_table)

        self.loc_form = QFormLayout()
        self.new_lab_edit = QLineEdit(settings.lab_name)
        self.new_cab_edit = QLineEdit()
        self.new_cab_edit.setPlaceholderText("例如：防火易燃櫃 A")
        self.new_shelf_edit = QLineEdit("第 1 層")
        self.cab_type_combo = QComboBox()
        for ct in CabinetType:
            self.cab_type_combo.addItem(ct.value, ct.value)
        self.loc_form.addRow("實驗室：", self.new_lab_edit)
        self.loc_form.addRow("藥品櫃名稱：", self.new_cab_edit)
        self.loc_form.addRow("層架名稱：", self.new_shelf_edit)
        self.loc_form.addRow("櫃體屬性：", self.cab_type_combo)
        loc_vbox.addLayout(self.loc_form)

        loc_btn_row = QHBoxLayout()
        self.add_loc_btn = QPushButton("新增位置")
        self.add_loc_btn.clicked.connect(self._add_location)
        self.update_loc_btn = QPushButton("儲存修改選取位置")
        self.update_loc_btn.clicked.connect(self._update_location)
        self.delete_loc_btn = QPushButton("刪除選取位置")
        self.delete_loc_btn.setStyleSheet("color: #b91c1c;")
        self.delete_loc_btn.clicked.connect(self._delete_location)
        for b in (self.add_loc_btn, self.update_loc_btn, self.delete_loc_btn):
            loc_btn_row.addWidget(b)
        loc_vbox.addLayout(loc_btn_row)
        layout.addWidget(self.loc_box)

        # 3. Export / Import Chemical List & Settings
        self.io_box = QGroupBox("藥品名單與系統設定匯出／載入")
        io_row = QHBoxLayout(self.io_box)
        self.export_csv_btn = QPushButton("輸出藥品名單 (CSV)")
        self.export_csv_btn.clicked.connect(self._export_csv)
        self.export_json_btn = QPushButton("輸出完整藥品名單與設定 (JSON)")
        self.export_json_btn.clicked.connect(self._export_json)
        self.import_json_btn = QPushButton("載入藥品名單與設定 (JSON)")
        self.import_json_btn.clicked.connect(self._import_json)
        for b in (self.export_csv_btn, self.export_json_btn, self.import_json_btn):
            io_row.addWidget(b)
        layout.addWidget(self.io_box)

        # 4. Ollama Optional Config
        self.llm_box = QGroupBox("Local LLM（Ollama）選配設定 — 離線純規則模式仍 100% 正常運作")
        self.llm_form = QFormLayout(self.llm_box)
        self.llm_enabled_chk = QCheckBox("啟用 Ollama 輔助翻譯與萃取")
        self.llm_enabled_chk.setChecked(settings.llm_enabled)
        self.llm_enabled_chk.toggled.connect(self._on_llm_config_changed)

        self.ollama_host_edit = QLineEdit(settings.ollama_host)
        self.ollama_model_combo = QComboBox()
        self.ollama_model_combo.setEditable(True)
        models = list(DEFAULT_OLLAMA_MODELS)
        if settings.ollama_model and settings.ollama_model not in models:
            models.insert(0, settings.ollama_model)
        self.ollama_model_combo.addItems(models)
        self.ollama_model_combo.setCurrentText(settings.ollama_model)
        self.ollama_model_combo.currentTextChanged.connect(self._on_llm_config_changed)

        self.test_btn = QPushButton("測試 Ollama 連線並載入本機模型")
        self.test_btn.clicked.connect(self._test_ollama)
        self.ollama_status_lbl = QLabel("尚未測試（可直接選擇推薦模型或測試連線載入本機模型）")

        row = QHBoxLayout()
        row.addWidget(self.test_btn)
        row.addWidget(self.ollama_status_lbl, 1)

        self.llm_form.addRow(self.llm_enabled_chk)
        self.llm_form.addRow("Ollama Host：", self.ollama_host_edit)
        self.llm_form.addRow("模型名稱：", self.ollama_model_combo)
        self.llm_form.addRow(row)
        layout.addWidget(self.llm_box)

        # 5. Online GitHub Update
        self.upd_box = QGroupBox("更新（GitHub 線上自動更新）")
        upd_vbox = QVBoxLayout(self.upd_box)
        upd_row = QHBoxLayout()
        self.updater = GitHubUpdater()
        self.update_status_lbl = QLabel(f"目前版本：{self.updater.get_local_sha()}")
        self.check_upd_btn = QPushButton("檢查更新")
        self.check_upd_btn.clicked.connect(self._check_github_update)
        self.apply_upd_btn = QPushButton("從 GitHub 自動更新")
        self.apply_upd_btn.setStyleSheet("background: #0f766e; color: #fff; font-weight: bold; padding: 5px 10px;")
        self.apply_upd_btn.clicked.connect(self._apply_github_update)
        upd_row.addWidget(self.update_status_lbl, 1)
        upd_row.addWidget(self.check_upd_btn)
        upd_row.addWidget(self.apply_upd_btn)
        upd_vbox.addLayout(upd_row)

        self.github_link_lbl = QLabel(
            'GitHub 專案：<a href="https://github.com/Chars1008/lcss-lab-safety">'
            'https://github.com/Chars1008/lcss-lab-safety</a>'
        )
        self.github_link_lbl.setOpenExternalLinks(True)
        self.github_link_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        upd_vbox.addWidget(self.github_link_lbl)
        layout.addWidget(self.upd_box)

        layout.addStretch(1)

        scroll.setWidget(content)
        outer.addWidget(scroll)
        self.reload_locations_table()

    def reload_locations_table(self) -> None:
        self._selected_loc_id = None
        with self.db.get_session() as session:
            locs = LCSSRepository(session).list_locations()
        self.loc_table.setRowCount(len(locs))
        for r, loc in enumerate(locs):
            vals = [loc.lab_name, loc.cabinet_name, loc.shelf_name, loc.cabinet_type]
            for c, val in enumerate(vals):
                cell = QTableWidgetItem(val)
                cell.setData(Qt.ItemDataRole.UserRole, loc.id)
                self.loc_table.setItem(r, c, cell)

    def _on_loc_selected(self) -> None:
        row = self.loc_table.currentRow()
        if row < 0:
            self._selected_loc_id = None
            return
        cell = self.loc_table.item(row, 0)
        self._selected_loc_id = cell.data(Qt.ItemDataRole.UserRole) if cell else None
        self.new_lab_edit.setText(self.loc_table.item(row, 0).text())
        self.new_cab_edit.setText(self.loc_table.item(row, 1).text())
        self.new_shelf_edit.setText(self.loc_table.item(row, 2).text())
        ctype = self.loc_table.item(row, 3).text()
        idx = self.cab_type_combo.findData(ctype)
        if idx >= 0:
            self.cab_type_combo.setCurrentIndex(idx)

    def _make_path_row(self, line_edit: QLineEdit, is_file: bool) -> QHBoxLayout:
        row = QHBoxLayout()
        btn = QPushButton("瀏覽...")
        if is_file:
            btn.clicked.connect(lambda: self._browse_file(line_edit))
        else:
            btn.clicked.connect(lambda: self._browse_dir(line_edit))
        self._browse_btns.append(btn)
        row.addWidget(line_edit, 1)
        row.addWidget(btn)
        return row

    def _browse_file(self, line_edit: QLineEdit) -> None:
        title = "Select Database File" if self._ui_lang == "en" else "選擇資料庫檔案"
        path, _ = QFileDialog.getSaveFileName(self, title, line_edit.text(), "SQLite DB (*.db)")
        if path:
            line_edit.setText(path)

    def _browse_dir(self, line_edit: QLineEdit) -> None:
        title = "Select Folder" if self._ui_lang == "en" else "選擇資料夾"
        path = QFileDialog.getExistingDirectory(self, title, line_edit.text())
        if path:
            line_edit.setText(path)

    def _save_settings(self) -> None:
        self.settings.lab_name = self.lab_name_edit.text().strip()
        self.settings.lab_manager = self.manager_edit.text().strip()
        self.settings.emergency_phone = self.phone_edit.text().strip()
        self.settings.db_path = self.db_path_edit.text().strip() or self.settings.db_path
        self.settings.exports_dir = self.exports_dir_edit.text().strip() or self.settings.exports_dir
        self.settings.labels_dir = self.labels_dir_edit.text().strip() or self.settings.labels_dir
        self.settings.sds_files_dir = self.sds_dir_edit.text().strip() or self.settings.sds_files_dir
        self.settings.llm_enabled = self.llm_enabled_chk.isChecked()
        self.settings.ollama_host = self.ollama_host_edit.text().strip()
        self.settings.ollama_model = self.ollama_model_combo.currentText().strip()
        self.settings.ensure_directories()
        self.settings.save()
        self._sync_llm_service()
        if self._ui_lang == "en":
            QMessageBox.information(
                self,
                "Settings Saved",
                "Settings and storage paths saved to config/settings.json (DB path changes take effect on next restart).",
            )
        else:
            QMessageBox.information(self, "設定已儲存", "系統設定與檔案位置已寫入 config/settings.json（變更資料庫路徑於下次啟動生效）。")

    def set_language(self, lang: str) -> None:
        self._ui_lang = "en" if lang == "en" else "zh-TW"
        en = self._ui_lang == "en"

        def _set_form_label(form: QFormLayout, field_widget: QWidget, text: str) -> None:
            lbl = form.labelForField(field_widget)
            if isinstance(lbl, QLabel):
                lbl.setText(text)

        if en:
            self.lab_box.setTitle("Lab Info & Emergency Contact (Auto-filled into SDS Section 1)")
            _set_form_label(self.lab_form, self.lab_name_edit, "Lab Name:")
            _set_form_label(self.lab_form, self.manager_edit, "Lab Manager:")
            _set_form_label(self.lab_form, self.phone_edit, "Emergency Phone:")
            self.save_lab_btn.setText("Save Basic Settings")

            self.pref_box.setTitle("Storage Paths")
            _set_form_label(self.pref_form, self.db_path_edit, "Database File (.db):")
            _set_form_label(self.pref_form, self.exports_dir_edit, "SDS / Inventory Exports Folder:")
            _set_form_label(self.pref_form, self.labels_dir_edit, "Bottle Labels Folder:")
            _set_form_label(self.pref_form, self.sds_dir_edit, "Supplier PDF Archive Folder:")
            for b in self._browse_btns:
                b.setText("Browse...")
            self.save_pref_btn.setText("Save Storage Paths")

            self.loc_box.setTitle("Cabinet / Shelf Management (Add, Edit & Delete Locations)")
            self.loc_table.setHorizontalHeaderLabels(["Lab", "Cabinet Name", "Shelf", "Cabinet Type"])
            self.new_cab_edit.setPlaceholderText("e.g. Flammable Cabinet A")
            _set_form_label(self.loc_form, self.new_lab_edit, "Lab:")
            _set_form_label(self.loc_form, self.new_cab_edit, "Cabinet Name:")
            _set_form_label(self.loc_form, self.new_shelf_edit, "Shelf Name:")
            _set_form_label(self.loc_form, self.cab_type_combo, "Cabinet Type:")
            self.add_loc_btn.setText("Add Location")
            self.update_loc_btn.setText("Save Selected Location")
            self.delete_loc_btn.setText("Delete Selected Location")

            self.io_box.setTitle("Export / Import Chemical List & Settings")
            self.export_csv_btn.setText("Export Chemical List (CSV)")
            self.export_json_btn.setText("Export Full List & Settings (JSON)")
            self.import_json_btn.setText("Import List & Settings (JSON)")

            self.llm_box.setTitle("Local LLM (Ollama) Optional Config — Offline Rule Mode Works 100% Without It")
            self.llm_enabled_chk.setText("Enable Ollama Assisted Translation & Extraction")
            _set_form_label(self.llm_form, self.ollama_host_edit, "Ollama Host:")
            _set_form_label(self.llm_form, self.ollama_model_combo, "Model Name:")
            self.test_btn.setText("Test Ollama & Load Local Models")
            if "尚未測試" in self.ollama_status_lbl.text():
                self.ollama_status_lbl.setText("Not tested yet (select a recommended model or test connection)")

            self.upd_box.setTitle("Updates (Online GitHub Auto-Update)")
            self.update_status_lbl.setText(f"Current version: {self.updater.get_local_sha()}")
            self.check_upd_btn.setText("Check for Updates")
            self.apply_upd_btn.setText("Auto-Update from GitHub")
            self.github_link_lbl.setText(
                'GitHub Project: <a href="https://github.com/Chars1008/lcss-lab-safety">'
                'https://github.com/Chars1008/lcss-lab-safety</a>'
            )
        else:
            self.lab_box.setTitle("實驗室基本資訊與緊急聯絡網（自動帶入 SDS 第 1 節）")
            _set_form_label(self.lab_form, self.lab_name_edit, "實驗室名稱：")
            _set_form_label(self.lab_form, self.manager_edit, "負責人：")
            _set_form_label(self.lab_form, self.phone_edit, "緊急聯絡電話：")
            self.save_lab_btn.setText("儲存基本設定")

            self.pref_box.setTitle("檔案位置設定")
            _set_form_label(self.pref_form, self.db_path_edit, "資料庫檔案路徑 (.db)：")
            _set_form_label(self.pref_form, self.exports_dir_edit, "SDS／名單匯出資料夾：")
            _set_form_label(self.pref_form, self.labels_dir_edit, "瓶身標籤匯出資料夾：")
            _set_form_label(self.pref_form, self.sds_dir_edit, "原廠 PDF 歸檔資料夾：")
            for b in self._browse_btns:
                b.setText("瀏覽...")
            self.save_pref_btn.setText("儲存檔案位置設定")

            self.loc_box.setTitle("藥品櫃位／層架管理（新增、編輯與刪除現有位置）")
            self.loc_table.setHorizontalHeaderLabels(["實驗室", "藥品櫃名稱", "層架", "櫃體屬性"])
            self.new_cab_edit.setPlaceholderText("例如：防火易燃櫃 A")
            _set_form_label(self.loc_form, self.new_lab_edit, "實驗室：")
            _set_form_label(self.loc_form, self.new_cab_edit, "藥品櫃名稱：")
            _set_form_label(self.loc_form, self.new_shelf_edit, "層架名稱：")
            _set_form_label(self.loc_form, self.cab_type_combo, "櫃體屬性：")
            self.add_loc_btn.setText("新增位置")
            self.update_loc_btn.setText("儲存修改選取位置")
            self.delete_loc_btn.setText("刪除選取位置")

            self.io_box.setTitle("藥品名單與系統設定匯出／載入")
            self.export_csv_btn.setText("輸出藥品名單 (CSV)")
            self.export_json_btn.setText("輸出完整藥品名單與設定 (JSON)")
            self.import_json_btn.setText("載入藥品名單與設定 (JSON)")

            self.llm_box.setTitle("Local LLM（Ollama）選配設定 — 離線純規則模式仍 100% 正常運作")
            self.llm_enabled_chk.setText("啟用 Ollama 輔助翻譯與萃取")
            _set_form_label(self.llm_form, self.ollama_host_edit, "Ollama Host：")
            _set_form_label(self.llm_form, self.ollama_model_combo, "模型名稱：")
            self.test_btn.setText("測試 Ollama 連線並載入本機模型")
            if "Not tested yet" in self.ollama_status_lbl.text():
                self.ollama_status_lbl.setText("尚未測試（可直接選擇推薦模型或測試連線載入本機模型）")

            self.upd_box.setTitle("更新（GitHub 線上自動更新）")
            self.update_status_lbl.setText(f"目前版本：{self.updater.get_local_sha()}")
            self.check_upd_btn.setText("檢查更新")
            self.apply_upd_btn.setText("從 GitHub 自動更新")
            self.github_link_lbl.setText(
                'GitHub 專案：<a href="https://github.com/Chars1008/lcss-lab-safety">'
                'https://github.com/Chars1008/lcss-lab-safety</a>'
            )

    def _sync_llm_service(self) -> None:
        self.llm_service.enabled = self.settings.llm_enabled
        self.llm_service.host = self.settings.ollama_host.rstrip("/")
        self.llm_service.model = self.settings.ollama_model

    def _on_llm_config_changed(self, *_args) -> None:
        model = self.ollama_model_combo.currentText().strip()
        if not model:
            return
        self.settings.llm_enabled = self.llm_enabled_chk.isChecked()
        self.settings.ollama_host = self.ollama_host_edit.text().strip()
        self.settings.ollama_model = model
        self.settings.save()
        self._sync_llm_service()

    def _add_location(self) -> None:
        cab = self.new_cab_edit.text().strip()
        if not cab:
            return
        with self.db.get_session() as session:
            LCSSRepository(session).create_location(
                lab_name=self.new_lab_edit.text().strip() or self.settings.lab_name,
                cabinet_name=cab,
                shelf_name=self.new_shelf_edit.text().strip() or "第 1 層",
                cabinet_type=self.cab_type_combo.currentData(),
            )
        self.new_cab_edit.clear()
        self.reload_locations_table()
        if self.on_locations_changed:
            self.on_locations_changed()
        QMessageBox.information(self, "新增成功", "已新增存放位置。")

    def _update_location(self) -> None:
        if self._selected_loc_id is None:
            QMessageBox.warning(self, "提醒", "請先從上方列表選取一個位置。")
            return
        cab = self.new_cab_edit.text().strip()
        if not cab:
            return
        with self.db.get_session() as session:
            LCSSRepository(session).update_location(
                location_id=self._selected_loc_id,
                lab_name=self.new_lab_edit.text().strip() or self.settings.lab_name,
                cabinet_name=cab,
                shelf_name=self.new_shelf_edit.text().strip() or "第 1 層",
                cabinet_type=self.cab_type_combo.currentData(),
            )
        self.reload_locations_table()
        if self.on_locations_changed:
            self.on_locations_changed()
        QMessageBox.information(self, "更新成功", "已更新存放位置。")

    def _delete_location(self) -> None:
        if self._selected_loc_id is None:
            QMessageBox.warning(self, "提醒", "請先從上方列表選取欲刪除的位置。")
            return
        with self.db.get_session() as session:
            LCSSRepository(session).delete_location(self._selected_loc_id)
        self.new_cab_edit.clear()
        self.reload_locations_table()
        if self.on_locations_changed:
            self.on_locations_changed()
        QMessageBox.information(self, "刪除成功", "已刪除選取之存放位置（原關聯品項已設為未指定位置）。")

    def _export_csv(self) -> None:
        EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
        path, _ = QFileDialog.getSaveFileName(
            self, "輸出藥品名單 (CSV)", str(EXPORTS_DIR / "chemical_inventory.csv"), "CSV Files (*.csv)"
        )
        if not path:
            return
        out = export_inventory_csv(self.db, path)
        QMessageBox.information(self, "輸出成功", f"已輸出藥品名單至：\n{out}")

    def _export_json(self) -> None:
        exports_dir = Path(self.settings.exports_dir)
        exports_dir.mkdir(parents=True, exist_ok=True)
        default_name = f"{datetime.now().strftime('%Y%m%d')}safetydata.json"
        title = "Export Full List & Settings (JSON)" if self._ui_lang == "en" else "輸出完整藥品與設定 (JSON)"
        path, _ = QFileDialog.getSaveFileName(
            self, title, str(exports_dir / default_name), "JSON Files (*.json)"
        )
        if not path:
            return
        out = export_bundle_json(self.db, self.settings, path)
        QMessageBox.information(self, "輸出成功", f"已輸出完整備份至：\n{out}")

    def _import_json(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "載入藥品名單與設定 (JSON)", "", "JSON Files (*.json)"
        )
        if not path:
            return
        counts = import_bundle_json(self.db, self.settings, path)
        self.lab_name_edit.setText(self.settings.lab_name)
        self.manager_edit.setText(self.settings.lab_manager)
        self.phone_edit.setText(self.settings.emergency_phone)
        self.llm_enabled_chk.setChecked(self.settings.llm_enabled)
        self.ollama_host_edit.setText(self.settings.ollama_host)
        self.ollama_model_combo.setCurrentText(self.settings.ollama_model)
        self._sync_llm_service()
        self.reload_locations_table()
        if self.on_locations_changed:
            self.on_locations_changed()
        if self.on_data_imported:
            self.on_data_imported()
        QMessageBox.information(
            self,
            "載入完成",
            f"已載入設定，並匯入 {counts['locations']} 個位置、{counts['chemicals']} 筆藥品主檔、{counts['items']} 筆庫存。",
        )

    def _test_ollama(self) -> None:
        self.llm_service.host = self.ollama_host_edit.text().strip().rstrip("/")
        self.ollama_status_lbl.setText("連線測試中...")
        worker = AsyncWorker(self.llm_service.check_connection)
        worker.signals.finished.connect(self._on_ollama_checked)
        self.thread_pool.start(worker)

    def _on_ollama_checked(self, res: tuple[bool, list[str]]) -> None:
        ok, models = res
        if ok:
            current = self.ollama_model_combo.currentText().strip()
            self.ollama_model_combo.blockSignals(True)
            self.ollama_model_combo.clear()
            merged = list(dict.fromkeys(models + DEFAULT_OLLAMA_MODELS))
            self.ollama_model_combo.addItems(merged)
            if current and current in merged:
                self.ollama_model_combo.setCurrentText(current)
            elif models:
                self.ollama_model_combo.setCurrentText(models[0])
            self.ollama_model_combo.blockSignals(False)
            self._on_llm_config_changed()
            self.ollama_status_lbl.setText(f"連線成功！找到 {len(models)} 個本機模型")
        else:
            self.ollama_status_lbl.setText("無法連線至 Ollama（離線規則模式不受影響）")

    def _check_github_update(self) -> None:
        self.update_status_lbl.setText("正在連線 GitHub 檢查版本...")
        worker = AsyncWorker(self.updater.check_for_updates)
        worker.signals.finished.connect(self._on_check_update_done)
        self.thread_pool.start(worker)

    def _on_check_update_done(self, res) -> None:
        self.update_status_lbl.setText(res.message)

    def _apply_github_update(self) -> None:
        self.update_status_lbl.setText("正在從 GitHub 下載並套用更新...")
        worker = AsyncWorker(self.updater.apply_update)
        worker.signals.finished.connect(self._on_apply_update_done)
        self.thread_pool.start(worker)

    def _on_apply_update_done(self, res: tuple[bool, str]) -> None:
        ok, msg = res
        self.update_status_lbl.setText(msg)
        if ok:
            QMessageBox.information(self, "更新完成", msg)
        else:
            QMessageBox.warning(self, "更新失敗", msg)

"""Main desktop window with left navigation rail and 5 functional tabs."""

from __future__ import annotations

from typing import Optional

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QListWidget,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.config import AppSettings, DATA_DIR
from app.core.chem_resolver import ChemResolver
from app.core.compatibility import CompatibilityEngine
from app.core.llm_service import LocalLLMService
from app.core.pdf_parser import PDFParser
from app.core.sds_generator import SDSGenerator
from app.db.database import DatabaseManager
from app.db.repository import LCSSRepository
from app.ui.theme import apply_theme, apply_ui_language
from app.ui.views import (
    CompatibilityView,
    DashboardView,
    DatabaseView,
    EmergencyProcessView,
    InventoryView,
    SDSView,
    SettingsView,
)


class MainWindow(QMainWindow):
    """Primary PySide6 application window for LCSS."""

    def __init__(
        self,
        db: DatabaseManager,
        settings: AppSettings,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self.settings = settings
        self.setWindowTitle("勤思實驗室藥品安全管理系統(GLCSS)")
        icon_path = DATA_DIR / "icons" / "app_icon.png"
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
        self.resize(1180, 760)

        self.resolver = ChemResolver(timeout=settings.network_timeout_seconds)
        self.compat_engine = CompatibilityEngine()
        self.sds_gen = SDSGenerator()
        self.pdf_parser = PDFParser()
        self.llm_service = LocalLLMService(
            host=settings.ollama_host,
            model=settings.ollama_model,
            enabled=settings.llm_enabled,
            timeout=settings.ollama_timeout_seconds,
        )

        central = QWidget()
        root_layout = QHBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        sidebar = QWidget()
        sidebar.setFixedWidth(210)
        sidebar.setStyleSheet("background: #1e293b;")
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(0, 0, 0, 10)
        sidebar_layout.setSpacing(6)

        self.nav_list = QListWidget()
        self.nav_list.setStyleSheet(
            "QListWidget { background: #1e293b; color: #f8fafc; font-size: 10.5pt; border: none; padding-top: 10px; }"
            "QListWidget::item { padding: 12px 14px; }"
            "QListWidget::item:selected { background: #2563eb; font-weight: bold; }"
        )
        self.nav_list.addItems([
            "📊 安全檢查與指引總覽",
            "🧪 藥品登錄與櫃位檢查",
            "⚗️ 相容性矩陣檢查",
            "📄 SDS 與瓶身標籤",
            "🚨 緊急應變流程",
            "🗄️ 化學品資料庫",
            "⚙️ 設定",
        ])
        sidebar_layout.addWidget(self.nav_list, 1)

        toggle_btn_style = (
            "QPushButton { background: #334155; color: #f8fafc; border: 1px solid #475569; "
            "border-radius: 4px; padding: 6px 10px; margin: 0 10px; font-size: 9.5pt; }"
            "QPushButton:hover { background: #475569; }"
        )
        self.lang_toggle_btn = QPushButton()
        self.lang_toggle_btn.setStyleSheet(toggle_btn_style)
        self.lang_toggle_btn.clicked.connect(self._toggle_language)

        self.theme_toggle_btn = QPushButton()
        self.theme_toggle_btn.setStyleSheet(toggle_btn_style)
        self.theme_toggle_btn.clicked.connect(self._toggle_theme)

        sidebar_layout.addWidget(self.lang_toggle_btn)
        sidebar_layout.addWidget(self.theme_toggle_btn)

        with self.db.get_session() as session:
            LCSSRepository(session).ensure_default_unclassified_location(self.settings.lab_name)

        self.stack = QStackedWidget()
        self.dashboard_view = DashboardView(self.db, self.settings, self.compat_engine)
        self.inventory_view = InventoryView(
            self.db,
            self.resolver,
            self.compat_engine,
            sds_gen=self.sds_gen,
            settings=self.settings,
        )
        self.compatibility_view = CompatibilityView(self.db, self.compat_engine)
        self.sds_view = SDSView(
            self.db, self.settings, self.resolver, self.sds_gen, self.pdf_parser, self.llm_service
        )
        self.emergency_view = EmergencyProcessView(
            self.db, self.settings, self.resolver, self.sds_gen, self.llm_service
        )
        self.database_view = DatabaseView(
            self.db,
            self.compat_engine,
            ui_language=self.settings.ui_language,
            sds_gen=self.sds_gen,
            settings=self.settings,
            on_data_changed=self._refresh_all_views,
        )
        self.settings_view = SettingsView(
            self.db,
            self.settings,
            self.llm_service,
            on_locations_changed=self.inventory_view.reload_locations,
            on_data_imported=self._refresh_all_views,
        )

        for view in (
            self.dashboard_view,
            self.inventory_view,
            self.compatibility_view,
            self.sds_view,
            self.emergency_view,
            self.database_view,
            self.settings_view,
        ):
            self.stack.addWidget(view)

        self.nav_list.currentRowChanged.connect(self._on_tab_changed)
        self.nav_list.setCurrentRow(0)

        root_layout.addWidget(sidebar)
        root_layout.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        apply_theme(QApplication.instance(), self.settings.ui_theme)
        apply_ui_language(self, self.settings.ui_language)
        self._update_sidebar_toggle_labels()

    def _update_sidebar_toggle_labels(self) -> None:
        if self.settings.ui_language == "en":
            self.lang_toggle_btn.setText("🌐 Language: EN → 中文")
            self.theme_toggle_btn.setText(
                "🌙 Theme: Dark" if self.settings.ui_theme == "dark" else "☀️ Theme: Light"
            )
        else:
            self.lang_toggle_btn.setText("🌐 語言：繁中 → EN")
            self.theme_toggle_btn.setText(
                "🌙 背景：深色" if self.settings.ui_theme == "dark" else "☀️ 背景：淺色"
            )

    def _toggle_language(self) -> None:
        self.settings.ui_language = "en" if self.settings.ui_language != "en" else "zh-TW"
        self.settings.save()
        apply_ui_language(self, self.settings.ui_language)
        self._update_sidebar_toggle_labels()

    def _toggle_theme(self) -> None:
        self.settings.ui_theme = "dark" if self.settings.ui_theme != "dark" else "light"
        self.settings.save()
        apply_theme(QApplication.instance(), self.settings.ui_theme)
        self._update_sidebar_toggle_labels()

    def _refresh_all_views(self) -> None:
        self.dashboard_view.refresh()
        self.inventory_view.reload_locations()
        self.inventory_view.refresh_table()
        self.compatibility_view.reload_chemicals()
        self.sds_view.reload_chemicals()
        self.emergency_view.reload_chemicals()
        self.database_view.reload_chemicals()
        self.database_view.reload_items()
        self.database_view.reload_locations()

    def _on_tab_changed(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        if index == 0:
            self.dashboard_view.refresh()
        elif index == 1:
            self.inventory_view.reload_locations()
            self.inventory_view.refresh_table()
        elif index == 2:
            self.compatibility_view.reload_chemicals()
        elif index == 3:
            self.sds_view.reload_chemicals()
        elif index == 4:
            self.emergency_view.reload_chemicals()
        elif index == 5:
            self.database_view.reload_chemicals()
            self.database_view.reload_items()
            self.database_view.reload_locations()
        elif index == 6:
            self.settings_view.reload_locations_table()

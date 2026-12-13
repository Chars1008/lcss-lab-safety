"""PySide6 UI smoke tests using pytest-qt."""

from app.config import AppSettings
from app.core.chem_resolver import ChemResolver
from app.core.updater import GitHubUpdater
from app.db.database import init_db
from app.db.repository import LCSSRepository
from app.ui.main_window import MainWindow
from app.ui.setup_wizard import SetupWizard


def test_main_window_smoke(qtbot, tmp_path):
    settings = AppSettings(
        initialized=True,
        db_path=str(tmp_path / "test.db"),
    )
    db = init_db(settings.db_path)
    win = MainWindow(db, settings)
    qtbot.addWidget(win)
    win.show()

    assert win.nav_list.count() == 7
    for idx in range(7):
        win.nav_list.setCurrentRow(idx)
        assert win.stack.currentIndex() == idx


def test_setup_wizard_smoke(qtbot, tmp_path):
    settings = AppSettings(
        initialized=False,
        db_path=str(tmp_path / "wiz.db"),
    )
    db = init_db(settings.db_path)
    wiz = SetupWizard(db, settings)
    qtbot.addWidget(wiz)
    assert len(wiz.pageIds()) == 4


def test_sds_view_combo_selection_and_reload_preserves_item(qtbot, tmp_path):
    settings = AppSettings(initialized=True, db_path=str(tmp_path / "sds_combo.db"))
    db = init_db(settings.db_path)
    resolver = ChemResolver()
    with db.get_session() as session:
        repo = LCSSRepository(session)
        repo.upsert_chemical(resolver.resolve_offline("64-17-5"))   # 乙醇
        repo.upsert_chemical(resolver.resolve_offline("119-26-6"))  # DNPH

    win = MainWindow(db, settings)
    qtbot.addWidget(win)
    sds_view = win.sds_view
    assert sds_view.chem_combo.count() == 2

    # Select DNPH explicitly
    dnph_idx = next(
        i for i in range(sds_view.chem_combo.count()) if "119-26-6" in sds_view.chem_combo.itemText(i)
    )
    sds_view.chem_combo.setCurrentIndex(dnph_idx)
    assert "119-26-6" in sds_view.active_chem_banner.text()
    assert "3380" in sds_view.un_no_edit.text()

    # Reload must preserve DNPH selection instead of resetting to index 0 (Ethanol)
    sds_view.reload_chemicals()
    assert sds_view.chem_combo.currentIndex() == dnph_idx
    assert "119-26-6" in sds_view.active_chem_banner.text()

    # Language selector supports zh-TW and en
    langs = [sds_view.lang_combo.itemData(i) for i in range(sds_view.lang_combo.count())]
    assert langs == ["zh-TW", "en"]


def test_settings_view_ollama_combo_and_location_table(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(AppSettings, "save", lambda self, path=None: tmp_path / "settings.json")
    settings = AppSettings(initialized=True, db_path=str(tmp_path / "settings_ui.db"))
    db = init_db(settings.db_path)
    with db.get_session() as session:
        LCSSRepository(session).create_location("化學室", "酸鹼櫃", "第 1 層", "CORROSIVE")

    win = MainWindow(db, settings)
    qtbot.addWidget(win)
    sv = win.settings_view
    sv.reload_locations_table()
    # 1 created in test + 1 default '未分類' staging cabinet
    assert sv.loc_table.rowCount() == 2

    # Ollama combo has default models and updates llm_service immediately on selection
    assert sv.ollama_model_combo.count() >= 4
    sv.ollama_model_combo.setCurrentText("gemma2:9b")
    assert win.llm_service.model == "gemma2:9b"
    assert settings.ollama_model == "gemma2:9b"


def test_manual_entry_filters_cabinet_matrix_and_saved_sds_list(qtbot, tmp_path):
    settings = AppSettings(initialized=True, db_path=str(tmp_path / "feat.db"))
    db = init_db(settings.db_path)
    resolver = ChemResolver()

    with db.get_session() as session:
        repo = LCSSRepository(session)
        loc_acid = repo.create_location("化研室", "耐酸鹼櫃", "第 1 層", "CORROSIVE")
        loc_flam = repo.create_location("化研室", "易燃櫃", "第 1 層", "FLAMMABLE")
        hcl = repo.upsert_chemical(resolver.resolve_offline("7647-01-0"))
        bleach = repo.upsert_chemical(resolver.resolve_offline("7681-52-9"))
        eth = repo.upsert_chemical(resolver.resolve_offline("64-17-5"))
        repo.check_in_item(hcl.id, loc_acid.id, 1.0)
        repo.check_in_item(bleach.id, loc_acid.id, 1.0)
        repo.check_in_item(eth.id, loc_flam.id, 1.0)

    win = MainWindow(db, settings)
    qtbot.addWidget(win)

    # 1. InventoryView: manual entry & multi-column filters
    iv = win.inventory_view
    iv.reload_locations()
    iv.refresh_table()
    assert iv.table.rowCount() == 3

    # Filter by cabinet -> only 2 items in loc_acid
    idx_acid = iv.filter_loc_combo.findData(loc_acid.id)
    iv.filter_loc_combo.setCurrentIndex(idx_acid)
    assert iv.table.rowCount() == 2

    # Manual chemical creation without online lookup
    iv._clear_form()
    iv.edit_cas.setText("999-99-9")
    iv.edit_name_zh.setText("自建測試試劑")
    iv.edit_smiles.setText("CCO")
    edited = iv._collect_edited_chemical()
    assert edited is not None and edited.name_zh == "自建測試試劑"

    # 2. CompatibilityView: filter by loc_acid and run one-click check -> INCOMPATIBLE
    cv = win.compatibility_view
    cv.reload_chemicals()
    idx_cv_acid = cv.cabinet_filter_combo.findData(loc_acid.id)
    cv.cabinet_filter_combo.setCurrentIndex(idx_cv_acid)
    assert cv.chem_list.count() == 2
    cv._select_all_and_check()
    assert cv.matrix_table.rowCount() == 2
    assert cv.matrix_table.item(0, 1).text() == "禁混"
    assert cv.matrix_table.item(0, 1).foreground().color().name() == "#7f1d1d"

    # 3. SDSView: saved_sds_table lists all chemicals and clicking switches editor
    sv = win.sds_view
    sv.reload_chemicals()
    assert sv.saved_sds_table.rowCount() == 3
    sv.saved_sds_table.selectRow(1)
    assert sv.chem_combo.currentData() is not None
    assert "data:image/png;base64," in sv.preview_browser.toHtml()

    # Check updated defaults & nav label
    assert settings.lab_name == "GEMS Laboratory"
    assert settings.ollama_model == "gemma4:e2b"
    assert win.nav_list.item(5).text() == "🗄️ 化學品資料庫"
    assert win.nav_list.item(6).text() == "⚙️ 設定"
    assert "background-color: #ffffff" in sv.preview_browser.styleSheet()


def test_github_updater_check_and_zip_apply(tmp_path):
    import io
    import zipfile
    import httpx
    import respx

    app_dir = tmp_path / "glcss_app"
    (app_dir / "config").mkdir(parents=True)
    (app_dir / "config" / "version.txt").write_text("oldsha1", encoding="utf-8")
    (app_dir / "config" / "settings.json").write_text('{"lab_name":"MyLab"}', encoding="utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("lcss-lab-safety-main/app/hello.py", "X = 1\n")
        zf.writestr("lcss-lab-safety-main/config/settings.json", '{"lab_name":"SHOULD_NOT_OVERWRITE"}')

    with respx.mock:
        respx.get("https://api.github.com/repos/Chars1008/lcss-lab-safety/commits/main").mock(
            return_value=httpx.Response(200, json={"sha": "newsha9999999"})
        )
        respx.get("https://github.com/Chars1008/lcss-lab-safety/archive/refs/heads/main.zip").mock(
            return_value=httpx.Response(200, content=buf.getvalue())
        )
        updater = GitHubUpdater(app_root=app_dir)
        chk = updater.check_for_updates()
        assert chk.has_update is True
        assert chk.remote_sha == "newsha9"

        ok, msg = updater.apply_update()
        assert ok is True
        assert (app_dir / "app" / "hello.py").exists()
        # User config must be preserved
        assert "MyLab" in (app_dir / "config" / "settings.json").read_text(encoding="utf-8")


def test_ui_language_dark_light_theme_and_storage_paths(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    monkeypatch.setattr(AppSettings, "save", lambda self, path=None: tmp_path / "settings.json")

    settings = AppSettings(
        initialized=True,
        db_path=str(tmp_path / "pref.db"),
        exports_dir=str(tmp_path / "exports"),
        labels_dir=str(tmp_path / "labels"),
        sds_files_dir=str(tmp_path / "sds_files"),
    )
    db = init_db(settings.db_path)
    win = MainWindow(db, settings)
    qtbot.addWidget(win)
    sv = win.settings_view

    # Switch UI language to English via sidebar toggle button -> immediate update across all views
    assert settings.ui_language == "zh-TW"
    win.lang_toggle_btn.click()
    assert settings.ui_language == "en"
    assert "GEMS Laboratory Chemical Safety System" in win.windowTitle()
    assert "Safety Overview" in win.nav_list.item(0).text()
    assert "Emergency Process" in win.nav_list.item(4).text()
    assert "Chemical Database" in win.nav_list.item(5).text()
    assert "Settings" in win.nav_list.item(6).text()
    assert "https://github.com/Chars1008/lcss-lab-safety" in sv.github_link_lbl.text()
    assert win.dashboard_view.title_lbl.text() == "Safety Overview & Guidance"
    assert "Compatibility Check Matrix" in win.compatibility_view.title_lbl.text()
    assert "Filter by Cabinet" in win.compatibility_view.cab_filter_lbl.text()
    assert "Chemical Resolver" in win.inventory_view.right_box.title()
    assert win.inventory_view.save_master_btn.text() == "Save Chemical Only"
    assert win.sds_view.saved_box.title() == "Saved SDS List"
    assert win.sds_view.save_btn.text() == "Save SDS Edits"
    assert win.emergency_view.title_lbl.text() == "Emergency Process"
    assert sv.lab_box.title().startswith("Lab Info")
    assert sv.pref_box.title() == "Storage Paths"

    # Switch back to zh-TW via sidebar toggle button
    win.lang_toggle_btn.click()
    assert settings.ui_language == "zh-TW"
    assert "安全檢查" in win.nav_list.item(0).text()
    assert sv.pref_box.title() == "檔案位置設定"

    # Switch theme to dark & back to light via sidebar toggle button
    assert settings.ui_theme == "light"
    win.theme_toggle_btn.click()
    assert settings.ui_theme == "dark"
    assert "#0f172a" in QApplication.instance().styleSheet()
    win.theme_toggle_btn.click()
    assert settings.ui_theme == "light"
    assert "#f8fafc" in QApplication.instance().styleSheet()

    # Verify path fields populated
    assert sv.exports_dir_edit.text() == str(tmp_path / "exports")
    assert sv.sds_dir_edit.text() == str(tmp_path / "sds_files")


def test_emergency_process_offline_and_llm_generation(qtbot, tmp_path):
    import httpx
    import respx
    from app.core.llm_service import LocalLLMService

    settings = AppSettings(initialized=True, db_path=str(tmp_path / "emerg.db"))
    db = init_db(settings.db_path)
    resolver = ChemResolver()
    with db.get_session() as session:
        LCSSRepository(session).upsert_chemical(resolver.resolve_offline("7647-01-0"))

    win = MainWindow(db, settings)
    qtbot.addWidget(win)
    ev = win.emergency_view
    ev.reload_chemicals()
    assert ev.chem_combo.count() == 1
    assert "沖洗" in ev.txt_contact.toPlainText()

    with respx.mock:
        respx.post("http://localhost:11434/api/generate").mock(
            return_value=httpx.Response(200, json={"response": "1. Evacuate area.\n2. Neutralize carefully."})
        )
        llm = LocalLLMService(enabled=True)
        sop = llm.generate_emergency_process(resolver.resolve_offline("7647-01-0").sds_payload, language="en")
        assert "OLLAMA" in sop["source"]
        assert "Evacuate area" in sop["spill"]


def test_sds_language_sync_and_dated_safetydata_export(qtbot, tmp_path, monkeypatch):
    from datetime import datetime
    from PySide6.QtWidgets import QFileDialog

    monkeypatch.setattr(AppSettings, "save", lambda self, path=None: tmp_path / "settings.json")
    resolver = ChemResolver()

    en_res = resolver.resolve_offline("7647-01-0", language="en")
    zh_res = resolver.resolve_offline("7647-01-0", language="zh-TW")
    assert en_res is not None and zh_res is not None
    assert "Laboratory teaching" in en_res.sds_payload.recommended_use
    assert "實驗室教學" in zh_res.sds_payload.recommended_use

    settings = AppSettings(
        initialized=True,
        db_path=str(tmp_path / "sds_lang.db"),
        exports_dir=str(tmp_path / "exports"),
    )
    db = init_db(settings.db_path)
    with db.get_session() as session:
        LCSSRepository(session).upsert_chemical(zh_res)

    win = MainWindow(db, settings)
    qtbot.addWidget(win)
    assert win.sds_view.lang_combo.currentData() == "zh-TW"

    win.lang_toggle_btn.click()
    assert win.sds_view.lang_combo.currentData() == "en"
    assert "Laboratory teaching" in win.sds_view.recommended_use_edit.text()

    captured: dict[str, str] = {}
    def _fake_save_dialog(_parent, _caption, default_path, _filter):
        captured["default_path"] = default_path
        return "", ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", _fake_save_dialog)
    win.settings_view._export_json()
    expected_name = f"{datetime.now().strftime('%Y%m%d')}safetydata.json"
    assert captured["default_path"].endswith(expected_name)
    assert win.sds_view.consolidate_btn.text() == "Ollama Merge Vendor SDS"


def test_consolidate_multi_vendor_sds_llm():
    import json
    import httpx
    import respx
    from app.core.llm_service import LocalLLMService

    resolver = ChemResolver()
    base_sds = resolver.resolve_offline("7647-01-0", language="en").sds_payload
    llm = LocalLLMService(enabled=True)

    with respx.mock:
        respx.post("http://localhost:11434/api/generate").mock(
            return_value=httpx.Response(
                200,
                json={
                    "response": json.dumps(
                        {
                            "supplier_info": "Sigma-Aldrich; Merck; Thermo Fisher",
                            "ppe_hands": "Viton or butyl rubber gloves (>= 0.5 mm)",
                            "storage_notes": "Store in corrosion-proof acid cabinet with secondary containment.",
                        }
                    )
                },
            )
        )
        merged = llm.consolidate_supplier_sds(
            base_sds,
            [
                ("Sigma_HCl.pdf", "Section 8 PPE: Viton gloves. Section 7: Acid cabinet."),
                ("Merck_HCl.pdf", "Section 8 PPE: Butyl rubber >=0.5mm. Section 7: Secondary containment."),
            ],
            language="en",
        )
        assert merged.cas_number == "7647-01-0"
        assert "Sigma-Aldrich" in merged.supplier_info
        assert "Viton" in merged.ppe_hands
        assert merged.data_source == "OLLAMA_MERGED_2_SDS"

    # Empty/mixture base_sds should still preserve all GHS codes, H/P codes, and classifications from vendor PDFs
    empty_base = base_sds.model_copy(
        update={
            "cas_number": "MIX-2026-001",
            "signal_word": "無",
            "ghs_pictograms": [],
            "h_codes": [],
            "h_statements_zh": [],
            "p_codes": [],
            "p_statements_zh": [],
            "hazard_classifications": [],
            "hazard_classification_zh": "無",
        }
    )
    with respx.mock:
        respx.post("http://localhost:11434/api/generate").mock(
            return_value=httpx.Response(
                200,
                json={
                    "response": json.dumps(
                        {
                            "signal_word": "Danger",
                            "hazard_classifications": [
                                "Skin corrosion, Category 1B",
                                "Serious eye damage, Category 1",
                            ],
                            "other_hazards": "Corrosive to metals.",
                        }
                    )
                },
            )
        )
        merged_mix = llm.consolidate_supplier_sds(
            empty_base,
            [
                ("VendorA.pdf", "Section 2 Hazards: Signal word: Danger. GHS05. H314. P280."),
                ("VendorB.pdf", "Section 2: GHS07, H318, P305+P351+P338."),
            ],
            language="en",
        )
        assert merged_mix.signal_word == "危險"
        assert "GHS05" in merged_mix.ghs_pictograms
        assert "GHS07" in merged_mix.ghs_pictograms
        assert "H314" in merged_mix.h_codes
        assert "H318" in merged_mix.h_codes
        assert "P280" in merged_mix.p_codes
        assert "P305+P351+P338" in merged_mix.p_codes
        assert any("Skin corrosion" in c for c in merged_mix.hazard_classifications)
        assert any("Serious eye damage" in c for c in merged_mix.hazard_classifications)

    # Even when vendor PDFs embed pictograms as images (no "GHS0x" text in PDF), infer from H-codes & classes
    with respx.mock:
        respx.post("http://localhost:11434/api/generate").mock(
            return_value=httpx.Response(
                200,
                json={
                    "response": json.dumps(
                        {
                            "signal_word": "Danger",
                            "hazard_classifications": ["Flammable liquids, Category 2"],
                        }
                    )
                },
            )
        )
        inferred_mix = llm.consolidate_supplier_sds(
            empty_base,
            [("ImageOnlyPicts.pdf", "Section 2: Danger. H225, H314. P210.")],
            language="en",
        )
        assert "GHS02" in inferred_mix.ghs_pictograms
        assert "GHS05" in inferred_mix.ghs_pictograms


def test_sds_view_manual_section2_editing(qtbot, tmp_path):
    from app.config import AppSettings
    from app.db.database import DatabaseManager
    from app.db.repository import LCSSRepository
    from app.ui.main_window import MainWindow

    db = DatabaseManager(db_path=tmp_path / "test_sec2.db")
    db.init_db()
    win = MainWindow(db=db, settings=AppSettings())
    qtbot.addWidget(win)
    win.show()

    with db.get_session() as session:
        chem = LCSSRepository(session).upsert_chemical(
            ChemResolver().resolve_offline("7647-01-0", language="zh-TW")
        )
        chem_id = chem.id

    win.sds_view.reload_chemicals()
    sv = win.sds_view
    sv.chem_combo.setCurrentIndex(sv.chem_combo.findData(chem_id))
    sv.name_zh_edit.setText("濃鹽酸（自訂名）")
    sv.name_en_edit.setText("Hydrochloric acid (Custom)")
    sv.other_names_edit.setText("Muriatic acid; 氫氯酸")
    sv.signal_word_combo.setCurrentIndex(sv.signal_word_combo.findData("警告"))
    sv.ghs_pictograms_edit.setText("GHS07, GHS08")
    sv.hazard_classes_edit.setPlainText("急毒性物質(吞食) 第4級\n致癌物質 第2級")
    sv.h_codes_edit.setText("H302, H351")
    sv.p_codes_edit.setText("P280, P301+P312")
    sv.other_hazards_edit.setText("自訂額外危害說明")
    sv._on_save_sds()

    assert sv._current_payload is not None
    assert sv._current_payload.name_zh == "濃鹽酸（自訂名）"
    assert sv._current_payload.name_en == "Hydrochloric acid (Custom)"
    assert sv._current_payload.other_names == "Muriatic acid; 氫氯酸"
    assert sv._current_payload.signal_word == "警告"
    assert sv._current_payload.ghs_pictograms == ["GHS07", "GHS08"]
    assert sv._current_payload.h_codes == ["H302", "H351"]
    assert sv._current_payload.p_codes == ["P280", "P301+P312"]
    assert len(sv._current_payload.hazard_classifications) == 2

    preview_html = sv.preview_browser.toHtml()
    assert "濃鹽酸（自訂名）" in preview_html
    assert "Muriatic acid; 氫氯酸" in preview_html

    with db.get_session() as session:
        repo = LCSSRepository(session)
        updated_chem = repo.get_chemical_by_id(chem_id)
        assert updated_chem is not None
        assert updated_chem.name_zh == "濃鹽酸（自訂名）"
        assert updated_chem.name_en == "Hydrochloric acid (Custom)"
        assert updated_chem.signal_word == "警告"
        assert updated_chem.ghs_pictograms == ["GHS07", "GHS08"]
        assert updated_chem.h_codes == ["H302", "H351"]
        assert updated_chem.p_codes == ["P280", "P301+P312"]
        assert updated_chem.sds_json["other_hazards"] == "自訂額外危害說明"
        assert updated_chem.sds_json["other_names"] == "Muriatic acid; 氫氯酸"

        # Editing via DatabaseView / update_chemical_fields also syncs into sds_json
        repo.update_chemical_fields(
            chemical_id=chem_id,
            cas_number="7647-01-0",
            name_zh="鹽酸（資料庫更新）",
            name_en="HCl (DB Updated)",
            formula="HCl",
            smiles="Cl",
            signal_word="危險",
            control_level="NORMAL",
            reactive_groups=["RG01"],
            group_source="CAMEO_DB",
        )
        reloaded = repo.get_chemical_by_id(chem_id)
        assert reloaded is not None
        assert reloaded.sds_json["name_zh"] == "鹽酸（資料庫更新）"
        assert reloaded.sds_json["name_en"] == "HCl (DB Updated)"


def test_unclassified_staging_cabinet_and_cabinet_pdf_export(qtbot, tmp_path, monkeypatch):
    import pymupdf
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    monkeypatch.setattr(AppSettings, "save", lambda self, path=None: tmp_path / "settings.json")
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)

    settings = AppSettings(
        initialized=True,
        db_path=str(tmp_path / "staging.db"),
        exports_dir=str(tmp_path / "exports"),
    )
    db = init_db(settings.db_path)
    win = MainWindow(db, settings)
    qtbot.addWidget(win)

    with db.get_session() as session:
        locs = LCSSRepository(session).list_locations()
        unclassified = [l for l in locs if l.cabinet_name == "未分類"]
        assert len(unclassified) == 1
        un_id = unclassified[0].id

    # Stage two incompatible chemicals (HCl and NaOH) into 未分類 without blocking warning
    iv = win.inventory_view
    resolver = ChemResolver()
    for cas in ("7647-01-0", "1310-73-2"):
        iv._populate_editor(resolver.resolve_offline(cas))
        idx = iv.location_combo.findData(un_id)
        assert idx >= 0
        iv.location_combo.setCurrentIndex(idx)
        iv._on_register_placement()

    # Also create a second cabinet with Ethanol, then multi-select both cabinets in DatabaseView -> 1 PDF
    with db.get_session() as session:
        repo = LCSSRepository(session)
        cab2 = repo.create_location("GEMS Laboratory", "一般櫃", "第 1 層", "GENERAL")
        eth = repo.upsert_chemical(resolver.resolve_offline("64-17-5"))
        repo.check_in_item(chemical_id=eth.id, location_id=cab2.id, capacity=1.0, unit="瓶")

    dv = win.database_view
    dv.reload_locations()
    dv.loc_table.selectAll()
    assert len(dv.loc_table.selectionModel().selectedRows()) == 2

    out_pdf = tmp_path / "exports" / "multi_cabinet_list.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_kw: (str(out_pdf), "PDF Files (*.pdf)"))
    dv._on_export_cabinets_pdf()

    assert out_pdf.exists() and out_pdf.stat().st_size > 1000
    with pymupdf.open(str(out_pdf)) as doc:
        import unicodedata
        text = unicodedata.normalize("NFKC", "\n".join(page.get_text("text") for page in doc))
    assert "7647-01-0" in text
    assert "1310-73-2" in text
    assert "64-17-5" in text
    assert "未分類" in text
    assert "一般櫃" in text
    assert "Chemical List" in text
    assert "Print Date:" in text


def test_compatibility_matrix_supports_more_than_15_chemicals(qtbot, tmp_path):
    settings = AppSettings(initialized=True, db_path=str(tmp_path / "matrix_20.db"))
    db = init_db(settings.db_path)
    resolver = ChemResolver()
    cas_list = list(resolver._cas_map.keys())[:18]
    assert len(cas_list) >= 18
    with db.get_session() as session:
        repo = LCSSRepository(session)
        for cas in cas_list:
            res = resolver.resolve_offline(cas)
            if res:
                repo.upsert_chemical(res)

    win = MainWindow(db, settings)
    qtbot.addWidget(win)
    cv = win.compatibility_view
    cv.reload_chemicals()
    cv._select_all_and_check()
    assert cv.matrix_table.rowCount() >= 18
    assert cv.matrix_table.columnCount() >= 18


def test_inventory_edit_existing_chemical_and_move_cabinet(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(AppSettings, "save", lambda self, path=None: tmp_path / "settings.json")
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)

    settings = AppSettings(initialized=True, db_path=str(tmp_path / "edit_inv.db"))
    db = init_db(settings.db_path)
    with db.get_session() as session:
        repo = LCSSRepository(session)
        loc1 = repo.create_location("GEMS Lab", "一般櫃A", "第 1 層", "GENERAL")
        loc2 = repo.create_location("GEMS Lab", "腐蝕櫃B", "第 1 層", "CORROSIVE")
        res = ChemResolver().resolve_offline("7647-01-0")
        chem = repo.upsert_chemical(res)
        repo.check_in_item(chemical_id=chem.id, location_id=loc1.id, capacity=1.0, unit="瓶")

    win = MainWindow(db, settings)
    qtbot.addWidget(win)
    iv = win.inventory_view
    assert iv.table.rowCount() == 1

    # Select row -> populates editor and location_combo
    iv.table.selectRow(0)
    assert iv._selected_item_id is not None
    assert iv.location_combo.currentData() == loc1.id

    # Edit fields (including clearing signal_word & GHS pictograms) and move to loc2 without duplicating item
    iv.edit_name_zh.setText("鹽酸 (已更新)")
    iv.edit_signal.setCurrentIndex(0)  # "無" -> None
    for chk in iv.ghs_checks.values():
        chk.setChecked(False)
    iv.location_combo.setCurrentIndex(iv.location_combo.findData(loc2.id))
    iv._on_register_placement()

    assert iv.table.rowCount() == 1
    with db.get_session() as session:
        items = LCSSRepository(session).list_inventory_items()
        assert len(items) == 1
        assert items[0].location_id == loc2.id
        assert items[0].chemical.name_zh == "鹽酸 (已更新)"
        assert items[0].chemical.signal_word is None
        assert items[0].chemical.ghs_pictograms == []


def test_database_browser_dialog_edit_and_delete(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(AppSettings, "save", lambda self, path=None: tmp_path / "settings.json")
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)

    settings = AppSettings(initialized=True, db_path=str(tmp_path / "browser.db"))
    db = init_db(settings.db_path)
    resolver = ChemResolver()
    with db.get_session() as session:
        repo = LCSSRepository(session)
        loc = repo.create_location("Lab", "Cab1", "S1", "GENERAL")
        c1 = repo.upsert_chemical(resolver.resolve_offline("7647-01-0"))
        c2 = repo.upsert_chemical(resolver.resolve_offline("64-17-5"))
        repo.check_in_item(chemical_id=c1.id, location_id=loc.id, capacity=1.0, unit="瓶")
        it2 = repo.check_in_item(chemical_id=c2.id, location_id=loc.id, capacity=1.0, unit="瓶")
        repo.dispose_item(it2.id)  # c2 now has 0 in-stock items (orphaned)

    win = MainWindow(db, settings)
    qtbot.addWidget(win)
    dv = win.database_view
    assert dv.chem_table.rowCount() == 2
    assert dv.item_table.rowCount() == 2
    assert dv.loc_table.rowCount() == 2  # Cab1 + 未分類

    # Filter to 0-stock chemicals -> only c2 (Ethanol) appears, purge it
    dv.orphan_only_chk.setChecked(True)
    assert dv.chem_table.rowCount() == 1
    dv._on_purge_orphans()
    dv.orphan_only_chk.setChecked(False)
    assert dv.chem_table.rowCount() == 1

    # Edit remaining chemical c1 in Chemical Database view
    dv.chem_table.selectRow(0)
    dv.edit_name_zh.setText("鹽酸測試")
    dv._on_save_chemical()

    # Delete remaining chemical permanently
    dv.chem_table.selectRow(0)
    dv._on_delete_chemicals()
    assert dv.chem_table.rowCount() == 0
    assert dv.item_table.rowCount() == 0

    # Manage cabinets in Chemical Database view (add & delete)
    dv.loc_lab_edit.setText("Lab2")
    dv.loc_cab_edit.setText("TestCab")
    dv._on_add_location()
    assert dv.loc_table.rowCount() == 3
    dv.loc_table.selectRow(0)
    dv._on_delete_location()
    assert dv.loc_table.rowCount() == 2


def test_manual_mixture_without_cas_number(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(AppSettings, "save", lambda self, path=None: tmp_path / "settings.json")
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)

    settings = AppSettings(initialized=True, db_path=str(tmp_path / "mix.db"))
    db = init_db(settings.db_path)
    win = MainWindow(db, settings)
    qtbot.addWidget(win)

    iv = win.inventory_view
    iv._clear_form()
    iv.edit_cas.clear()
    iv.edit_name_zh.setText("細胞裂解緩衝液 (混合試劑)")
    iv.edit_name_en.setText("RIPA Lysis Buffer")
    iv.ghs_checks["GHS07"].setChecked(True)
    iv._on_register_placement()

    assert iv.table.rowCount() == 1
    generated_cas = iv.edit_cas.text().strip()
    assert generated_cas.startswith("MIX-")
    with db.get_session() as session:
        chems = LCSSRepository(session).search_chemicals("RIPA")
        assert len(chems) == 1
        assert chems[0].cas_number == generated_cas
        assert chems[0].ghs_pictograms == ["GHS07"]

    from app.core.sds_generator import SDSGenerator
    from app.schemas import SDSPayload
    gen = SDSGenerator()
    mix_sds = SDSPayload(cas_number=generated_cas, name_zh="細胞裂解緩衝液", name_en="RIPA Lysis Buffer")
    html_zh = gen.render_sds_html(mix_sds, language="zh-TW")
    html_en = gen.render_sds_html(mix_sds, language="en")
    assert "內部管理編號" in html_zh
    assert "化學文摘社登記號碼 (CAS No.)" not in html_zh
    assert "Internal Management ID" in html_en

    hcl_sds = ChemResolver().resolve_offline("7647-01-0").sds_payload
    hcl_en_html = gen.render_sds_html(hcl_sds, language="en")
    assert "Skin corrosion/irritation, Category 1" in hcl_en_html
    assert "腐蝕／刺激皮膚物質第 1 級" not in hcl_en_html

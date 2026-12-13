# 勤思實驗室藥品安全管理系統 (GLCSS)
# GEMS Laboratory Chemical Safety System (GLCSS)

[繁體中文](#繁體中文說明) | [English](#english-documentation)

---

<a id="繁體中文說明"></a>
## 繁體中文說明

通用型實驗室藥品安全管理系統（Python + PySide6 + SQLite + 可選配 Ollama），兼顧台灣教學／研究實驗室（含高中至大學分子生物與化學實驗室）之實務管理需求。

### 核心特色
- **藥品庫存與生命週期管理**：化學品主檔（CAS 唯一鍵）與實體庫存瓶（原裝 / 自配分裝）分離，支援階層式櫃位、USB 條碼槍、即期與低庫存提醒。
- **化學品解析與離線快取 (`ChemResolver`)**：CAS 校驗碼驗證、PubChem PUG-REST/PUG-View、台灣勞動部 GHS 查詢與完整本地 H/P 語句繁中／英文對照備援。
- **三層確定性相容性引擎 (`CompatibilityEngine`)**：NOAA CAMEO 反應基團矩陣 + RDKit SMARTS 官能基自動推斷 + SDS 第 10 節交叉比對，支援入庫防呆與 N×N 自由配伍檢查。
- **16 大項中英雙語 SDS 與標籤列印 (`SDSGenerator`)**：Jinja2 + Qt `QPrinter` 原生輸出繁體中文／英文 16 節 SDS PDF、GHS 瓶身標籤與自配試劑標籤（含 PubChem QR Code）。
- **緊急應變流程 (`Emergency Process`)**：結合 SDS 規則庫與可選配 Local LLM（Ollama），產出外洩、皮膚眼睛接觸、吸入誤食與火災反應處置 SOP，並支援 PDF 匯出。
- **Local LLM 輔助與優雅降級 (`LocalLLMService`)**：選配 Ollama（推薦 `gemma4:e2b`）進行雙語翻譯、多廠牌 SDS PDF 彙整與緊急應變流程生成；未安裝時所有核心功能仍 100% 離線正常運作。
- **Windows 安裝引導與首次啟動精靈**：`installer/bootstrap.ps1`、`installer/setup.iss` 與 `ui/setup_wizard.py`。

### 快速開始（開發環境）

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
python main.py
```

### 執行測試

```powershell
pytest
```

### 更新日程（Changelog）

#### 2026-12-13
- **多櫃位藥品清單 PDF 移至「化學品資料庫」**：支援一次勾選多個櫃位合併匯出成單一份列印用化學品清單 PDF。
- **冰箱／冷凍庫相容性規則修正**：非易燃（無 `GHS02`）之生化試劑（如 IPTG、X-Gal、Kanamycin、4-NPB）不再因含醇／醚官能基而被誤判禁止冷藏或冷凍。
- **支援無 CAS No. 混合物與內部管理編號**：藥品登錄支援手動建立無 CAS 編號之混合物（自動產生 `MIX-` 編號），並於 SDS 與瓶身標籤自動改顯示「內部管理編號／Internal Mgmt ID」。
- **英文 SDS 危害分類中譯英**：自動生成之英文版 SDS 現會將第 2 節 GHS 危害分類完整轉換為標準英文敘述。
- **Ollama 多廠牌 SDS 彙整與第 1–2 節編輯升級**：
  - 彙整原廠 SDS 時新增全文正則擷取（`H`/`P`/`GHS` 代碼與警示語）、前後段智慧切片，並於原廠 PDF 僅含圖片圖示時自動由 H-code 與危害分類反推 `GHS01–GHS09` 象形圖。
  - SDS 編輯器「1-3 辨識與製表」分頁新增第 1 節（中／英文品名、其他名稱）與第 2 節（警示語、GHS 圖示代碼、GHS 危害分類、H/P 代碼、其他危害）手動編輯欄位，並與藥品主檔雙向即時同步。
- **補齊完整 GHS Rev. 9 中英文 H/P 代碼對照表**：擴充完整 `H200–H420` 與 `P101–P503`（含組合代碼自動拆解）中英文敘述，預覽與匯出 SDS 時自動補譯舊資料中之裸代碼。
- **硝酸鉛相容性對照修正**：將硝酸鉛（`10099-74-8`）收錄至 CAMEO 對照表（`RG16` 氧化劑），解決與過錳酸鉀（`7722-64-7`）被誤判為不相容的問題。

#### 2026-12-06
- **新增左側欄位「🗄️ 化學品資料庫」分頁**：整合化學品主檔（支援篩選 0 庫存孤立主檔、編輯、永久刪除與一鍵清除）、庫存與歷史紀錄（`IN_STOCK` / `DISPOSED` 查詢與刪除）以及藥品櫃位／層架管理。
- **設定頁面加入 GitHub 超連結**：於更新區塊新增專案首頁外部連結（`https://github.com/Chars1008/lcss-lab-safety`）。
- **相容性 SMARTS 規則與生化粉末優化**：
  - 修正芳香族硝基誤判為 `RG06` 胺類或 `RG16` 強氧化劑的問題，並收錄固體 DNS（`609-99-4`）至 CAMEO 對照表（與無水檸檬酸正確判為相容）。
  - 排除兩性離子緩衝劑（如 MES）與二氯乙醯胺固體藥物（如氯黴素）的溶劑型假警示，並收錄氯黴素、MES、紅黴素與考馬斯亮藍 R-250 至 CAMEO 對照表。
- **藥品登錄與修改修復**：修正編輯現有藥品時無法清空警示語／GHS 圖示的問題，並支援選取現有紀錄後直接更新櫃位而不產生重複項目。
- **解除相容性矩陣 15 項上限**：`N × N` 相容性檢查現支援 2 種以上任意數量化學品批次檢查與渲染優化。
- **櫃位藥品清單 PDF 與預設「未分類」暫存櫃**：新增「匯出櫃位藥品清單 PDF」功能（標題為 `[櫃位名稱] Chemical List`、列印日期與英文表頭／中文品名對照）；自動建立「未分類」暫存櫃供入庫前相容性檢查使用。

#### 2026-11-29
- **相容性檢查精準度修正**：修正 SDS 第 10 節交叉比對中單字元 `"水"` 誤判問題（解決甘油與 DMSO 被誤標為「警示」的假警報）。
- **多廠牌 SDS 智慧彙整**：於 SDS & Labels 頁面新增「Ollama 彙整多廠牌 SDS」功能，可選取多份不同廠商的原廠 SDS PDF，透過 Local LLM 整合為單一最嚴格防護規範之 SDS。
- **安裝程式整合可選 Ollama + `gemma4:e2b`**：Windows 安裝精靈偵測未安裝 Ollama 時提供勾選自動安裝（優先使用 `winget`／原生 `curl.exe` 下載與 TLS 1.2），並自動拉取推薦模型 `gemma4:e2b`。
- **跨語系 Windows 啟動修正**：修正 `installer/launch.vbs` 在非繁中語系 Windows 環境下因 UTF-8 編碼導致的 `800A0401` 編譯錯誤。
- **SDS 語系連動與備份檔名優化**：SDS 顯示、即時預覽與線上擷取預設連動目前中／英文介面語系；匯出完整藥品名單與設定之 JSON 預設檔名改為 `[YYYYMMDD]safetydata.json`。
- **完整英文介面與側邊欄快捷切換**：補齊各分頁英文翻譯，並將中／英介面切換與淺色／深色主題切換按鈕移至左側導覽列下方。

#### 2026-11-28
- **修正強鹼 SDS 第 10 節邏輯矛盾**：改由 CAMEO 相容性矩陣動態推導各反應基團之應避免物質，避免氫氧化鈉、氫氧化鉀等強鹼出現「應避免強鹼」的錯誤提示。

#### 2026-11-27
- **應用程式品牌圖示與名稱更新**：正式定名為 `GEMS Laboratory Chemical Safety System (GLCSS)`，並套用專屬圖示至視窗標題列、工作列、桌面捷徑與 Windows 安裝檔。
- **相容性矩陣誤判修正**：修正 `GHS05`（腐蝕性）不再一概視為強酸，解決 Phenol 與 Ethanol 等相容物質的誤判警示，並優化溶劑間 SDS 第 10 節比對。
- **新增 Emergency Process 分頁**：支援依 SDS 與 Local LLM 生成外洩、接觸、誤食與火災應變 SOP，並可匯出應變 PDF。
- **介面主題、多語系與自訂路徑**：支援即時中／英介面切換、淺色／深色模式切換，以及資料庫、匯出、標籤與原廠 PDF 歸檔路徑設定。
- **啟動體驗與 GitHub 自動更新**：新增 `QSplashScreen` 啟動畫面、修正 `launch.vbs` 視窗隱藏問題、加入系統設定內建 GitHub 線上自動更新與 Inno Setup 解除安裝程式。
- **GHS 圖示、SDS 預覽與標籤升級**：採用標準 GHS01–GHS09 圖示、新增 SDS 即時 HTML 預覽、A6 雙語瓶身標籤（含分子量／分子式與 PubChem QR Code）、中英文品名反查 CAS，以及手動建檔／多欄篩選功能。

#### 2026-11-26
- **Local LLM（Ollama）效能與穩定度優化**：改用逐欄純文字翻譯並停用思考模式（`think: false`）以相容 `gemma4` 等模型，延長讀取逾時至 180 秒，並於 HTTP 500 低顯存時自動降級為 CPU 模式重試。

---

<a id="english-documentation"></a>
## English Documentation

A general-purpose laboratory chemical safety management system (Python + PySide6 + SQLite + optional Ollama), designed for practical teaching and research laboratory workflows (from high school to university molecular biology and chemistry labs).

### Key Features
- **Chemical Registry & Lifecycle Management**: Separates chemical master records (keyed by CAS No.) from physical inventory items (commercial / prepared reagents), supporting hierarchical cabinets/shelves, USB barcode scanners, expiration, and low-stock alerts.
- **Chemical Resolution & Offline Cache (`ChemResolver`)**: CAS checksum validation, PubChem PUG-REST/PUG-View lookup, Taiwan MOL GHS integration, and built-in offline H/P statement dictionaries in both Traditional Chinese and English.
- **Three-Tier Deterministic Compatibility Engine (`CompatibilityEngine`)**: Combines NOAA CAMEO reactive group matrix + RDKit SMARTS functional group inference + SDS Section 10 cross-referencing for safe cabinet check-in and interactive $N \times N$ compatibility matrix checks.
- **Bilingual 16-Section SDS & Label Printing (`SDSGenerator`)**: Renders and exports 16-section SDS PDFs (Traditional Chinese / English), GHS bottle labels, and reagent labels (with scannable PubChem QR codes) via Jinja2 + Qt `QPrinter`.
- **Emergency Process (`Emergency Process`)**: Generates spill, skin/eye contact, inhalation/ingestion, and fire/reactivity emergency SOPs from deterministic SDS rules or optional Local LLM (Ollama), with PDF export.
- **Optional Local LLM with Graceful Degradation (`LocalLLMService`)**: Supports Ollama (recommended model: `gemma4:e2b`) for bilingual SDS translation, multi-vendor SDS PDF consolidation, and emergency SOP generation; 100% of core safety features remain fully functional offline without an LLM.
- **Windows Installer & First-Run Setup Wizard**: `installer/bootstrap.ps1`, `installer/setup.iss`, and `ui/setup_wizard.py`.

### Quick Start (Development)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
python main.py
```

### Running Tests

```powershell
pytest
```

### Changelog

#### 2026-12-13
- **Multi-Cabinet Chemical List PDF in Chemical Database**: Moved printable chemical list PDF export to the Chemical Database view with multi-cabinet selection to export multiple cabinets into one combined PDF.
- **Refrigerator / Freezer Suitability Fix**: Prevented non-flammable (non-`GHS02`) biochemical reagents (e.g., IPTG, X-Gal, Kanamycin, 4-NPB) from triggering false flammable-in-fridge/freezer alerts.
- **Mixture Support Without CAS No. (`MIX-` ID)**: Enabled manual registration of mixtures without a CAS number (auto-generating a `MIX-` ID) and displayed `Internal Mgmt ID` (`內部管理編號`) instead of `CAS No.` on SDSs and bottle labels for mixtures.
- **English GHS Classification Translation**: Auto-generated English SDSs now translate Section 2 GHS Classification categories into standard English.
- **Multi-Vendor SDS Consolidation & Section 1–2 Editor Upgrades**:
  - Upgraded `consolidate_supplier_sds` with full-text deterministic regex extraction (`H`/`P`/`GHS` codes & signal word), head+tail slicing, and automatic `GHS01–GHS09` pictogram inference from H-codes and classifications when vendor PDFs embed pictograms only as images.
  - Added manual editing fields in SDS Tab 1 for Section 1 (Chemical Name ZH/EN, Other Names) and Section 2 (Signal Word, GHS Pictograms, GHS Classifications, H-codes, P-codes, Other Hazards), with bidirectional synchronization between the Chemical master table and `sds_json`.
- **Complete GHS Rev. 9 Bilingual H/P Dictionaries**: Expanded `ghs_hp_zh_tw.json` and `ghs_hp_en.json` to full `H200–H420` and `P101–P503` coverage with `+` combined-code fallback and live re-translation of legacy bare codes during SDS rendering.
- **Lead(II) Nitrate CAMEO Mapping**: Added Lead(II) nitrate (`10099-74-8`) as `RG16` (Oxidizer) in `cameo_cas_map.json`, preventing false incompatibility with Potassium permanganate (`7722-64-7`).

#### 2026-12-06
- **New Sidebar "🗄️ Chemical Database" View**: Added a dedicated sidebar view to browse, edit, permanently delete, and purge orphaned (0-stock) Chemical master records, manage `IN_STOCK`/`DISPOSED` inventory history, and add/edit/delete storage cabinets & shelves.
- **GitHub Repository Link in Settings**: Added a clickable hyperlink to `https://github.com/Chars1008/lcss-lab-safety` in the Settings update section.
- **Compatibility SMARTS & Biochemical Powder Refinements**:
  - Fixed SMARTS misclassification of aromatic nitro groups as `RG06` (Amines) or `RG16` (Strong Oxidizers), and added solid DNS (`609-99-4`) to the CAMEO map (now compatible with anhydrous citric acid).
  - Excluded zwitterionic buffers (e.g., MES) from `RG06` and halo-amide solids (e.g., Chloramphenicol) from `RG13`, and added Chloramphenicol, MES, Erythromycin, and Coomassie Brilliant Blue R-250 to the CAMEO map.
- **Registry Edit & Placement Update Fix**: Fixed clearing `signal_word` / GHS pictograms on existing chemicals and updated placement moves in-place instead of creating duplicate inventory items.
- **Removed 15-Chemical Limit in Compatibility Matrix**: The $N \times N$ compatibility matrix now supports checking any $N \ge 2$ chemicals with batch table rendering.
- **Printable Cabinet Chemical List PDF & Default `未分類` Staging Cabinet**: Added printable A4 `[Cabinet] Chemical List` PDF export (with print date and English headers alongside Chinese chemical names) and automatic creation of the default `未分類` staging cabinet for pre-storage compatibility checks.

#### 2026-11-29
- **Compatibility Precision Fix**: Replaced single-character `"水"` substring matching in SDS Section 10 cross-referencing to prevent false-positive `CAUTION` alerts (resolving Glycerol + DMSO false warning).
- **Multi-Vendor SDS Consolidation**: Added "Ollama Merge Vendor SDS" in SDS & Labels to consolidate multiple supplier SDS PDFs for a chemical into a single unified SDS adopting the most protective safety requirements.
- **Optional Ollama + `gemma4:e2b` in Windows Installer**: Inno Setup installer now detects whether Ollama is installed and offers an optional task to automatically install Ollama (via `winget` / native `curl.exe` with TLS 1.2) and pull `gemma4:e2b`.
- **Cross-Locale Windows Launch Fix**: Converted non-ASCII message in `installer/launch.vbs` to pure ASCII to eliminate VBScript compilation error `800A0401` on non-Traditional-Chinese Windows locales.
- **SDS Language Sync & Dated Backup Filename**: Synchronized SDS form display, live preview, and online resolution language with the active UI language; updated JSON backup default filename to `[YYYYMMDD]safetydata.json`.
- **Complete English UI & Sidebar Quick Toggles**: Completed English localization across all views and moved Language (`zh-TW`/`en`) and Theme (`light`/`dark`) toggle buttons to the bottom of the left sidebar.

#### 2026-11-28
- **Fixed Strong-Base SDS Section 10 Self-Contradiction**: Derived Section 10 incompatible materials dynamically from the CAMEO matrix so strong bases like NaOH and KOH no longer warn against strong bases.

#### 2026-11-27
- **Application Branding & Icon Update**: Renamed to `GEMS Laboratory Chemical Safety System (GLCSS)` and applied custom application icon across window title bar, taskbar, desktop shortcuts, and Windows installer.
- **Compatibility Matrix False-Positive Fixes**: Prevented `GHS05` (corrosive) from being treated as strong acid (fixing Phenol + Ethanol false caution) and refined solvent-to-solvent SDS Section 10 checks.
- **New Emergency Process Tab**: Added dedicated Emergency Process view generating spill, contact, ingestion/inhalation, and fire SOPs with PDF export.
- **Themes, Bilingual UI & Custom Storage Paths**: Added live `en`/`zh-TW` switching, light/dark themes, and configurable paths for database, exports, labels, and supplier PDFs.
- **Startup UX & GitHub Auto-Updater**: Added immediate `QSplashScreen`, fixed hidden Qt window in `launch.vbs`, and added in-app GitHub auto-update + Inno Setup uninstaller.
- **GHS Pictograms, Live SDS Preview & Label Upgrades**: Integrated standard GHS01–GHS09 pictograms, live HTML SDS preview, A6 bilingual bottle labels (with formula, MW, and PubChem QR code), name-to-CAS lookup, manual chemical entry, and multi-column inventory filters.

#### 2026-11-26
- **Local LLM (Ollama) Stability & Performance**: Switched to per-field plain-text translation with `think: false` for `gemma4` compatibility, increased read timeout to 180s, and added automatic CPU fallback (`num_gpu: 0`) on HTTP 500 low-VRAM errors.

# 勤思實驗室藥品安全管理系統(GLCSS) — GEMS Laboratory Chemical Safety System

通用型實驗室藥品安全管理系統（Python + PySide6 + SQLite + 可選配 Ollama），兼顧台灣教學／研究實驗室（含高中至大學分子生物與化學實驗室）之實務管理需求。

## 核心特色
- **藥品庫存與生命週期管理**：化學品主檔（CAS 唯一鍵）與實體庫存瓶（原裝 / 自配分裝）分離，支援階層式櫃位、USB 條碼槍、即期與低庫存提醒。
- **化學品解析與離線快取 (`ChemResolver`)**：CAS 校驗碼驗證、PubChem PUG-REST/PUG-View、台灣勞動部 GHS 查詢與完整本地 H/P 語句繁中／英文對照備援。
- **三層確定性相容性引擎 (`CompatibilityEngine`)**：NOAA CAMEO 反應基團矩陣 + RDKit SMARTS 官能基自動推斷 + SDS 第 10 節交叉比對，支援入庫防呆與 N×N 自由配伍檢查。
- **16 大項中英雙語 SDS 與標籤列印 (`SDSGenerator`)**：Jinja2 + Qt `QPrinter` 原生輸出繁體中文／英文 16 節 SDS PDF、GHS 瓶身標籤與自配試劑標籤（含 PubChem QR Code）。
- **緊急應變流程 (`Emergency Process`)**：結合 SDS 規則庫與可選配 Local LLM（Ollama），產出外洩、皮膚眼睛接觸、吸入誤食與火災反應處置 SOP，並支援 PDF 匯出。
- **Local LLM 輔助與優雅降級 (`LocalLLMService`)**：選配 Ollama（推薦 `gemma4:e2b`）進行雙語翻譯、多廠牌 SDS PDF 彙整與緊急應變流程生成；未安裝時所有核心功能仍 100% 離線正常運作。
- **Windows 安裝引導與首次啟動精靈**：`installer/bootstrap.ps1`、`installer/setup.iss` 與 `ui/setup_wizard.py`。

## 快速開始（開發環境）

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
python main.py
```

## 執行測試

```powershell
pytest
```

## 更新日程（Changelog）

### 2026-11-29
- **相容性檢查精準度修正**：修正 SDS 第 10 節交叉比對中單字元 `"水"` 誤判問題（解決甘油與 DMSO 被誤標為「警示」的假警報）。
- **多廠牌 SDS 智慧彙整**：於 SDS & Labels 頁面新增「Ollama 彙整多廠牌 SDS」功能，可選取多份不同廠商的原廠 SDS PDF，透過 Local LLM 整合為單一最嚴格防護規範之 SDS。
- **安裝程式整合可選 Ollama + `gemma4:e2b`**：Windows 安裝精靈偵測未安裝 Ollama 時提供勾選自動安裝（優先使用 `winget`／原生 `curl.exe` 下載與 TLS 1.2），並自動拉取推薦模型 `gemma4:e2b`。
- **跨語系 Windows 啟動修正**：修正 `installer/launch.vbs` 在非繁中語系 Windows 環境下因 UTF-8 編碼導致的 `800A0401` 編譯錯誤。
- **SDS 語系連動與備份檔名優化**：SDS 顯示、即時預覽與線上擷取預設連動目前中／英文介面語系；匯出完整藥品名單與設定之 JSON 預設檔名改為 `[YYYYMMDD]safetydata.json`。
- **完整英文介面與側邊欄快捷切換**：補齊各分頁英文翻譯，並將中／英介面切換與淺色／深色主題切換按鈕移至左側導覽列下方。

### 2026-11-28
- **修正強鹼 SDS 第 10 節邏輯矛盾**：改由 CAMEO 相容性矩陣動態推導各反應基團之應避免物質，避免氫氧化鈉、氫氧化鉀等強鹼出現「應避免強鹼」的錯誤提示。

### 2026-11-27
- **應用程式品牌圖示與名稱更新**：正式定名為 `GEMS Laboratory Chemical Safety System (GLCSS)`，並套用專屬圖示至視窗標題列、工作列、桌面捷徑與 Windows 安裝檔。
- **相容性矩陣誤判修正**：修正 `GHS05`（腐蝕性）不再一概視為強酸，解決 Phenol 與 Ethanol 等相容物質的誤判警示，並優化溶劑間 SDS 第 10 節比對。
- **新增 Emergency Process 分頁**：支援依 SDS 與 Local LLM 生成外洩、接觸、誤食與火災應變 SOP，並可匯出應變 PDF。
- **介面主題、多語系與自訂路徑**：支援即時中／英介面切換、淺色／深色模式切換，以及資料庫、匯出、標籤與原廠 PDF 歸檔路徑設定。
- **啟動體驗與 GitHub 自動更新**：新增 `QSplashScreen` 啟動畫面、修正 `launch.vbs` 視窗隱藏問題、加入系統設定內建 GitHub 線上自動更新與 Inno Setup 解除安裝程式。
- **GHS 圖示、SDS 預覽與標籤升級**：採用標準 GHS01–GHS09 圖示、新增 SDS 即時 HTML 預覽、A6 雙語瓶身標籤（含分子量／分子式與 PubChem QR Code）、中英文品名反查 CAS，以及手動建檔／多欄篩選功能。

### 2026-11-26
- **Local LLM（Ollama）效能與穩定度優化**：改用逐欄純文字翻譯並停用思考模式（`think: false`）以相容 `gemma4` 等模型，延長讀取逾時至 180 秒，並於 HTTP 500 低顯存時自動降級為 CPU 模式重試。

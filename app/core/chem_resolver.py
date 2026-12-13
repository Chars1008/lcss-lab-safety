"""Chemical resolver: CAS validation, local cache, PubChem PUG-REST/PUG-View, and TW GHS."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

import httpx
from bs4 import BeautifulSoup

from app.config import DATA_DIR
from app.schemas import ControlLevel, GroupSource, ResolvedChemical, SDSPayload

CAS_PATTERN = re.compile(r"^\d{2,7}-\d{2}-\d$")
H_CODE_PATTERN = re.compile(r"\b(?:EU)?H\d{3}[a-zA-Z]*\b")
P_CODE_PATTERN = re.compile(r"\bP\d{3}(?:\+P\d{3})*\b")


def validate_cas_checksum(cas_number: str) -> bool:
    """Validate CAS Registry Number format and check digit."""
    cas = cas_number.strip()
    if not CAS_PATTERN.match(cas):
        return False
    digits = cas.replace("-", "")
    check_digit = int(digits[-1])
    body = digits[:-1]
    total = sum(int(d) * (idx + 1) for idx, d in enumerate(reversed(body)))
    return (total % 10) == check_digit


H_CLASSIFICATION_MAP: dict[str, str] = {
    "H224": "易燃液體第 1 級",
    "H225": "易燃液體第 2 級",
    "H226": "易燃液體第 3 級",
    "H228": "易燃固體第 1/2 級",
    "H260": "禁水性物質第 1 級",
    "H271": "氧化性液體／固體第 1 級",
    "H272": "氧化性液體／固體第 2/3 級",
    "H290": "金屬腐蝕物第 1 級",
    "H300": "急毒性物質第 1/2 級（吞食）",
    "H301": "急毒性物質第 3 級（吞食）",
    "H302": "急毒性物質第 4 級（吞食）",
    "H304": "吸入性危害物質第 1 級",
    "H310": "急毒性物質第 1/2 級（皮膚）",
    "H311": "急毒性物質第 3 級（皮膚）",
    "H312": "急毒性物質第 4 級（皮膚）",
    "H314": "腐蝕／刺激皮膚物質第 1 級",
    "H315": "腐蝕／刺激皮膚物質第 2 級",
    "H317": "皮膚過敏物質第 1 級",
    "H318": "嚴重損傷／刺激眼睛物質第 1 級",
    "H319": "嚴重損傷／刺激眼睛物質第 2A 級",
    "H330": "急毒性物質第 1/2 級（吸入）",
    "H331": "急毒性物質第 3 級（吸入）",
    "H332": "急毒性物質第 4 級（吸入）",
    "H334": "呼吸道過敏物質第 1 級",
    "H335": "特定標的器官系統毒性物質－單一暴露第 3 級（呼吸道刺激）",
    "H336": "特定標的器官系統毒性物質－單一暴露第 3 級（麻醉效應）",
    "H340": "生殖細胞致突變性物質第 1 級",
    "H341": "生殖細胞致突變性物質第 2 級",
    "H350": "致癌物質第 1 級",
    "H351": "致癌物質第 2 級",
    "H361d": "生殖毒性物質第 2 級（發育）",
    "H361f": "生殖毒性物質第 2 級（生育力）",
    "H370": "特定標的器官系統毒性物質－單一暴露第 1 級",
    "H372": "特定標的器官系統毒性物質－重複暴露第 1 級",
    "H373": "特定標的器官系統毒性物質－重複暴露第 2 級",
    "H400": "水環境之危害物質（急毒性）第 1 級",
    "H410": "水環境之危害物質（慢毒性）第 1 級",
    "H411": "水環境之危害物質（慢毒性）第 2 級",
}

H_CLASSIFICATION_MAP_EN: dict[str, str] = {
    "H224": "Flammable liquids, Category 1",
    "H225": "Flammable liquids, Category 2",
    "H226": "Flammable liquids, Category 3",
    "H228": "Flammable solids, Category 1/2",
    "H260": "Substances and mixtures which, in contact with water, emit flammable gases, Category 1",
    "H271": "Oxidizing liquids/solids, Category 1",
    "H272": "Oxidizing liquids/solids, Category 2/3",
    "H290": "Corrosive to metals, Category 1",
    "H300": "Acute toxicity, Oral, Category 1/2",
    "H301": "Acute toxicity, Oral, Category 3",
    "H302": "Acute toxicity, Oral, Category 4",
    "H304": "Aspiration hazard, Category 1",
    "H310": "Acute toxicity, Dermal, Category 1/2",
    "H311": "Acute toxicity, Dermal, Category 3",
    "H312": "Acute toxicity, Dermal, Category 4",
    "H314": "Skin corrosion/irritation, Category 1",
    "H315": "Skin corrosion/irritation, Category 2",
    "H317": "Skin sensitization, Category 1",
    "H318": "Serious eye damage/eye irritation, Category 1",
    "H319": "Serious eye damage/eye irritation, Category 2A",
    "H330": "Acute toxicity, Inhalation, Category 1/2",
    "H331": "Acute toxicity, Inhalation, Category 3",
    "H332": "Acute toxicity, Inhalation, Category 4",
    "H334": "Respiratory sensitization, Category 1",
    "H335": "Specific target organ toxicity - Single exposure, Category 3 (Respiratory tract irritation)",
    "H336": "Specific target organ toxicity - Single exposure, Category 3 (Narcotic effects)",
    "H340": "Germ cell mutagenicity, Category 1",
    "H341": "Germ cell mutagenicity, Category 2",
    "H350": "Carcinogenicity, Category 1",
    "H351": "Carcinogenicity, Category 2",
    "H361d": "Reproductive toxicity, Category 2 (Developmental)",
    "H361f": "Reproductive toxicity, Category 2 (Fertility)",
    "H370": "Specific target organ toxicity - Single exposure, Category 1",
    "H372": "Specific target organ toxicity - Repeated exposure, Category 1",
    "H373": "Specific target organ toxicity - Repeated exposure, Category 2",
    "H400": "Hazardous to the aquatic environment, Acute, Category 1",
    "H410": "Hazardous to the aquatic environment, Chronic, Category 1",
    "H411": "Hazardous to the aquatic environment, Chronic, Category 2",
}

ZH_TO_EN_CLASSIFICATION: dict[str, str] = {
    zh: H_CLASSIFICATION_MAP_EN[code]
    for code, zh in H_CLASSIFICATION_MAP.items()
    if code in H_CLASSIFICATION_MAP_EN
}


class ChemResolver:
    """Deterministic chemical metadata & GHS resolver with offline fallback."""

    PUBCHEM_REST = "https://pubchem.ncbi.nlm.nih.gov/rest/pug"
    PUBCHEM_VIEW = "https://pubchem.ncbi.nlm.nih.gov/rest/pug_view"
    TW_GHS_SEARCH = "https://ghs.osha.gov.tw/CHT/intro/search.aspx"

    def __init__(self, data_dir: Optional[Path] = None, timeout: float = 15.0) -> None:
        self.data_dir = data_dir or DATA_DIR
        self.timeout = timeout
        self._cas_map: dict[str, dict[str, Any]] = self._load_json("cameo_cas_map.json", {})
        self._cameo_groups: dict[str, dict[str, str]] = self._load_json("cameo_groups.json", {})
        self._cameo_matrix: list[dict[str, Any]] = self._load_json(
            "cameo_matrix.json", {"rules": []}
        ).get("rules", [])
        self._hp_zh: dict[str, dict[str, str]] = self._load_json(
            "ghs_hp_zh_tw.json", {"h_codes": {}, "p_codes": {}}
        )

    def _load_json(self, filename: str, default: Any) -> Any:
        path = self.data_dir / filename
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        return default

    @staticmethod
    def _lookup_hp_code(code: str, table: dict[str, str], joiner: str = "") -> Optional[str]:
        raw = code.strip()
        if not raw:
            return None
        if raw in table:
            return table[raw]
        upper = raw.upper()
        if upper in table:
            return table[upper]
        if "+" in raw:
            parts = [p.strip() for p in raw.split("+") if p.strip()]
            translated = [
                table.get(p) or table.get(p.upper())
                for p in parts
            ]
            if all(translated):
                return joiner.join(t for t in translated if t)
        if len(raw) > 4 and raw[:4].upper() in table:
            return table[raw[:4].upper()]
        return None

    def translate_h_codes(self, h_codes: list[str]) -> list[str]:
        table = self._hp_zh.get("h_codes", {})
        out: list[str] = []
        for code in h_codes:
            desc = self._lookup_hp_code(code, table, joiner="；")
            out.append(f"{code}：{desc}" if desc else code)
        return out

    def translate_p_codes(self, p_codes: list[str]) -> list[str]:
        table = self._hp_zh.get("p_codes", {})
        out: list[str] = []
        for code in p_codes:
            desc = self._lookup_hp_code(code, table, joiner="")
            out.append(f"{code}：{desc}" if desc else code)
        return out

    def lookup_cas_by_name(
        self,
        query: str,
        client: Optional[httpx.Client] = None,
    ) -> list[dict[str, str]]:
        """Search CAS Number by Chinese or English chemical name (offline map + PubChem synonyms)."""
        q = query.strip().lower()
        if not q:
            return []

        matches: list[dict[str, str]] = []
        seen_cas: set[str] = set()
        for cas, entry in self._cas_map.items():
            name_zh = str(entry.get("name_zh", ""))
            name_en = str(entry.get("name_en", ""))
            syns = str((entry.get("sds_extra") or {}).get("synonyms", ""))
            if q in name_zh.lower() or q in name_en.lower() or q in syns.lower():
                matches.append({
                    "cas_number": cas,
                    "name_zh": name_zh,
                    "name_en": name_en,
                    "source": "離線資料庫",
                })
                seen_cas.add(cas)

        if matches:
            return matches

        own_client = client is None
        http = client or httpx.Client(timeout=self.timeout, follow_redirects=True)
        try:
            url = f"{self.PUBCHEM_REST}/compound/name/{query.strip()}/synonyms/JSON"
            resp = http.get(url)
            if resp.status_code == 200:
                infos = resp.json().get("InformationList", {}).get("Information", [])
                for info in infos[:3]:
                    syns_list = info.get("Synonym", [])
                    found_cas = next(
                        (s.strip() for s in syns_list if CAS_PATTERN.match(s.strip()) and validate_cas_checksum(s.strip())),
                        None,
                    )
                    if found_cas and found_cas not in seen_cas:
                        seen_cas.add(found_cas)
                        matches.append({
                            "cas_number": found_cas,
                            "name_zh": "",
                            "name_en": syns_list[0] if syns_list else query.strip(),
                            "source": "PubChem",
                        })
        except (httpx.HTTPError, ValueError):
            pass
        finally:
            if own_client:
                http.close()

        return matches

    def infer_hazard_classifications(self, h_codes: list[str], language: str = "zh-TW") -> list[str]:
        """Derive GHS hazard classifications from H-codes."""
        tbl = H_CLASSIFICATION_MAP_EN if language == "en" else H_CLASSIFICATION_MAP
        classes: list[str] = []
        for code in h_codes:
            label = tbl.get(code)
            if label and label not in classes:
                classes.append(label)
        return classes

    def infer_ghs_pictograms(
        self,
        h_codes: list[str],
        hazard_classifications: Optional[list[str]] = None,
    ) -> list[str]:
        """Infer GHS01-GHS09 pictogram codes from H-codes (with GHS precedence) and classifications."""
        picts: set[str] = set()
        prefixes = {c.strip().upper()[:4] for c in (h_codes or []) if c and len(c.strip()) >= 4}

        if prefixes & {"H200", "H201", "H202", "H203", "H204", "H205", "H240", "H241"}:
            picts.add("GHS01")
        if prefixes & {
            "H220", "H221", "H222", "H223", "H224", "H225", "H226", "H228",
            "H230", "H231", "H232", "H241", "H242", "H250", "H251", "H252", "H260", "H261",
        }:
            picts.add("GHS02")
        if prefixes & {"H270", "H271", "H272"}:
            picts.add("GHS03")
        if prefixes & {"H280", "H281"}:
            picts.add("GHS04")
        if prefixes & {"H290", "H314", "H318"}:
            picts.add("GHS05")
        if prefixes & {"H300", "H301", "H310", "H311", "H330", "H331"}:
            picts.add("GHS06")
        if prefixes & {"H304", "H334", "H340", "H341", "H350", "H351", "H360", "H361", "H370", "H371", "H372", "H373"}:
            picts.add("GHS08")
        if prefixes & {"H400", "H410", "H411"}:
            picts.add("GHS09")

        # GHS07 (Exclamation mark) with standard GHS precedence rules
        if prefixes & {"H317", "H335", "H336"}:
            picts.add("GHS07")
        if (prefixes & {"H302", "H312", "H332"}) and "GHS06" not in picts:
            picts.add("GHS07")
        if (prefixes & {"H315", "H319"}) and "GHS05" not in picts:
            picts.add("GHS07")

        # Fallback keyword inference from hazard classification strings if H-codes are absent
        cls_blob = " ".join(hazard_classifications or []).lower()
        if cls_blob:
            kw_map = [
                ("GHS01", ("explos", "爆炸")),
                ("GHS02", ("flammab", "pyrophoric", "self-heating", "易燃", "自燃", "發火")),
                ("GHS03", ("oxidiz", "氧化")),
                ("GHS04", ("gases under pressure", "compressed gas", "高壓氣體", "加壓氣體")),
                ("GHS05", ("corros", "serious eye damage", "腐蝕", "嚴重損傷眼睛")),
                ("GHS06", ("acute toxicity, category 1", "acute toxicity, category 2", "acute toxicity, category 3", "急毒性物質第1級", "急毒性物質第2級", "急毒性物質第3級", "急毒性物質(吞食) 第1", "急毒性物質(吞食) 第2", "急毒性物質(吞食) 第3")),
                ("GHS08", ("carcinogen", "mutagen", "reproduct", "aspiration", "specific target organ", "respiratory sensit", "致癌", "致突變", "生殖毒性", "特定標的器官", "呼吸道過敏", "吸入性危害")),
                ("GHS09", ("aquatic", "hazardous to the aquatic", "水環境之危害")),
            ]
            for ghs_code, kws in kw_map:
                if any(kw in cls_blob for kw in kws):
                    picts.add(ghs_code)
            if any(kw in cls_blob for kw in ("skin irritation", "eye irritation", "skin sensit", "acute toxicity, category 4", "刺激", "皮膚過敏", "急毒性物質第4級")):
                if "GHS05" not in picts and "GHS06" not in picts:
                    picts.add("GHS07")

        return sorted(picts)

    def _derive_section_10_from_groups(
        self, reactive_groups: list[str], language: str = "zh-TW"
    ) -> tuple[str, str]:
        """Derive non-self-contradictory materials_to_avoid & hazardous_reactions from CAMEO matrix."""
        if not reactive_groups:
            return "", ""
        avoid_names: list[str] = []
        reactions: list[str] = []
        own_set = set(reactive_groups)
        name_key = "name_en" if language == "en" else "name_zh"
        for rule in self._cameo_matrix:
            a, b = rule.get("a"), rule.get("b")
            other = None
            if a in own_set and b not in own_set:
                other = b
            elif b in own_set and a not in own_set:
                other = a
            if other is None:
                continue
            grp_name = self._cameo_groups.get(other, {}).get(name_key, other)
            if grp_name not in avoid_names:
                avoid_names.append(grp_name)
            summary = rule.get("summary", "").strip()
            if summary and summary not in reactions:
                reactions.append(summary)

        avoid_str = "\n".join(f"{i}. {name}" for i, name in enumerate(avoid_names, 1))
        react_str = "\n".join(f"{i}. {r}" for i, r in enumerate(reactions[:5], 1))
        return avoid_str, react_str

    def _build_sds_payload(
        self,
        cas: str,
        name_zh: str,
        name_en: str,
        formula: str,
        mw: Optional[float],
        smiles: str,
        inchikey: str,
        pictograms: list[str],
        signal_word: Optional[str],
        h_codes: list[str],
        p_codes: list[str],
        data_source: str,
        extra: Optional[dict[str, Any]] = None,
        reactive_groups: Optional[list[str]] = None,
        language: str = "zh-TW",
    ) -> SDSPayload:
        classifications = self.infer_hazard_classifications(h_codes)
        avoid_str, react_str = self._derive_section_10_from_groups(
            reactive_groups or [], language=language
        )
        payload_kwargs: dict[str, Any] = {
            "cas_number": cas,
            "name_zh": name_zh,
            "name_en": name_en,
            "formula": formula,
            "molecular_weight": mw,
            "smiles": smiles,
            "inchikey": inchikey,
            "ghs_pictograms": pictograms,
            "signal_word": signal_word,
            "h_codes": h_codes,
            "p_codes": p_codes,
            "h_statements_zh": self.translate_h_codes(h_codes),
            "p_statements_zh": self.translate_p_codes(p_codes),
            "hazard_classifications": classifications,
            "hazard_classification_zh": "；".join(classifications),
            "data_source": data_source,
        }
        if avoid_str:
            payload_kwargs["materials_to_avoid"] = avoid_str
            if language == "en":
                payload_kwargs["section_10_stability_reactivity"] = (
                    f"Stable under normal ambient conditions; avoid contact with: {avoid_str.replace(chr(10), ', ')}"
                )
            else:
                payload_kwargs["section_10_stability_reactivity"] = (
                    f"常溫常壓下安定；應避免接觸：{avoid_str.replace(chr(10), '、')}"
                )
        if react_str:
            payload_kwargs["hazardous_reactions"] = react_str
        payload = SDSPayload(**payload_kwargs)
        if extra:
            valid_updates = {k: v for k, v in extra.items() if hasattr(payload, k)}
            payload = payload.model_copy(update=valid_updates)
        if language == "en":
            from app.core.sds_generator import SDSGenerator

            payload, _, _, _ = SDSGenerator()._prepare_english_sds(payload)
        return payload

    def resolve_offline(self, cas_number: str, language: str = "zh-TW") -> Optional[ResolvedChemical]:
        """Look up chemical in built-in offline CAMEO/GHS dataset."""
        cas = cas_number.strip()
        entry = self._cas_map.get(cas)
        if not entry:
            return None

        h_codes = entry.get("h", [])
        p_codes = entry.get("p", [])
        ctrl_str = entry.get("control", "NORMAL")
        try:
            ctrl = ControlLevel(ctrl_str)
        except ValueError:
            ctrl = ControlLevel.NORMAL

        sds = self._build_sds_payload(
            cas=cas,
            name_zh=entry.get("name_zh", ""),
            name_en=entry.get("name_en", ""),
            formula=entry.get("formula", ""),
            mw=entry.get("mw"),
            smiles=entry.get("smiles", ""),
            inchikey="",
            pictograms=entry.get("ghs", []),
            signal_word=entry.get("signal"),
            h_codes=h_codes,
            p_codes=p_codes,
            data_source="OFFLINE_CAMEO_TW_GHS",
            extra=entry.get("sds_extra"),
            reactive_groups=entry.get("groups", []),
            language=language,
        )
        return ResolvedChemical(
            cas_number=cas,
            name_zh=entry.get("name_zh", ""),
            name_en=entry.get("name_en", ""),
            formula=entry.get("formula", ""),
            molecular_weight=entry.get("mw"),
            smiles=entry.get("smiles", ""),
            ghs_pictograms=entry.get("ghs", []),
            signal_word=entry.get("signal"),
            h_codes=h_codes,
            p_codes=p_codes,
            reactive_groups=entry.get("groups", []),
            group_source=GroupSource.CAMEO_DB,
            control_level=ctrl,
            sds_payload=sds,
            data_source="OFFLINE_CAMEO_TW_GHS",
        )

    def resolve_online(
        self,
        query: str,
        client: Optional[httpx.Client] = None,
        language: str = "zh-TW",
    ) -> Optional[ResolvedChemical]:
        """Resolve chemical by CAS or name via PubChem PUG-REST + PUG-View + TW GHS."""
        q = query.strip()
        if not q:
            return None

        # Check offline seed first if query is a valid CAS
        offline = self.resolve_offline(q, language=language) if validate_cas_checksum(q) else None

        own_client = client is None
        http = client or httpx.Client(timeout=self.timeout, follow_redirects=True)
        try:
            cid, props = self._fetch_pubchem_properties(http, q)
            if cid is None and offline is not None:
                return offline
            if cid is None:
                return None

            ghs_info = self._fetch_pubchem_ghs(http, cid)
            prop_extra = self._fetch_pubchem_properties_and_hazards(http, cid)
            cas = q if validate_cas_checksum(q) else ghs_info.get("cas") or q
            tw_info = self._fetch_tw_ghs(http, cas) if validate_cas_checksum(cas) else {}

            name_en = props.get("Title") or props.get("IUPACName") or (offline.name_en if offline else q)
            name_zh = tw_info.get("name_zh") or (offline.name_zh if offline else "")
            h_codes = sorted(set(ghs_info.get("h_codes", []) + (offline.h_codes if offline else [])))
            p_codes = sorted(set(ghs_info.get("p_codes", []) + (offline.p_codes if offline else [])))
            pictograms = sorted(
                set(ghs_info.get("pictograms", []) + (offline.ghs_pictograms if offline else []))
            )
            signal_word = tw_info.get("signal_word") or ghs_info.get("signal_word") or (
                offline.signal_word if offline else None
            )

            smiles = (
                props.get("CanonicalSMILES")
                or props.get("ConnectivitySMILES")
                or props.get("IsomericSMILES")
                or (offline.smiles if offline else "")
            )
            mw_raw = props.get("MolecularWeight")
            try:
                mw = float(mw_raw) if mw_raw is not None else (offline.molecular_weight if offline else None)
            except (TypeError, ValueError):
                mw = offline.molecular_weight if offline else None

            offline_extra = self._cas_map.get(cas, {}).get("sds_extra") if validate_cas_checksum(cas) else None
            merged_extra = {**prop_extra, **(offline_extra or {})}
            sds = self._build_sds_payload(
                cas=cas,
                name_zh=name_zh,
                name_en=name_en,
                formula=props.get("MolecularFormula", offline.formula if offline else ""),
                mw=mw,
                smiles=smiles,
                inchikey=props.get("InChIKey", ""),
                pictograms=pictograms,
                signal_word=signal_word,
                h_codes=h_codes,
                p_codes=p_codes,
                data_source="PUBCHEM_TW_GHS",
                extra=merged_extra,
                reactive_groups=offline.reactive_groups if offline else [],
                language=language,
            )
            return ResolvedChemical(
                cas_number=cas,
                name_zh=name_zh,
                name_en=name_en,
                formula=sds.formula,
                molecular_weight=mw,
                smiles=smiles,
                inchikey=sds.inchikey,
                ghs_pictograms=pictograms,
                signal_word=signal_word,
                h_codes=h_codes,
                p_codes=p_codes,
                reactive_groups=offline.reactive_groups if offline else [],
                group_source=offline.group_source if offline else GroupSource.MANUAL,
                control_level=offline.control_level if offline else ControlLevel.NORMAL,
                sds_payload=sds,
                data_source="PUBCHEM_TW_GHS",
            )
        finally:
            if own_client:
                http.close()

    def _fetch_pubchem_properties(
        self, http: httpx.Client, identifier: str
    ) -> tuple[Optional[int], dict[str, Any]]:
        url = (
            f"{self.PUBCHEM_REST}/compound/name/{identifier}/property/"
            "MolecularFormula,MolecularWeight,CanonicalSMILES,InChIKey,IUPACName,Title/JSON"
        )
        try:
            resp = http.get(url)
            if resp.status_code != 200:
                return None, {}
            data = resp.json()
            props_list = data.get("PropertyTable", {}).get("Properties", [])
            if not props_list:
                return None, {}
            first = props_list[0]
            return first.get("CID"), first
        except (httpx.HTTPError, ValueError):
            return None, {}

    def _fetch_pubchem_ghs(self, http: httpx.Client, cid: int) -> dict[str, Any]:
        url = f"{self.PUBCHEM_VIEW}/data/compound/{cid}/JSON?heading=GHS+Classification"
        result: dict[str, Any] = {"pictograms": [], "h_codes": [], "p_codes": [], "signal_word": None}
        try:
            resp = http.get(url)
            if resp.status_code != 200:
                return result
            text = resp.text
            # Extract GHS01-GHS09
            picts = sorted(set(re.findall(r"GHS0[1-9]", text)))
            h_codes = sorted(set(H_CODE_PATTERN.findall(text)))
            p_codes = sorted(set(P_CODE_PATTERN.findall(text)))
            signal: Optional[str] = None
            if '"Danger"' in text or "Danger" in text:
                signal = "危險"
            elif '"Warning"' in text or "Warning" in text:
                signal = "警告"
            result.update(
                pictograms=picts,
                h_codes=h_codes,
                p_codes=p_codes,
                signal_word=signal,
            )
            return result
        except (httpx.HTTPError, ValueError):
            return result

    def _extract_pug_view_sections(self, sections: list[dict[str, Any]], out: dict[str, list[str]]) -> None:
        """Recursively flatten PubChem PUG-View TOCHeading -> string values."""
        for sec in sections:
            heading = sec.get("TOCHeading", "")
            vals: list[str] = []
            for inf in sec.get("Information", []):
                val = inf.get("Value", {})
                for swm in val.get("StringWithMarkup", []):
                    s = swm.get("String", "").strip()
                    if s:
                        vals.append(s)
                nums = val.get("Number", [])
                unit = val.get("Unit", "")
                if nums:
                    vals.append(f"{nums[0]} {unit}".strip())
            if heading and vals:
                out.setdefault(heading, []).extend(vals)
            self._extract_pug_view_sections(sec.get("Section", []), out)

    def _fetch_pubchem_properties_and_hazards(self, http: httpx.Client, cid: int) -> dict[str, Any]:
        """Fetch experimental physical properties and safety hazards from PubChem PUG-View."""
        collected: dict[str, list[str]] = {}
        for heading in ("Chemical+and+Physical+Properties", "Safety+and+Hazards"):
            url = f"{self.PUBCHEM_VIEW}/data/compound/{cid}/JSON?heading={heading}"
            try:
                resp = http.get(url)
                if resp.status_code == 200:
                    data = resp.json()
                    self._extract_pug_view_sections(
                        data.get("Record", {}).get("Section", []), collected
                    )
            except (httpx.HTTPError, ValueError):
                continue

        extra: dict[str, Any] = {}
        heading_map = {
            "Physical Description": "phys_appearance",
            "Color/Form": "phys_appearance",
            "Odor": "phys_odor",
            "Melting Point": "phys_melting_point",
            "Boiling Point": "phys_boiling_point",
            "Flash Point": "phys_flash_point",
            "Density": "phys_density",
            "Solubility": "phys_solubility",
            "Vapor Pressure": "phys_vapor_pressure",
            "Vapor Density": "phys_vapor_density",
            "LogP": "phys_log_kow",
            "XLogP3": "phys_log_kow",
            "Autoignition Temperature": "phys_autoignition_temp",
        }
        for toc_key, sds_field in heading_map.items():
            if toc_key in collected and sds_field not in extra:
                extra[sds_field] = "；".join(collected[toc_key][:2])

        if "Hazards Summary" in collected:
            summary = " ".join(collected["Hazards Summary"][:2])
            extra["fire_special_hazards"] = summary
            extra["first_aid_symptoms"] = summary

        if "Fire Fighting" in collected:
            extra["fire_procedures"] = "\n".join(collected["Fire Fighting"][:3])

        chem_classes = " ".join(collected.get("Chemical Classes", []))
        if "Explosive" in chem_classes or "explosive when dry" in " ".join(
            collected.get("Hazards Summary", [])
        ).lower():
            extra["other_hazards"] = f"PubChem 危害類別：{chem_classes or '具爆炸性風險（乾燥或受熱時須特別注意）'}"

        return extra

    def _fetch_tw_ghs(self, http: httpx.Client, cas_number: str) -> dict[str, Any]:
        """Best-effort parser for Taiwan OSHA GHS website; never raises on layout changes."""
        try:
            resp = http.get(self.TW_GHS_SEARCH, params={"cas": cas_number})
            if resp.status_code != 200:
                return {}
            soup = BeautifulSoup(resp.text, "lxml")
            title_el = soup.select_one(".chem-name-zh, #lblChemNameZh, td.name-zh")
            name_zh = title_el.get_text(strip=True) if title_el else ""
            signal_el = soup.select_one(".signal-word, #lblSignalWord")
            signal_word = signal_el.get_text(strip=True) if signal_el else None
            return {"name_zh": name_zh, "signal_word": signal_word}
        except Exception:
            return {}

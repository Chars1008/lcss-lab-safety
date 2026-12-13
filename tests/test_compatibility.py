"""Tests for CompatibilityEngine including mandatory safety cases & RDKit SMARTS inference."""

from app.core.compatibility import CompatibilityEngine
from app.schemas import CabinetType, CompatibilityLevel, GroupSource


def test_bleach_plus_hcl_must_be_incompatible_toxic_gas():
    engine = CompatibilityEngine()
    bleach = {"cas_number": "7681-52-9", "name_zh": "次氯酸鈉"}
    hcl = {"cas_number": "7647-01-0", "name_zh": "鹽酸"}

    issue = engine.check_pair(bleach, hcl)
    assert issue.level == CompatibilityLevel.INCOMPATIBLE
    assert "TOXIC_GAS" in issue.hazards


def test_nitric_acid_plus_ethanol_must_be_incompatible_fire_explosion():
    engine = CompatibilityEngine()
    nitric = {"cas_number": "7697-37-2", "name_zh": "濃硝酸"}
    ethanol = {"cas_number": "64-17-5", "name_zh": "乙醇"}

    issue = engine.check_pair(nitric, ethanol)
    assert issue.level == CompatibilityLevel.INCOMPATIBLE
    assert any(h in issue.hazards for h in ("FIRE", "EXPLOSION"))


def test_unknown_cas_with_peroxide_and_azide_smiles_triggers_rdkit_smarts():
    engine = CompatibilityEngine()
    # Unknown CAS, tert-butyl hydroperoxide SMILES
    groups_p, src_p, _ = engine.classify_reactive_groups("999999-99-9", smiles="CC(C)(C)OO")
    assert src_p == GroupSource.RDKIT_INFERRED
    assert "RG17" in groups_p

    # Unknown CAS, ethyl azide SMILES
    groups_a, src_a, _ = engine.classify_reactive_groups("888888-88-8", smiles="CCN=[N+]=[N-]")
    assert src_a == GroupSource.RDKIT_INFERRED
    assert "RG07" in groups_a

    # Pairing unknown azide with HCl must trigger INCOMPATIBLE
    issue = engine.check_pair(
        {"cas_number": "888888-88-8", "name_zh": "未知疊氮物", "smiles": "CCN=[N+]=[N-]"},
        {"cas_number": "7647-01-0", "name_zh": "鹽酸"},
    )
    assert issue.level == CompatibilityLevel.INCOMPATIBLE
    assert "TOXIC_GAS" in issue.hazards


def test_cabinet_suitability_rejects_flammable_in_standard_fridge():
    engine = CompatibilityEngine()
    res = engine.check_cabinet_suitability(["GHS02"], ["RG04"], CabinetType.FRIDGE_4C)
    assert res.compatible is False
    assert res.level == CompatibilityLevel.INCOMPATIBLE


def test_sds_section_10_cross_check_catches_cameo_blind_spot():
    engine = CompatibilityEngine()
    # DMSO (67-68-5) is RG20 in CAMEO, but its SDS Section 10 warns against strong oxidizers
    dmso = {
        "cas_number": "67-68-5",
        "name_zh": "二甲基亞碸 (DMSO)",
        "sds_json": {"materials_to_avoid": "強氧化劑、醯氯、強酸"},
    }
    kmno4 = {
        "cas_number": "7722-64-7",
        "name_zh": "過錳酸鉀",
        "ghs_pictograms": ["GHS03"],
    }
    issue = engine.check_pair(dmso, kmno4)
    assert issue.level == CompatibilityLevel.CAUTION
    assert "SDS_INCOMPATIBLE" in issue.hazards
    assert "SDS 第 10 節" in issue.summary_zh


def test_phenol_plus_ethanol_must_be_compatible():
    from app.core.chem_resolver import ChemResolver
    engine = CompatibilityEngine()
    resolver = ChemResolver()
    phenol = resolver.resolve_offline("108-95-2")
    ethanol = resolver.resolve_offline("64-17-5")
    assert phenol is not None and ethanol is not None

    issue = engine.check_pair(
        {
            "cas_number": phenol.cas_number,
            "name_zh": phenol.name_zh,
            "ghs_pictograms": phenol.ghs_pictograms,
            "sds_json": phenol.sds_payload.model_dump(),
        },
        {
            "cas_number": ethanol.cas_number,
            "name_zh": ethanol.name_zh,
            "ghs_pictograms": ethanol.ghs_pictograms,
            "sds_json": ethanol.sds_payload.model_dump(),
        },
    )
    assert issue.level == CompatibilityLevel.COMPATIBLE


def test_glycerol_plus_dmso_must_be_compatible():
    from app.core.chem_resolver import ChemResolver
    engine = CompatibilityEngine()
    resolver = ChemResolver()
    glycerol = resolver.resolve_offline("56-81-5")
    dmso = resolver.resolve_offline("67-68-5")
    assert glycerol is not None and dmso is not None

    issue = engine.check_pair(
        {
            "cas_number": glycerol.cas_number,
            "name_zh": glycerol.name_zh,
            "ghs_pictograms": glycerol.ghs_pictograms,
            "sds_json": glycerol.sds_payload.model_dump(),
        },
        {
            "cas_number": dmso.cas_number,
            "name_zh": dmso.name_zh,
            "ghs_pictograms": dmso.ghs_pictograms,
            "sds_json": dmso.sds_payload.model_dump(),
        },
    )
    assert issue.level == CompatibilityLevel.COMPATIBLE


def test_citric_acid_plus_solid_dns_must_be_compatible():
    from app.core.chem_resolver import ChemResolver
    engine = CompatibilityEngine()

    # Verify SMARTS fallback does NOT misclassify aromatic nitro as Amine (RG06) or Strong Oxidizer (RG16)
    smarts_groups, _, _ = engine.classify_reactive_groups(
        "", "C1=C(C=C(C(=C1C(=O)O)O)[N+](=O)[O-])[N+](=O)[O-]"
    )
    assert "RG06" not in smarts_groups
    assert "RG16" not in smarts_groups
    assert set(smarts_groups) == {"RG03", "RG18"}

    resolver = ChemResolver()
    citric = resolver.resolve_offline("77-92-9")
    dns = resolver.resolve_offline("609-99-4")
    assert citric is not None and dns is not None

    issue = engine.check_pair(
        {
            "cas_number": citric.cas_number,
            "name_zh": citric.name_zh,
            "ghs_pictograms": citric.ghs_pictograms,
            "sds_json": citric.sds_payload.model_dump(),
        },
        {
            "cas_number": dns.cas_number,
            "name_zh": dns.name_zh,
            "ghs_pictograms": dns.ghs_pictograms,
            "sds_json": dns.sds_payload.model_dump(),
        },
    )
    assert issue.level == CompatibilityLevel.COMPATIBLE


def test_chloramphenicol_compatible_with_mes_erythromycin_coomassie():
    from app.core.chem_resolver import ChemResolver
    engine = CompatibilityEngine()

    # Verify SMARTS fallback excludes dichloroacetamide from RG13 and zwitterionic MES from RG06
    chl_smarts, _, _ = engine.classify_reactive_groups("", "C1=CC(=CC=C1C(C(CO)NC(=O)C(Cl)Cl)O)[N+](=O)[O-]")
    assert "RG13" not in chl_smarts
    mes_smarts, _, _ = engine.classify_reactive_groups("", "C1COCCN1CCS(=O)(=O)O")
    assert "RG06" not in mes_smarts
    # Real halogenated solvent (chloroform) still matches RG13
    chcl3_smarts, _, _ = engine.classify_reactive_groups("", "ClC(Cl)Cl")
    assert "RG13" in chcl3_smarts

    resolver = ChemResolver()
    chl = resolver.resolve_offline("56-75-7")
    assert chl is not None
    for other_cas in ("4432-31-9", "114-07-8", "6104-59-2"):
        other = resolver.resolve_offline(other_cas)
        assert other is not None
        issue = engine.check_pair(
            {
                "cas_number": chl.cas_number,
                "name_zh": chl.name_zh,
                "ghs_pictograms": chl.ghs_pictograms,
                "sds_json": chl.sds_payload.model_dump(),
            },
            {
                "cas_number": other.cas_number,
                "name_zh": other.name_zh,
                "ghs_pictograms": other.ghs_pictograms,
                "sds_json": other.sds_payload.model_dump(),
            },
        )
        assert issue.level == CompatibilityLevel.COMPATIBLE


def test_non_flammable_biochem_reagents_allowed_in_fridge_and_freezer():
    engine = CompatibilityEngine()
    # IPTG (RG04, RG12), X-Gal (RG04, RG12), Kanamycin (RG04, RG12, RG06), 4-NPB (RG11, RG12)
    cases = [
        (["GHS07"], ["RG04", "RG12"]),
        (["GHS08", "GHS09"], ["RG04", "RG12", "RG06"]),
        (["GHS07"], ["RG11", "RG12"]),
    ]
    for ghs, groups in cases:
        for cab in (CabinetType.FRIDGE_4C, CabinetType.FREEZER_M20):
            res = engine.check_cabinet_suitability(ghs, groups, cab)
            assert res.compatible is True
            assert res.level == CompatibilityLevel.COMPATIBLE


def test_lead_nitrate_and_potassium_permanganate_compatible():
    from app.core.chem_resolver import ChemResolver

    engine = CompatibilityEngine()
    resolver = ChemResolver()
    pb = resolver.resolve_offline("10099-74-8")
    kmn = resolver.resolve_offline("7722-64-7")
    assert pb is not None and kmn is not None
    assert pb.reactive_groups == ["RG16"]

    # Even if a legacy DB row still had stale stored RG06, CAMEO CAS map must override it
    issue = engine.check_pair(
        {
            "cas_number": pb.cas_number,
            "name_zh": pb.name_zh,
            "reactive_groups": ["RG06", "RG16"],
            "ghs_pictograms": pb.ghs_pictograms,
            "sds_json": pb.sds_payload.model_dump(),
        },
        {
            "cas_number": kmn.cas_number,
            "name_zh": kmn.name_zh,
            "reactive_groups": kmn.reactive_groups,
            "ghs_pictograms": kmn.ghs_pictograms,
            "sds_json": kmn.sds_payload.model_dump(),
        },
    )
    assert issue.level == CompatibilityLevel.COMPATIBLE

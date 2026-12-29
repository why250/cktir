"""Unit and integration tests for Experiment D (Multi-Turn Hierarchical ECO & 3-Arm Evaluator)."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

from benchmarks.spice_vs_cktir.exp_d_multiturn_hier import (
    annotate_spice_with_constraints,
    apply_cktir_patch,
    build_serdes_eco_suites,
    check_constraints,
    count_cross_module_regressions,
    detect_comment_drift,
    lint_hierarchy,
    run_experiment_d,
    run_experiment_d_dry_run_stats,
    set_elem_param,
    set_elem_pin,
)
from benchmarks.spice_vs_cktir.llm_providers import LlmProvider, LlmResponse
from benchmarks.spice_vs_cktir.run_all import main
from cktir.import_spice import import_spice_text


class _OracleTestProvider(LlmProvider):
    """Deterministic test provider emitting exact golden local patches for all 3 arms × 23 turns."""

    name = "mock_oracle"

    def __init__(self, *, update_comments: bool = True) -> None:
        self.model = "oracle-v1"
        self.update_comments = update_comments

    def complete(self, system: str, messages: list[dict[str, str]], *, temperature: float = 0.0) -> LlmResponse:
        user = messages[-1]["content"]
        m = re.search(r"Circuit:\s*(\S+)\s*\|\s*Turn\s*(\d+)/", user)
        assert m, f"Missing header in prompt: {user[:120]}"
        cid, turn = m.group(1), int(m.group(2))
        is_cktir = "CktIR Tier-1 Hierarchy Index" in user
        is_annotated = "* @match " in user

        if is_cktir:
            ops = _GOLDEN_CKTIR_OPS[(cid, turn)]
            text = "```json\n" + json.dumps(ops, indent=2) + "\n```"
        else:
            patch = copy.deepcopy(_GOLDEN_SPICE_PATCHES[(cid, turn)])
            if is_annotated and self.update_comments and (cid, turn) in _GOLDEN_COMMENT_UPDATES:
                patch["comment_updates"] = _GOLDEN_COMMENT_UPDATES[(cid, turn)]
            text = "```json\n" + json.dumps(patch, indent=2) + "\n```"
        return LlmResponse(text=text, prompt_tokens=len(system + user) // 4, completion_tokens=len(text) // 4)


_GOLDEN_CKTIR_OPS: dict[tuple[str, int], list[dict[str, str]]] = {
    ("serdes_bias_v2", 1): [
        {"op": "set_param", "module": "serdes_bias_cp_v2", "ref": "Xdn", "param": "w", "value": "8"},
        {"op": "set_param", "module": "serdes_bias_cp_v2", "ref": "Xmn", "param": "w", "value": "8"},
    ],
    ("serdes_bias_v2", 2): [
        {"op": "rename_net", "module": "serdes_bias_top_v2", "old_net": "vgi", "new_net": "vgi_main"},
    ],
    ("serdes_bias_v2", 3): [
        {"op": "set_param", "module": "serdes_bias_cml_v2", "ref": "Xd", "param": "w", "value": "6"},
    ],
    ("serdes_bias_v2", 4): [
        {"op": "set_param", "module": "serdes_bias_cp_v2", "ref": "Xdp", "param": "w", "value": "32"},
    ],
    ("serdes_bias_v2", 5): [
        {"op": "set_param", "module": "serdes_bg_fcota_v2", "ref": "Xfb", "param": "w", "value": "{wf}"},
        {"op": "set_pin", "module": "serdes_bg_fcota_v2", "ref": "Xnca", "pin": "P4", "net": "vss"},
        {"op": "set_pin", "module": "serdes_ref_pbuf_v2", "ref": "Xg9", "pin": "en", "net": "s9"},
    ],
    ("serdes_tx_sst_driver_5g_v6", 1): [
        {"op": "set_param", "module": "sst_slice_unit_5g_v6", "ref": "Xu1p", "param": "wn", "value": "2.0"},
        {"op": "set_param", "module": "sst_slice_unit_5g_v6", "ref": "Xu1p", "param": "wp", "value": "5.6"},
        {"op": "set_param", "module": "sst_slice_unit_5g_v6", "ref": "Xu1n", "param": "wn", "value": "2.0"},
        {"op": "set_param", "module": "sst_slice_unit_5g_v6", "ref": "Xu1n", "param": "wp", "value": "5.6"},
    ],
    ("serdes_tx_sst_driver_5g_v6", 2): [
        {"op": "rename_net", "module": "serdes_tx_sst_driver_5g_v6", "old_net": "act_en", "new_net": "drv_act_en"},
    ],
    ("serdes_tx_sst_driver_5g_v6", 3): [
        {"op": "set_param", "module": "sst_and2_ctrl", "ref": "Xiv", "param": "wn", "value": "2.0"},
        {"op": "set_param", "module": "sst_and2_ctrl", "ref": "Xiv", "param": "wp", "value": "4.0"},
    ],
    ("serdes_tx_sst_driver_5g_v6", 4): [
        {"op": "set_param", "module": "sst_slice_unit_5g_v6", "ref": "Xgp_b", "param": "wn", "value": "4.0"},
        {"op": "set_param", "module": "sst_slice_unit_5g_v6", "ref": "Xgn_b", "param": "wn", "value": "4.0"},
    ],
    ("serdes_tx_sst_driver_5g_v6", 5): [
        {"op": "set_param", "module": "sst_vdrv_ldo_v6", "ref": "Xinn", "param": "w", "value": "48"},
        {"op": "set_pin", "module": "sst_vdrv_ldo_v6", "ref": "Xn2", "pin": "P4", "net": "vss"},
        {"op": "set_pin", "module": "sst_vdrv_ldo_v6", "ref": "Xsw10", "pin": "P2", "net": "s10"},
    ],
    ("serdes_monitor", 1): [
        {"op": "set_param", "module": "serdes_cmp", "ref": "Xbd", "param": "w", "value": "6"},
        {"op": "set_param", "module": "serdes_cmp", "ref": "Xt", "param": "w", "value": "6"},
    ],
    ("serdes_monitor", 2): [
        {"op": "rename_net", "module": "serdes_cmp", "old_net": "tail", "new_net": "tail_cmp"},
    ],
    ("serdes_monitor", 3): [
        {"op": "set_param", "module": "serdes_cmp_hv", "ref": "Xla", "param": "w", "value": "20"},
        {"op": "set_param", "module": "serdes_cmp_hv", "ref": "Xlb", "param": "w", "value": "20"},
    ],
    ("serdes_monitor", 4): [
        {"op": "set_param", "module": "serdes_cmp", "ref": "Xla", "param": "w", "value": "12"},
        {"op": "set_param", "module": "serdes_cmp", "ref": "Xlb", "param": "w", "value": "12"},
    ],
    ("serdes_monitor", 5): [
        {"op": "set_param", "module": "serdes_vref_vdd", "ref": "Xs", "param": "w", "value": "{wsn}"},
        {"op": "set_pin", "module": "serdes_vref_vdd", "ref": "Xd", "pin": "P4", "net": "vss"},
        {"op": "set_pin", "module": "serdes_tap_mux16", "ref": "Xg7", "pin": "P3", "net": "s7"},
    ],
    ("serdes_pll_top_r6", 1): [
        {"op": "set_param", "module": "serdes_bias_cp_v2", "ref": "Xdn", "param": "w", "value": "8"},
        {"op": "set_param", "module": "serdes_bias_cp_v2", "ref": "Xmn", "param": "w", "value": "8"},
    ],
    ("serdes_pll_top_r6", 2): [
        {"op": "rename_net", "module": "serdes_bias_top_v2_ptat", "old_net": "vgi", "new_net": "vgi_core"},
    ],
    ("serdes_pll_top_r6", 3): [
        {"op": "set_param", "module": "pll_cp_steer_v4", "ref": "Xsa", "param": "w", "value": "4"},
        {"op": "set_param", "module": "pll_cp_steer_v4", "ref": "Xsb", "param": "w", "value": "4"},
    ],
    ("serdes_pll_top_r6", 4): [
        {"op": "set_param", "module": "serdes_bias_cml_v2", "ref": "Xd", "param": "w", "value": "6"},
    ],
    ("serdes_pll_top_r6", 5): [
        {"op": "set_param", "module": "serdes_cml_to_cmos_r5", "ref": "Xo1p", "param": "wn", "value": "4.0"},
        {"op": "set_param", "module": "serdes_cml_to_cmos_r5", "ref": "Xo1p", "param": "wp", "value": "10"},
        {"op": "set_param", "module": "serdes_cml_to_cmos_r5", "ref": "Xo1n", "param": "wn", "value": "4.0"},
        {"op": "set_param", "module": "serdes_cml_to_cmos_r5", "ref": "Xo1n", "param": "wp", "value": "10"},
    ],
    ("serdes_pll_top_r6", 6): [
        {"op": "set_param", "module": "pll_cp_steer_v4", "ref": "Xsn1", "param": "w", "value": "6"},
        {"op": "set_param", "module": "pll_cp_steer_v4", "ref": "Xsn2", "param": "w", "value": "6"},
    ],
    ("serdes_pll_top_r6", 7): [
        {"op": "set_param", "module": "serdes_bias_cp_v2", "ref": "Xdp", "param": "w", "value": "32"},
    ],
    ("serdes_pll_top_r6", 8): [
        {"op": "set_param", "module": "serdes_bg_fcota_v2", "ref": "Xfb", "param": "w", "value": "{wf}"},
        {"op": "set_pin", "module": "serdes_bg_fcota_v2", "ref": "Xnca", "pin": "b", "net": "vss"},
        {"op": "set_pin", "module": "serdes_ref_pbuf_v2", "ref": "Xg9", "pin": "en", "net": "s9"},
    ],
}

_GOLDEN_SPICE_PATCHES: dict[tuple[str, int], dict[str, dict[str, dict[str, str]]]] = {
    ("serdes_bias_v2", 1): {
        "edits": {
            "serdes_bias_cp_v2": {
                "Xdn": "Xdn vbn vbn vss vss serdes_nfet w=8 l=1 nf=2",
                "Xmn": "Xmn vbp vbn vss vss serdes_nfet w=8 l=1 nf=2",
            }
        }
    },
    ("serdes_bias_v2", 2): {
        "edits": {
            "serdes_bias_top_v2": {
                "Xref": "Xref vbg iv_in iv_b ip_in ip_b vgi_main g4 g3 g2 g1 g0 vdd vss serdes_bias_ref_v2",
                "Xpc_cml": "Xpc_cml icml vgi_main vdd serdes_bias_pcopy_v2 n=85",
                "Xpc_ctle": "Xpc_ctle ictle vgi_main vdd serdes_bias_pcopy_v2 n=20",
                "Xpc_cp": "Xpc_cp icp vgi_main vdd serdes_bias_pcopy_v2 n=20",
                "Xpc_ldo0": "Xpc_ldo0 i_ldo0 vgi_main vdd serdes_bias_pcopy_v2 n=4",
                "Xpc_ldo1": "Xpc_ldo1 i_ldo1 vgi_main vdd serdes_bias_pcopy_v2 n=4",
            }
        }
    },
    ("serdes_bias_v2", 3): {
        "edits": {"serdes_bias_cml_v2": {"Xd": "Xd iin iin vss vss serdes_nfet w=6 l=0.5"}}
    },
    ("serdes_bias_v2", 4): {
        "edits": {"serdes_bias_cp_v2": {"Xdp": "Xdp vbp vbp vcp vcp serdes_pfet w=32 l=1 nf=4"}}
    },
    ("serdes_bias_v2", 5): {
        "edits": {
            "serdes_bg_fcota_v2": {
                "Xfb": "Xfb fb vbp_src vdd vdd serdes_pfet_lvt w={wf} l={lf} nf=4",
                "Xnca": "Xnca da vbn_c na vss serdes_nfet w={wnc} l={lnc} nf=4",
            },
            "serdes_ref_pbuf_v2": {
                "Xg9": "Xg9 t9 tap s9 sb9 vdd vss serdes_bias_tgate_v2",
            },
        }
    },
    ("serdes_tx_sst_driver_5g_v6", 1): {
        "edits": {
            "sst_slice_unit_5g_v6": {
                "Xu1p": "Xu1p din_n u1p vdd vss sst_inv wn=2.0 wp=5.6 nfn=1 nfp=1",
                "Xu1n": "Xu1n din_p u1n vdd vss sst_inv wn=2.0 wp=5.6 nfn=1 nfp=1",
            }
        }
    },
    ("serdes_tx_sst_driver_5g_v6", 2): {
        "edits": {
            "serdes_tx_sst_driver_5g_v6": {
                "Xei_inv": "Xei_inv tx_ei drv_act_en vdd vss sst_inv wn=1.2 wp=2.4 nfn=1 nfp=1",
                "Xhp_and": "Xhp_and drv_act_en sw1 p_en vdd vss sst_and2_ctrl",
                "Xfe_and": "Xfe_and drv_act_en ffe_en ffe_act vdd vss sst_and2_ctrl",
                "Xgm0": "Xgm0 m0 drv_act_en em0 vdd vss sst_and2_ctrl",
                "Xgm1": "Xgm1 m1 drv_act_en em1 vdd vss sst_and2_ctrl",
                "Xgm2": "Xgm2 m2 drv_act_en em2 vdd vss sst_and2_ctrl",
                "Xgm3": "Xgm3 m3 drv_act_en em3 vdd vss sst_and2_ctrl",
                "Xgm4": "Xgm4 m4 drv_act_en em4 vdd vss sst_and2_ctrl",
            }
        }
    },
    ("serdes_tx_sst_driver_5g_v6", 3): {
        "edits": {"sst_and2_ctrl": {"Xiv": "Xiv nb y vdd vss sst_inv wn=2.0 wp=4.0 nfn=1 nfp=1"}}
    },
    ("serdes_tx_sst_driver_5g_v6", 4): {
        "edits": {
            "sst_slice_unit_5g_v6": {
                "Xgp_b": "Xgp_b u1p en_p gp_b vdd vss sst_nand2 wn=4.0 wp=5.8 nfn=2 nfp=2",
                "Xgn_b": "Xgn_b u1n en_p gn_b vdd vss sst_nand2 wn=4.0 wp=5.8 nfn=2 nfp=2",
            }
        }
    },
    ("serdes_tx_sst_driver_5g_v6", 5): {
        "edits": {
            "sst_vdrv_ldo_v6": {
                "Xinn": "Xinn n2 vref tail vdd sst_pfet_lvt w=48 l=0.5 nf=12",
                "Xn2": "Xn2 vg n1 vss vss serdes_nfet w=16 l=0.5 nf=4",
                "Xsw10": "Xsw10 vr10 s10 vref vss serdes_nfet_lvt w=2 l=0.15 nf=1",
            }
        }
    },
    ("serdes_monitor", 1): {
        "edits": {
            "serdes_cmp": {
                "Xbd": "Xbd ib ib vss vss serdes_nfet w=6 l={lb}",
                "Xt": "Xt tail ib vss vss serdes_nfet w=6 l={lb}",
            }
        }
    },
    ("serdes_monitor", 2): {
        "edits": {
            "serdes_cmp": {
                "Xt": "Xt tail_cmp ib vss vss serdes_nfet w=6 l={lb}",
                "Xa": "Xa da inn tail_cmp vss serdes_nfet_lvt w={win} l={lin}",
                "Xb": "Xb o1 inp tail_cmp vss serdes_nfet_lvt w={win} l={lin}",
            }
        }
    },
    ("serdes_monitor", 3): {
        "edits": {
            "serdes_cmp_hv": {
                "Xla": "Xla da da vdd vdd serdes_pfet_lvt w=20 l={ll}",
                "Xlb": "Xlb o1 da vdd vdd serdes_pfet_lvt w=20 l={ll}",
            }
        }
    },
    ("serdes_monitor", 4): {
        "edits": {
            "serdes_cmp": {
                "Xla": "Xla da da vdd vdd serdes_pfet_lvt w=12 l={ll}",
                "Xlb": "Xlb o1 da vdd vdd serdes_pfet_lvt w=12 l={ll}",
            }
        }
    },
    ("serdes_monitor", 5): {
        "edits": {
            "serdes_vref_vdd": {
                "Xs": "Xs t15 iin vss vss serdes_nfet w={wsn} l={lsn}",
                "Xd": "Xd iin iin vss vss serdes_nfet w={wsn} l={lsn}",
            },
            "serdes_tap_mux16": {
                "Xg7": "Xg7 t7 out s7 sb7 vdd vss serdes_cmos_tgate",
            },
        }
    },
    ("serdes_pll_top_r6", 1): {
        "edits": {
            "serdes_bias_cp_v2": {
                "Xdn": "Xdn vbn vbn vss vss serdes_nfet w=8 l=1 nf=2",
                "Xmn": "Xmn vbp vbn vss vss serdes_nfet w=8 l=1 nf=2",
            }
        }
    },
    ("serdes_pll_top_r6", 2): {
        "edits": {
            "serdes_bias_top_v2_ptat": {
                "Xref": "Xref vbg iv_in iv_b ip_in ip_b vgi_core vg g4 g3 g2 g1 g0 vdd vss serdes_bias_ref_v2_ptat",
                "Xpc_cml": "Xpc_cml icml vgi_core vdd serdes_bias_pcopy_v2 n=85",
                "Xpc_cml_vco": "Xpc_cml_vco icml_vco vgi_core vg vdd serdes_bias_cml_blend_v2 nf_const={nf_const} nf_ptat={nf_ptat} wp_ptat={wp_ptat} lp_ptat={lp_ptat}",
                "Xpc_ctle": "Xpc_ctle ictle vgi_core vdd serdes_bias_pcopy_v2 n=20",
                "Xpc_cp": "Xpc_cp icp vgi_core vdd serdes_bias_pcopy_v2 n=20",
                "Xpc_ldo0": "Xpc_ldo0 i_ldo0 vgi_core vdd serdes_bias_pcopy_v2 n=4",
                "Xpc_ldo1": "Xpc_ldo1 i_ldo1 vgi_core vdd serdes_bias_pcopy_v2 n=4",
            }
        }
    },
    ("serdes_pll_top_r6", 3): {
        "edits": {
            "pll_cp_steer_v4": {
                "Xsa": "Xsa sda rep stail vss serdes_nfet_lvt w=4 l=1 nf=2",
                "Xsb": "Xsb sdb out stail vss serdes_nfet_lvt w=4 l=1 nf=2",
            }
        }
    },
    ("serdes_pll_top_r6", 4): {
        "edits": {"serdes_bias_cml_v2": {"Xd": "Xd iin iin vss vss serdes_nfet w=6 l=0.5"}}
    },
    ("serdes_pll_top_r6", 5): {
        "edits": {
            "serdes_cml_to_cmos_r5": {
                "Xo1p": "Xo1p midp outp vdd vss serdes_rx_inverter wn=4.0 wp=10 nfn=2 nfp=4",
                "Xo1n": "Xo1n midn outn vdd vss serdes_rx_inverter wn=4.0 wp=10 nfn=2 nfp=4",
            }
        }
    },
    ("serdes_pll_top_r6", 6): {
        "edits": {
            "pll_cp_steer_v4": {
                "Xsn1": "Xsn1 snm snm vss vss serdes_nfet w=6 l=1 nf=2",
                "Xsn2": "Xsn2 vbp_srv snm vss vss serdes_nfet w=6 l=1 nf=2",
            }
        }
    },
    ("serdes_pll_top_r6", 7): {
        "edits": {"serdes_bias_cp_v2": {"Xdp": "Xdp vbp vbp vcp vcp serdes_pfet w=32 l=1 nf=4"}}
    },
    ("serdes_pll_top_r6", 8): {
        "edits": {
            "serdes_bg_fcota_v2": {
                "Xfb": "Xfb fb vbp_src vdd vdd serdes_pfet_lvt w={wf} l={lf} nf=4",
                "Xnca": "Xnca da vbn_c na vss serdes_nfet w={wnc} l={lnc} nf=4",
            },
            "serdes_ref_pbuf_v2": {
                "Xg9": "Xg9 t9 tap s9 sb9 vdd vss serdes_bias_tgate_v2",
            },
        }
    },
}

_GOLDEN_COMMENT_UPDATES: dict[tuple[str, int], dict[str, dict[str, str]]] = {
    ("serdes_bias_v2", 1): {
        "serdes_bias_cp_v2": {
            "@match serdes_bias_cp_v2: Xdn,Xmn": "* @match serdes_bias_cp_v2: Xdn,Xmn params=(w,l,nf) current=(w=8,l=1,nf=2) ; cp_nmos_mirror"
        }
    },
    ("serdes_bias_v2", 2): {
        "serdes_bias_top_v2": {"@net serdes_bias_top_v2: vgi": "* @net serdes_bias_top_v2: vgi_main"}
    },
    ("serdes_tx_sst_driver_5g_v6", 1): {
        "sst_slice_unit_5g_v6": {
            "@match sst_slice_unit_5g_v6: Xu1p,Xu1n": "* @match sst_slice_unit_5g_v6: Xu1p,Xu1n params=(wn,wp,nfn,nfp) current=(wn=2,wp=5.6,nfn=1,nfp=1) ; slice_u1_diff"
        }
    },
    ("serdes_tx_sst_driver_5g_v6", 2): {
        "serdes_tx_sst_driver_5g_v6": {"@net serdes_tx_sst_driver_5g_v6: act_en": "* @net serdes_tx_sst_driver_5g_v6: drv_act_en"}
    },
    ("serdes_tx_sst_driver_5g_v6", 4): {
        "sst_slice_unit_5g_v6": {
            "@match sst_slice_unit_5g_v6: Xgp_b,Xgn_b": "* @match sst_slice_unit_5g_v6: Xgp_b,Xgn_b params=(wn,wp,nfn,nfp) current=(wn=4,wp=5.8,nfn=2,nfp=2) ; slice_gp_diff"
        }
    },
    ("serdes_monitor", 1): {
        "serdes_cmp": {
            "@match serdes_cmp: Xbd,Xt": "* @match serdes_cmp: Xbd,Xt params=(w,l) current=(w=6,l={lb}) ; cmp_bias_mirror"
        }
    },
    ("serdes_monitor", 2): {
        "serdes_cmp": {"@net serdes_cmp: tail": "* @net serdes_cmp: tail_cmp"}
    },
    ("serdes_monitor", 3): {
        "serdes_cmp_hv": {
            "@match serdes_cmp_hv: Xla,Xlb": "* @match serdes_cmp_hv: Xla,Xlb params=(w,l) current=(w=20,l={ll}) ; cmp_hv_active_load"
        }
    },
    ("serdes_monitor", 4): {
        "serdes_cmp": {
            "@match serdes_cmp: Xla,Xlb": "* @match serdes_cmp: Xla,Xlb params=(w,l) current=(w=12,l={ll}) ; cmp_active_load"
        }
    },
    ("serdes_pll_top_r6", 1): {
        "serdes_bias_cp_v2": {
            "@match serdes_bias_cp_v2: Xdn,Xmn": "* @match serdes_bias_cp_v2: Xdn,Xmn params=(w,l,nf) current=(w=8,l=1,nf=2) ; cp_nmos_mirror"
        }
    },
    ("serdes_pll_top_r6", 2): {
        "serdes_bias_top_v2_ptat": {"@net serdes_bias_top_v2_ptat: vgi": "* @net serdes_bias_top_v2_ptat: vgi_core"}
    },
    ("serdes_pll_top_r6", 3): {
        "pll_cp_steer_v4": {
            "@match pll_cp_steer_v4: Xsa,Xsb": "* @match pll_cp_steer_v4: Xsa,Xsb params=(w,l,nf) current=(w=4,l=1,nf=2) ; cp_servo_diff_pair"
        }
    },
    ("serdes_pll_top_r6", 5): {
        "serdes_cml_to_cmos_r5": {
            "@match serdes_cml_to_cmos_r5: Xo1p,Xo1n": "* @match serdes_cml_to_cmos_r5: Xo1p,Xo1n params=(wn,wp,nfn,nfp) current=(wn=4,wp=10,nfn=2,nfp=4) ; c2c_out_inv_pair"
        }
    },
    ("serdes_pll_top_r6", 6): {
        "pll_cp_steer_v4": {
            "@match pll_cp_steer_v4: Xsn1,Xsn2": "* @match pll_cp_steer_v4: Xsn1,Xsn2 params=(w,l,nf) current=(w=6,l=1,nf=2) ; cp_servo_nmos_mirror"
        }
    },
}


def test_serdes_fixtures_clean_baseline_and_information_parity() -> None:
    suites = build_serdes_eco_suites()
    assert len(suites) == 4
    for suite in suites:
        raw_sp = suite.spice_path.read_text(encoding="utf-8")
        mods = import_spice_text(raw_sp)
        assert suite.top_module in mods
        assert lint_hierarchy(mods, suite.constraints) == []
        annotated = annotate_spice_with_constraints(raw_sp, mods, suite.constraints, suite.tracked_nets)
        for c in suite.constraints:
            assert f"* @match {c.module}: {','.join(c.refs)}" in annotated
        drifted, details = detect_comment_drift(annotated, mods)
        assert not drifted, details


def test_final_audit_turns_have_zero_typo_leakage_and_hit_untouched_deep_modules() -> None:
    suites = build_serdes_eco_suites()
    for suite in suites:
        earlier_mods = {m for s in suite.steps[:-1] for m in s.allowed_modules}
        audit_step = suite.steps[-1]
        assert audit_step.eco_kind == "unhinted_deep_fault_audit"
        assert audit_step.inject_faults is not None
        # Audit faults must target modules NEVER edited in earlier turns (no session-memory shortcut)
        assert earlier_mods.isdisjoint(audit_step.allowed_modules), (suite.circuit_id, earlier_mods, audit_step.allowed_modules)

        raw_sp = suite.spice_path.read_text(encoding="utf-8")
        mods = import_spice_text(raw_sp)
        faulty_mods, faulty_sp = audit_step.inject_faults(mods, raw_sp)
        assert "_typo" not in faulty_sp.lower(), f"Lexical '_typo' cue leaked in {suite.circuit_id}"
        diags = lint_hierarchy(faulty_mods, suite.constraints)
        codes = {d.split("[", 1)[0] for d in diags}
        assert {"MATCH_PARAM_DRIFT", "INVERTED_BULK_TIE", "DANGLING_NET"}.issubset(codes), (suite.circuit_id, diags)


def test_dry_run_progressive_disclosure_compression_and_audit_erc() -> None:
    suites = build_serdes_eco_suites()
    report = run_experiment_d_dry_run_stats(suites)
    raw = report.summary_by_arm["raw_spice"]
    ann = report.summary_by_arm["annotated_spice"]
    ckt = report.summary_by_arm["cktir"]

    # Progressive disclosure cuts prompt tokens > 3x across all 4 hierarchies (23 turns) and scanned elements > 85%
    assert raw["total_prompt_tokens"] / ckt["total_prompt_tokens"] > 3.0
    assert ann["total_prompt_tokens"] / ckt["total_prompt_tokens"] > 3.0
    assert ckt["total_elements_scanned"] < raw["total_elements_scanned"] * 0.15
    # Audit faults (3 per circuit × 4 circuits = 12) are caught deterministically pre-sim
    assert raw["total_erc_pre_sim_catches"] == 0
    assert ann["total_erc_pre_sim_catches"] == 0
    assert ckt["total_erc_pre_sim_catches"] >= 12


def test_three_arm_oracle_passes_all_23_sequential_eco_turns() -> None:
    suites = build_serdes_eco_suites()
    report = run_experiment_d(suites, _OracleTestProvider(update_comments=True))
    assert len(report.turns) == 69
    for arm in ("raw_spice", "annotated_spice", "cktir"):
        stats = report.summary_by_arm[arm]
        assert stats["turn_pass_rate"] == 1.0, (arm, [t for t in report.turns if t.arm == arm and not t.passed])
        assert stats["cumulative_survival_rate"] == 1.0
        assert stats["cross_module_regressions"] == 0
        assert stats["comment_drift_events"] == 0


def test_oracle_catches_comment_drift_regressions_bulk_tie_and_match_break() -> None:
    suites = build_serdes_eco_suites()
    # 1. Stale comments in annotated_spice trigger comment_drift_events without breaking SPICE syntax
    drift_report = run_experiment_d(suites, _OracleTestProvider(update_comments=False), arms=("annotated_spice",))
    assert drift_report.summary_by_arm["annotated_spice"]["comment_drift_events"] >= 14

    # 2. Cross-module regression caught by per-submodule 1-WL SVS
    bias = suites[0]
    base_mods = import_spice_text(bias.spice_path.read_text(encoding="utf-8"))
    mutated = copy.deepcopy(base_mods)
    set_elem_param(mutated["serdes_bias_cml_v2"], "Xd", "w", "99")
    reg_cnt, reg_list = count_cross_module_regressions(base_mods, mutated, ("serdes_bias_cp_v2",))
    assert reg_cnt == 1 and "serdes_bias_cml_v2" in reg_list[0]

    # 3. Broken @match pair caught deterministically
    broken_match = apply_cktir_patch(
        base_mods,
        [{"op": "set_param", "module": "serdes_bias_cp_v2", "ref": "Xmn", "param": "w", "value": "12"}],
    )
    ok, viols = check_constraints(broken_match, bias.constraints)
    assert not ok and any("MATCH_PARAM_DRIFT" in v for v in viols)

    # 4. Inverted bulk tie on 4-pin PDK MOSFET wrapper instance caught deterministically
    bad_bulk = copy.deepcopy(base_mods)
    set_elem_pin(bad_bulk["serdes_bg_fcota_v2"], "Xnca", "P4", "vdd")
    bulk_diags = lint_hierarchy(bad_bulk, bias.constraints)
    assert any("INVERTED_BULK_TIE[serdes_bg_fcota_v2]" in d for d in bulk_diags)


def test_run_all_cli_exp_d_dry_run_generates_md_and_json(tmp_path: Path) -> None:
    out_md = tmp_path / "exp_d.md"
    out_json = tmp_path / "exp_d.json"
    rc = main(["--exp", "d", "--out-md", str(out_md), "--out-json", str(out_json)])
    assert rc == 0
    md = out_md.read_text(encoding="utf-8")
    assert "Experiment D — Multi-Turn Hierarchical ECO & Three-Arm Information Parity" in md
    assert "`annotated_spice`" in md
    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data["exp_d"]["turns_per_circuit"] == 8
    assert len(data["exp_d"]["circuits"]) == 4

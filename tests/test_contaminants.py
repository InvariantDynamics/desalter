"""Contaminant vector on Stream: container, mixing, and assay derivation."""
import pytest

from desalter.core.stream import Stream
from desalter.thermo import CrudeAssay, DistillationPoint, characterize

TBP = [
    DistillationPoint(temperature_k=300.0, cumulative_mass_pct=0.0),
    DistillationPoint(temperature_k=500.0, cumulative_mass_pct=32.0),
    DistillationPoint(temperature_k=700.0, cumulative_mass_pct=64.0),
    DistillationPoint(temperature_k=1000.0, cumulative_mass_pct=100.0),
]


def make_split(sulfur=1.0):
    assay = CrudeAssay(name="t", api_gravity=32.0, sulfur_wt_pct=sulfur, tbp=TBP)
    return characterize(assay)


def test_default_streams_have_no_contaminants_and_stay_equal():
    assert Stream().contaminants == {}
    a = Stream(flow=1.0, comp={"NAPHTHA": 1.0})
    b = Stream(flow=1.0, comp={"NAPHTHA": 1.0})
    assert a == b


def test_contaminants_coerced_and_nonpositive_dropped():
    s = Stream(flow=1.0, contaminants={"S": 2, "N": 0.0, "CCR": -1.0})
    assert s.contaminants == {"S": 2.0}


def test_mix_adds_contaminant_flows():
    a = Stream(flow=2.0, comp={"NAPHTHA": 1.0}, contaminants={"S": 0.5})
    b = Stream(flow=3.0, comp={"DIESEL": 1.0}, contaminants={"S": 1.0, "N": 0.1})
    m = a.mix(b)
    assert m.contaminants["S"] == pytest.approx(1.5)
    assert m.contaminants["N"] == pytest.approx(0.1)


def test_zero_flow_mix_carries_no_contaminant_mass():
    a = Stream(flow=0.0, contaminants={"S": 0.5})
    b = Stream(flow=0.0, contaminants={"S": 1.0})
    assert a.mix(b).contaminants == {}


def test_copy_carries_contaminants_and_allows_override():
    s = Stream(flow=1.0, contaminants={"S": 0.5})
    assert s.copy().contaminants == {"S": 0.5}
    assert s.copy(contaminants={}).contaminants == {}
    assert s.contaminants == {"S": 0.5}  # copy does not alias


def test_normalize_does_not_touch_contaminants():
    s = Stream(flow=1.0, comp={"NAPHTHA": 2.0, "DIESEL": 2.0}, contaminants={"S": 0.5})
    assert sum(s.comp.values()) == pytest.approx(1.0)
    assert s.contaminants == {"S": 0.5}


def test_contaminant_flows_from_assay_sulfur():
    split = make_split(sulfur=1.0)
    assert split.contaminant_flows(200.0) == {"S": pytest.approx(2.0)}
    assert make_split(sulfur=0.0).contaminant_flows(200.0) == {}


def test_split_stream_carries_contaminants_and_normalized_comp():
    s = make_split(sulfur=1.0).stream(flow=200.0, T=350.0, P=400.0)
    assert s.contaminants == {"S": pytest.approx(2.0)}
    assert sum(s.comp.values()) == pytest.approx(1.0)


def test_split_streams_mix_contaminants():
    a = make_split(sulfur=1.0).stream(flow=100.0)
    b = make_split(sulfur=2.0).stream(flow=100.0)
    assert a.mix(b).contaminants["S"] == pytest.approx(3.0)

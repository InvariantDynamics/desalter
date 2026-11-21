"""Opt-in development-only FCC degradation source qualification.

Uses existing FCC physics/controllers unchanged. Observations and evaluator truth
are distinct types/files. No network, hosted state or equipment interface.
"""
from __future__ import annotations
from dataclasses import dataclass
from collections.abc import Callable
import math,time
import numpy as np
from refinery_sim.lab.runtime import LabRuntime,LabConfig
from refinery_sim.faults.library import CatalystDecay,SensorBias,UtilityLoss

DEVELOPMENT_SEEDS=tuple(range(1201,1213))
CASES=('healthy','zero-dose','slow-decay','medium-decay','fast-decay',
       'benign-setpoint','sensor-bias-only','unrelated-unit-fault')
FCC_TAGS=('REACTOR.T.01','REGEN.T.01','FEED.FLOW.01','CAT.ACT.01','REACTOR.CONV.01',
          'REACTOR.SP.01','CATOIL.SP.01','CAT.V.01')
COLUMNS=tuple('T001_FCC.'+x for x in FCC_TAGS)+('T001_FCC.controller.REACTOR.T.reference',)

@dataclass(frozen=True)
class Observation:
    simulation_second:int
    available_at_wall_ns:int
    values:tuple[float,...]

@dataclass(frozen=True)
class Profile:
    case:str
    onset_second:int
    ramp_seconds:int=43200
    def __post_init__(self):
        if self.case not in CASES or self.onset_second<0 or self.ramp_seconds<=0:raise ValueError('registered case and positive ramp required')
    def multiplier(self,second:float)->float:
        peak={'slow-decay':2.,'medium-decay':4.,'fast-decay':8.}.get(self.case,1.)
        return 1.+(peak-1.)*max(0.,min(1.,(second-self.onset_second)/self.ramp_seconds))


def validate_run(seed:int,case:str,mode:str):
    if mode=='development' and seed not in DEVELOPMENT_SEEDS:raise ValueError('development seeds 1201..1212 only; calibration/confirmation sealed')
    if mode=='mechanism' and seed!=42:raise ValueError('mechanism seed must be42')
    if mode not in {'development','mechanism'} or case not in CASES:raise ValueError('registered development case required')


def run_case(seed:int,case:str,*,duration:int=259200,observer:Callable[[Observation],None]|None=None,mode='development'):
    validate_run(seed,case,mode)  # before simulator construction
    if type(duration) is not int or not 1<=duration<=259200:raise ValueError('bounded duration required')
    # Separate evaluator RNG: never consumes a unit's sensor/controller RNG.
    onset=int(np.random.default_rng(seed+73000).choice([64800,86400,108000]))
    profile=Profile(case,onset)
    lab=LabRuntime(LabConfig(trains=1,seed=seed,speed=1));unit=lab.sim.units['T001_FCC']
    reactor_loop=next(x for x in lab.all_loops if x.unit_name=='T001_FCC' and x.measurement=='REACTOR.T.01')
    positions={r['tag']:i for i,r in enumerate(lab.rows)}
    fault=None;first_below=None;failure_onset=None;confirmation=None;max_error=0.;obs=[]
    truth=np.empty((duration+1,7),dtype=float)
    def capture(t,m,rate,error):
        nonlocal first_below,failure_onset,confirmation
        co=min(1.15,unit.cat_oil*unit.cat_valve.opening()/.5/6.)
        truth[t]=[unit.activity,unit.conv,m,rate,error,co,1.15-co]
        if unit.conv<.8:
            if first_below is None:first_below=t
            if failure_onset is None and t-first_below>=600:failure_onset=first_below;confirmation=t
        else:first_below=None
        if t%60==0:
            values=tuple(float(lab.rows[positions['T001_FCC.'+tag]]['value']) for tag in FCC_TAGS)+(float(reactor_loop.pid.setpoint),)
            if not all(math.isfinite(x) for x in values):raise ValueError('nonfinite observation')
            record=Observation(t,time.time_ns(),values);obs.append(record)
            if observer is not None:observer(record)
    capture(0,1.,0.,0.)
    for t in range(duration):
        if t==onset:
            if case in {'zero-dose','slow-decay','medium-decay','fast-decay'}:
                fault=CatalystDecay(id='development-decay',unit=unit.name,start=t,severity=0.)
                unit.apply_fault(fault)
            elif case=='sensor-bias-only':unit.apply_fault(SensorBias(id='development-sensor',unit=unit.name,start=t,severity=1.,labels={'tag':'CAT.ACT.01','bias_fraction':-.10}))
            elif case=='benign-setpoint':reactor_loop.pid.setpoint=805.
            elif case=='unrelated-unit-fault':
                other=lab.sim.units['T001_HYDROCRACKER'];other.apply_fault(UtilityLoss(id='development-unrelated',unit=other.name,start=t,severity=.7,labels={'utility':'steam'}))
        m=profile.multiplier(t)
        if fault is not None:fault.severity=(m-1.)/20.
        realized=1.+20.*unit.fault_severity('CatalystDecay')
        if abs(realized-m)>1e-12:raise ValueError('injected/realized multiplier mismatch')
        before=unit.activity;rate=-unit.k_decay*realized*before+unit.k_regen*(1.-before)
        expected=min(1.,max(.2,before+rate))
        lab.advance(1)
        error=unit.activity-expected;max_error=max(max_error,abs(error))
        if lab.sim.t!=t+1 or abs(error)>1e-12:raise ValueError('decay law/clock mismatch')
        capture(t+1,realized,rate,error)
    return {'observations':obs,'truth':truth,'metadata':{
        'schemaVersion':'refinery.fcc-degradation-development.v1','mode':mode,'seed':seed,'case':case,'runId':lab.run_id,
        'sourceClass':'LOCAL_SIMULATOR_NOT_HSP_ADMISSION','evidenceClass':'DEVELOPMENT_SOURCE_QUALIFICATION_NOT_FORECAST_VALIDATION',
        'onsetSecondEvaluatorOnly':onset,'rampSeconds':profile.ramp_seconds,'peakMultiplier':profile.multiplier(onset+profile.ramp_seconds),
        'kDecayPerSecond':unit.k_decay,'kRegenPerSecond':unit.k_regen,'actualLaw':'dA/dt=-kDecay*m*A+kRegen*(1-A), Euler dt1, clip[.2,1]',
        'failureCriterion':'latent conversion<.80 continuously600s; demo performance, not safety limit',
        'failureOnsetSecond':failure_onset,'failureConfirmedSecond':confirmation,'rightCensored':failure_onset is None,
        'maximumOneStepEquationError':max_error,'observationColumns':COLUMNS,
        'truthColumns':['latentActivity','latentConversion','realizedMultiplier','latentRatePerSecond','equationError','effectiveCoFactor','effectiveAuthorityHeadroom'],
        'durationSimulationSeconds':duration,'authority':'NO_AUTHORITY','executionAuthorized':False}}

#!/usr/bin/env bash
# Compile and run the DWSIM oracle case against an extracted DWSIM install.
# Expects the DWSIM .deb already extracted under /tmp/dwsim (see the
# oracle-regen workflow). Experimental: the DWSIM automation surface is
# verified against the extracted assemblies at run time.
set -euo pipefail

DWSIM_LIB=$(dirname "$(find /tmp/dwsim -name 'DWSIM.Automation.dll' | head -1)")
echo "DWSIM assemblies: $DWSIM_LIB"

REFS=(-r:"$DWSIM_LIB/DWSIM.Automation.dll" -r:"$DWSIM_LIB/DWSIM.Interfaces.dll")
for dll in DWSIM.FlowsheetSolver DWSIM.SharedClasses DWSIM.Thermodynamics \
           DWSIM.UnitOperations DWSIM.GlobalSettings DWSIM.Math; do
  [ -f "$DWSIM_LIB/$dll.dll" ] && REFS+=(-r:"$DWSIM_LIB/$dll.dll")
done

mcs -out:/tmp/OracleCase.exe "${REFS[@]}" oracle/dwsim/OracleCase.cs
MONO_PATH="$DWSIM_LIB" mono /tmp/OracleCase.exe oracle/dwsim/out

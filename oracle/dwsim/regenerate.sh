#!/usr/bin/env bash
# Compile and run the DWSIM oracle case against an extracted DWSIM install.
# Expects the DWSIM .deb already extracted under /tmp/dwsim (see the
# oracle-regen workflow). Experimental: the DWSIM automation surface is
# verified against the extracted assemblies at run time.
set -euo pipefail

DWSIM_LIB=$(dirname "$(find /tmp/dwsim -name 'DWSIM.Automation.dll' | head -1)")
echo "DWSIM assemblies: $DWSIM_LIB"
OUT_DIR="$(pwd)/oracle/dwsim/out"
mkdir -p "$OUT_DIR"

REFS=(-r:"$DWSIM_LIB/DWSIM.Automation.dll" -r:"$DWSIM_LIB/DWSIM.Interfaces.dll"
      -r:"$DWSIM_LIB/DWSIM.Thermodynamics.dll" -r:"$DWSIM_LIB/DWSIM.UnitOperations.dll"
      -r:"$DWSIM_LIB/CapeOpen.dll")
for dll in DWSIM.FlowsheetSolver DWSIM.SharedClasses DWSIM.SharedClassesCSharp \
           DWSIM.GlobalSettings DWSIM.Math DWSIM.FlowsheetBase; do
  [ -f "$DWSIM_LIB/$dll.dll" ] && REFS+=(-r:"$DWSIM_LIB/$dll.dll")
done

# DWSIM resolves its databases relative to the process working directory,
# so compile and run from the library directory.
mcs -out:"$DWSIM_LIB/OracleCase.exe" "${REFS[@]}" oracle/dwsim/OracleCase.cs
cd "$DWSIM_LIB"
MONO_PATH="$DWSIM_LIB" mono OracleCase.exe "$OUT_DIR"
